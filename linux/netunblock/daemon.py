"""netunblockd: the root service behind the window.

It owns everything that needs root: the nfqws engine and its nftables rules, the Discord fix (hosts block,
redirect DNS, systemd-resolved routing), the per-network decoy distance for Mode 5, and start-at-boot.
The window talks to it over a Unix socket (newline-delimited JSON); only root and the users listed in
/etc/netunblock/users may connect.

Upstream equivalents: the engine child process and the Windows service (StartManual/SetAutostart), the
hosts and adapter-DNS changes (SetDiscordFix/EnableDiscordDns), TuneDecoys/ApplyHops, WatchNetwork.
"""
import collections
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

from . import VERSION, dnsproxy, hostsfile, modes, probe, resolved

SOCK_PATH = os.environ.get("NETUNBLOCK_SOCK", "/run/netunblock/ctl.sock")
STATE_PATH = os.environ.get("NETUNBLOCK_STATE", "/var/lib/netunblock/state.json")
USERS_PATH = "/etc/netunblock/users"
DNS_PORT = 5399
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def engine_path() -> str:
    for p in (os.environ.get("NETUNBLOCK_ENGINE", ""), os.path.join(ROOT, "engine", "nfqws"),
              os.path.join(ROOT, "engine", "out", "nfqws")):
        if p and os.access(p, os.X_OK):
            return p
    return ""


def now_line(s: str) -> str:
    return time.strftime("%H:%M:%S") + "  " + s


