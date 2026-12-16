"""Points systemd-resolved at the redirect DNS server while the Discord fix is on.

Upstream switches every network adapter's DNS to its own server. On Ubuntu, systemd-resolved can route by
domain, so by default only the redirected names (Discord) go to our server and every other lookup keeps
using the network's DNS exactly as configured (including DNS-over-TLS). Only when the network blocks
Cloudflare's 162.159.x.x range do all lookups go through our server, so the addresses in every answer
can be swapped (upstream behaviour).
"""
import os
import re
import subprocess

DROPIN_DIR = "/etc/systemd/resolved.conf.d"
DROPIN = os.path.join(DROPIN_DIR, "netunblock.conf")
UPLINK_RESOLV = "/run/systemd/resolve/resolv.conf"


def dropin_text(port: int, suffixes, everything: bool) -> str:
    domains = "~." if everything else " ".join("~" + s for s in suffixes)
    return ("# Written by NetUnblock while the Discord fix is on; removed when it is off.\n"
            "[Resolve]\nDNS=127.0.0.1:%d\nDomains=%s\n" % (port, domains))


def active() -> bool:
    return os.path.exists(DROPIN)


def uses_resolved() -> bool:
    try:
        return "systemd/resolve" in os.path.realpath("/etc/resolv.conf")
    except OSError:
        return False


def uplink_servers(path: str = UPLINK_RESOLV) -> list:
    """The network's own IPv4 DNS servers (what resolved would ask without us)."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*nameserver\s+(\d+\.\d+\.\d+\.\d+)\s*$", line)
                if m and not m.group(1).startswith("127.") and m.group(1) not in out:
                    out.append(m.group(1))
    except OSError:
        pass
    return out


def _run(*cmd):
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=20)


def flush():
    _run("resolvectl", "flush-caches")


def apply(port: int, suffixes, everything: bool) -> str:
    """Write the drop-in and reload resolved. Returns '' or an error message."""
    text = dropin_text(port, suffixes, everything)
    try:
        with open(DROPIN, encoding="utf-8") as f:
            if f.read() == text:
                flush()
                return ""
    except OSError:
        pass
    os.makedirs(DROPIN_DIR, exist_ok=True)
    tmp = DROPIN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, DROPIN)
    r = _run("systemctl", "reload-or-restart", "systemd-resolved")
    flush()
    return "" if r.returncode == 0 else (r.stderr.strip() or "systemctl failed")


def remove() -> None:
    if not os.path.exists(DROPIN):
        return
    os.remove(DROPIN)
    _run("systemctl", "reload-or-restart", "systemd-resolved")
    flush()