def net_signature() -> str:
    """Interfaces with their addresses, default routes and DNS servers: changes when the network does."""
    def out(*cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""
    addrs = sorted(re.findall(r"^\d+:\s+(\S+)\s+inet\s+(\S+)", out("ip", "-4", "-o", "addr", "show", "scope", "global"), re.M))
    routes = sorted(l.strip() for l in out("ip", "-4", "route", "show", "default").splitlines() if l.strip())
    if not routes:
        return ""                    # offline: nothing to set up until a network appears
    return json.dumps([addrs, routes, resolved.uplink_servers()])


class Daemon:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = {"mode": modes.DEFAULT_MODE, "mode_chosen": False, "hops": modes.DEFAULT_HOPS,
                      "autostart": False, "discord": False}
        self.loglines = collections.deque(maxlen=300)
        self.clients = set()
        self.clients_lock = threading.Lock()
        self.proc = None
        self.proc_mode = 0
        self.stopping_engine = False
        self.app_active = False
        self.dns = None
        self.probe_id = 0
        self.exiting = False

    # ---------- log + events ----------
    def log(self, s: str):
        line = now_line(s)
        self.loglines.append(line)
        print(line, flush=True)
        self.broadcast({"event": "log", "line": line})

    def broadcast(self, msg: dict):
        data = (json.dumps(msg) + "\n").encode()
        with self.clients_lock:
            dead = []
            for c in self.clients:
                try:
                    c.sendall(data)
                except OSError:
                    dead.append(c)
            for c in dead:
                self.clients.discard(c)

    def public_state(self) -> dict:
        s = dict(self.state)
        s.update(on=self.engine_running(), dns_active=self.dns is not None,
                 range_blocked=bool(self.dns and self.dns.range_blocked), version=VERSION,
                 engine_found=bool(engine_path()))
        return s

    def push_state(self):
        self.broadcast({"event": "state", "state": self.public_state()})

    # ---------- persisted settings ----------
    def load(self):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        if modes.valid_mode(saved.get("mode")):
            self.state["mode"] = saved["mode"]
        self.state["hops"] = modes.clamp_hops(saved.get("hops", modes.DEFAULT_HOPS))
        for k in ("mode_chosen", "autostart", "discord"):
            if isinstance(saved.get(k), bool):
                self.state[k] = saved[k]

    def save(self):
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=1)
        os.replace(tmp, STATE_PATH)

    # ---------- engine ----------
    def engine_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def nft(self, script: str) -> str:
        r = subprocess.run(["nft", "-f", "-"], input=script, capture_output=True, text=True, timeout=20)
        return "" if r.returncode == 0 else (r.stderr.strip() or "nft failed")

    def remove_rules(self):
        subprocess.run(["nft", "delete", "table", "inet", modes.TABLE], capture_output=True, timeout=20)

    def engine_start(self) -> bool:
        with self.lock:
            self.engine_stop(quiet=True)
            exe = engine_path()
            if not exe:
                self.log("ERROR: the bypass engine was not found. Reinstall NetUnblock.")
                return False
            mode, hops = self.state["mode"], self.state["hops"]
            try:
                p = subprocess.Popen([exe] + modes.nfqws_args(mode, hops), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            except OSError as e:
                self.log("Start failed: %s" % e)
                return False
            tail = collections.deque(maxlen=5)
            threading.Thread(target=self._read_engine, args=(p, tail), daemon=True).start()
            time.sleep(0.8)
            if p.poll() is not None:
                self.log("Bypass engine exited (code %s)%s" % (p.returncode, ": " + tail[-1] if tail else "."))
                return False
            err = self.nft(modes.nft_ruleset(mode))
            if err:
                p.terminate()
                self.log("Could not add the packet rules: %s" % err.splitlines()[0])
                return False
            self.proc, self.proc_mode, self.stopping_engine = p, mode, False
            threading.Thread(target=self._watch_engine, args=(p, tail), daemon=True).start()
            self.log("Started: " + modes.describe(mode, hops))
            return True

    def _read_engine(self, p, tail):
        for line in p.stdout:
            line = line.rstrip()
            if line:
                tail.append(line)
                print("engine: " + line, flush=True)

    def _watch_engine(self, p, tail):
        code = p.wait()
        with self.lock:
            if self.proc is not p:
                return
            self.proc = None
            if not self.stopping_engine and not self.exiting:
                self.remove_rules()
                self.log("Bypass engine exited (code %s)%s" % (code, ": " + tail[-1] if tail else "."))
                self.push_state()

    def engine_stop(self, quiet=False):
        with self.lock:
            p = self.proc
            self.remove_rules()
            if p is None:
                return
            self.stopping_engine = True
            self.proc = None
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(3)
            if not quiet:
                self.log("Stopped.")

    # ---------- Discord fix ----------
    def dns_wanted(self) -> bool:
        return self.state["discord"] and self.app_active

    def refresh_dns(self):
        with self.lock:
            if self.dns_wanted():
                if not resolved.uses_resolved():
                    if self.dns is None:
                        self.log("Discord fix: this system does not use systemd-resolved; only the hosts "
                                 "file part is active.")
                    return
                ups = resolved.uplink_servers() + ["8.8.8.8", "1.1.1.1"]
                if self.dns is None:
                    d = dnsproxy.RedirectDns(DNS_PORT, ups, self.log)
                    d.on_changed = self.on_range_changed
                    if not d.start():
                        return
                    self.dns = d
                    err = resolved.apply(DNS_PORT, d.suffixes, everything=False)
                    if err:
                        self.log("Could not point DNS at NetUnblock: " + err)
                    else:
                        self.log("Redirect DNS running (Discord names now resolve to a working address).")
                else:
                    self.dns.set_upstreams(ups)
                    resolved.flush()
                self.dns.check_range()
            elif self.dns is not None:
                self.dns.stop()
                self.dns = None
                resolved.remove()
                self.log("Network DNS restored to normal.")

    def on_range_changed(self):
        with self.lock:
            d = self.dns
            if d is None:
                return
            resolved.apply(DNS_PORT, d.suffixes, everything=d.range_blocked)
            if d.range_blocked:
                self.log("All lookups now go through NetUnblock so blocked Cloudflare addresses can be swapped "
                         "(encrypted DNS, if you use it, is paused on this network).")
            else:
                self.log("Only Discord lookups go through NetUnblock again.")
        self.push_state()

    def set_discord(self, on: bool):
        with self.lock:
            try:
                hostsfile.apply(on)
            except OSError as e:
                self.log("Hosts edit failed: %s" % e)
            self.state["discord"] = on
            self.save()
            self.refresh_dns()
            self.log("Discord fix ON (text, updates and voice). Fully quit Discord (tray icon > Quit Discord), "
                     "then reopen it." if on else "Discord fix OFF.")

    # ---------- Mode 5 decoy distance ----------
    def tune_decoys(self):
        with self.lock:
            self.probe_id += 1
            pid = self.probe_id

        def run():
            hops = probe.distance(stop=lambda: self.exiting or pid != self.probe_id)
            if hops <= 0 or self.exiting or pid != self.probe_id:
                return              # no filter seen on this network: keep what works
            self.apply_hops(hops)
        threading.Thread(target=run, daemon=True, name="probe").start()

    def apply_hops(self, hops: int):
        with self.lock:
            want = modes.clamp_hops(hops)
            if want == self.state["hops"]:
                return
            self.state["hops"] = want
            self.save()
            if self.state["mode"] != 5:
                return                       # only Mode 5 uses it
            self.log("Adjusted Mode 5 for this network.")
            if self.engine_running():
                self.engine_start()
            self.push_state()

    # ---------- network changes ----------
    def watch_network(self):
        applied, last = None, None
        while not self.exiting:
            sig = net_signature()
            if sig == last and sig != applied:      # quiet for one round: apply
                if applied is not None and sig:
                    self.log("Network changed; setting up the new connection.")
                applied = sig
                if sig:
                    self.refresh_dns()
                    self.tune_decoys()
            last = sig
            time.sleep(2.5)

    # ---------- commands ----------
    def handle(self, cmd: str, args: dict) -> dict:
        with self.lock:
            if cmd == "status":
                pass
            elif cmd == "start":
                if "mode" in args:
                    if not modes.valid_mode(args["mode"]):
                        return {"ok": False, "error": "bad mode"}
                    self.state["mode"] = args["mode"]
                self.state["mode_chosen"] = True
                self.save()
                self.engine_start()
            elif cmd == "stop":
                self.engine_stop()
            elif cmd == "mode":
                m = args.get("mode")
                if not modes.valid_mode(m):
                    return {"ok": False, "error": "bad mode"}
                changed = m != self.state["mode"]
                self.state["mode"] = m
                self.save()
                if changed:
                    self.log("Mode: " + modes.describe(m, self.state["hops"]))
                    if self.engine_running():
                        self.engine_start()
            elif cmd == "autostart":
                on = bool(args.get("on"))
                if on != self.state["autostart"]:
                    self.state["autostart"] = on
                    self.save()
                    self.log("Auto-start ON (bypass runs at boot; the app opens in the tray at login)."
                             if on else "Auto-start OFF.")
            elif cmd == "discord":
                on = bool(args.get("on"))
                if on != self.state["discord"]:
                    self.set_discord(on)
            elif cmd == "app":
                self.app_active = bool(args.get("active"))
                self.refresh_dns()
                # Exit from the tray: like upstream, the bypass stops unless it runs as the boot service
                if not self.app_active and self.engine_running() and not self.state["autostart"]:
                    self.engine_stop()
            elif cmd == "tune":
                self.tune_decoys()
            else:
                return {"ok": False, "error": "unknown command"}
            st = self.public_state()
        self.push_state()
        return {"ok": True, "state": st}

    # ---------- socket server ----------
    def allowed_uids(self) -> set:
        uids = {0}
        try:
            with open(USERS_PATH, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.isdigit():
                        uids.add(int(line))
        except OSError:
            pass
        return uids

    def serve(self):
        os.makedirs(os.path.dirname(SOCK_PATH), exist_ok=True)
        try:
            os.unlink(SOCK_PATH)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK_PATH)
        os.chmod(SOCK_PATH, 0o666)          # access is checked per connection (SO_PEERCRED)
        srv.listen(8)
        while not self.exiting:
            try:
                c, _ = srv.accept()
            except OSError:
                continue
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    def client(self, c):
        try:
            _, uid, _ = struct.unpack("3i", c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid not in self.allowed_uids():
                c.sendall(b'{"event":"denied"}\n')
                c.close()
                return
            c.sendall((json.dumps({"event": "hello", "state": self.public_state(),
                                   "log": list(self.loglines)}) + "\n").encode())
            with self.clients_lock:
                self.clients.add(c)
            f = c.makefile("r", encoding="utf-8")
            for line in f:
                try:
                    msg = json.loads(line)
                    cmd, args = str(msg.get("cmd", "")), msg.get("args") or {}
                    if not isinstance(args, dict):
                        raise ValueError
                except (ValueError, AttributeError):
                    continue
                reply = self.handle(cmd, args)
                reply["id"] = msg.get("id")
                with self.clients_lock:
                    c.sendall((json.dumps(reply) + "\n").encode())
        except OSError:
            pass
        finally:
            with self.clients_lock:
                self.clients.discard(c)
            try:
                c.close()
            except OSError:
                pass

    # ---------- life cycle ----------
    def cleanup(self):
        """Undo every system change except the hosts block (which stays while the fix is on, as upstream)."""
        self.exiting = True
        try:
            self.engine_stop(quiet=True)
        except Exception:
            self.remove_rules()
        if self.dns is not None:
            self.dns.stop()
            self.dns = None
        resolved.remove()

    def run(self):
        self.load()
        self.remove_rules()          # leftovers from a crash
        resolved.remove()
        try:
            hostsfile.apply(self.state["discord"])
        except OSError as e:
            self.log("Hosts edit failed: %s" % e)
        self.log("NetUnblock service %s ready." % VERSION)
        if not engine_path():
            self.log("ERROR: the bypass engine was not found next to the service.")
        if self.state["autostart"]:
            self.log("Auto-start: switching the bypass on.")
            self.engine_start()

        def on_signal(signum, frame):
            self.cleanup()
            sys.exit(0)
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
        threading.Thread(target=self.watch_network, daemon=True, name="net").start()
        self.serve()


def cleanup_only():
    """ExecStopPost: make sure nothing is left behind even if the service was killed."""
    subprocess.run(["nft", "delete", "table", "inet", modes.TABLE], capture_output=True)
    resolved.remove()


def main():
    if os.geteuid() != 0:
        print("netunblockd must run as root (it is started by systemd: netunblock.service)", file=sys.stderr)
        sys.exit(1)
    if "--cleanup" in sys.argv:
        cleanup_only()
        return
    Daemon().run()


if __name__ == "__main__":
    main()
