"""The NetUnblock window (port of upstream's MainForm + WebUi): hosts upstream's themed page in WebKitGTK,
answers its messages, and talks to the root service for everything that changes the system.

Page -> app messages (upstream OnWebMessage): ready toggle opt:<k>:<0|1> mode:<n> theme:<k> anim:<0|1> test
net:<full|ping|stop> auto regions game:<i> live:<0|1> overlay:<0|1> update report guide support drag min close
App -> page: nuState nuLog nuAuto nuAutoOpen nuReport nuRegions nuLive nuOverlay nuGames nuGame nuNet nuUpdate
"""
import collections
import itertools
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, WebKit2  # noqa: E402

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator  # noqa: E402
except (ValueError, ImportError):
    AppIndicator = None
try:
    gi.require_version("Notify", "0.7")
    from gi.repository import Notify  # noqa: E402
except (ValueError, ImportError):
    Notify = None

from . import VERSION, modes, netcheck, updates  # noqa: E402
from .ipc import Client  # noqa: E402

APP_ID = "io.netunblock.Linux"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_PAGE = os.path.join(ROOT, "ui", "index.html")
DATA = os.path.join(ROOT, "data")
CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "netunblock")
SETTINGS = os.path.join(CONFIG_DIR, "settings.json")
AUTOSTART = os.path.join(GLib.get_user_config_dir(), "autostart", "netunblock.desktop")
CACHE = os.path.join(GLib.get_user_cache_dir(), "netunblock")
DATA_DIR = os.path.join(GLib.get_user_data_dir(), "netunblock")
THEMES = ("ember", "dusk", "night", "redmoon", "peaks")

GUIDE = """READ THIS BEFORE USE

Which mode?
  - Mode 5 · Fixed TTL (recommended): use it for everything - games, game launchers, Discord, Steam and websites.
  - Something still won't connect? Pick Mode 1 · Fragment. Still not? Try Mode 2 · SNI split, 3 · Fake packets, then 4 · Basic.
  - "Test sites" quickly checks if the current mode works.
  - "Find the best mode" on the mode screen tests the modes and picks the one that works on your network.
  - The bars icon at the top tests your network, your ping to each region and your game.

Games
  - Works for game launchers, logins, updates and anti-cheat in most games (Steam, Proton, Lutris, Heroic).
  - Ping or lag inside a match comes from your Wi-Fi or internet, not from NetUnblock.
  - Valorant and League of Legends do not run on Linux (Riot's Vanguard anti-cheat), so there is no Valorant fix here.

Discord
  - Tick "Discord fix", then fully quit Discord (tray icon > Quit Discord) and open it again.

Good to know
  - The X button hides NetUnblock to the tray (top bar); it keeps working. Tray menu > Exit turns it off.
  - Don't Exit NetUnblock during a game match, or the game may disconnect.
  - Tick "Start with Ubuntu" so it is always on: the bypass starts at boot and the app opens in the tray at login.
  - Not a VPN: your traffic goes straight to the sites, at full speed.
  - To remove it: sudo /opt/netunblock/uninstall.sh"""


def js_str(s) -> str:
    return json.dumps(s, ensure_ascii=False)


class Settings(dict):
    def load(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                self.update(json.load(f))
        except (OSError, ValueError):
            pass
        return self

    def save(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(SETTINGS + ".tmp", "w", encoding="utf-8") as f:
            json.dump(dict(self), f)
        os.replace(SETTINGS + ".tmp", SETTINGS)


class NetUnblockApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.settings = Settings().load()
        self.svc = {"on": False, "mode": modes.DEFAULT_MODE, "mode_chosen": True, "hops": modes.DEFAULT_HOPS,
                    "autostart": False, "discord": False}
        self.lines = collections.deque(maxlen=300)
        self.last_svc_line = None
        self.page_ready = False
        self.win = None
        self.client = None
        self.service_ok = None
        self.exiting = False
        self.press = None
        self.counter = itertools.count(1)
        self.auto_run = self.game_run = self.region_run = 0
        self.net_test = None
        self.live = None
        self.live_shown = False
        self.overlay = None
        self.newest = None
        self.updating = False
        self.indicator = None
        self.tray_items = {}

    # ---------- start ----------
    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()                                        # keep running while hidden in the tray
        if Notify:
            Notify.init("NetUnblock")
        self.build_window()
        self.build_tray()
        self.client = Client(lambda m: GLib.idle_add(self.on_service, m))
        GLib.timeout_add_seconds(15, self.watch_updates)

    def do_command_line(self, cmd):
        args = cmd.get_arguments()
        first = not getattr(self, "_seen_cmdline", False)
        self._seen_cmdline = True
        if not (first and "--tray" in args):
            self.show_window()
        return 0

    def build_window(self):
        w = Gtk.ApplicationWindow(application=self, title="NetUnblock")
        w.set_decorated(False)
        w.set_resizable(False)
        w.set_default_size(370, 580)
        w.set_size_request(370, 580)
        w.set_position(Gtk.WindowPosition.CENTER)
        icon = os.path.join(DATA, "netunblock.png")
        if os.path.exists(icon):
            w.set_icon_from_file(icon)
        w.connect("delete-event", self.on_delete)
        w.connect("window-state-event", lambda *_: self.update_live())

        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(CACHE, exist_ok=True)
        dm = WebKit2.WebsiteDataManager(base_data_directory=DATA_DIR, base_cache_directory=CACHE)
        ctx = WebKit2.WebContext.new_with_website_data_manager(dm)
        ucm = WebKit2.UserContentManager()
        ucm.register_script_message_handler("nu")
        ucm.connect("script-message-received::nu", self.on_page_message)
        wv = WebKit2.WebView(web_context=ctx, user_content_manager=ucm)
        s = wv.get_settings()
        s.set_enable_developer_extras(bool(os.environ.get("NETUNBLOCK_DEVTOOLS")))
        s.set_allow_file_access_from_file_urls(True)
        s.set_enable_write_console_messages_to_stdout(bool(os.environ.get("NETUNBLOCK_DEVTOOLS")))
        wv.set_background_color(Gdk.RGBA(5 / 255, 3 / 255, 7 / 255, 1))
        wv.connect("context-menu", lambda *a: not os.environ.get("NETUNBLOCK_DEVTOOLS"))
        wv.connect("button-press-event", self.on_press)
        wv.connect("scroll-event", lambda v, e: bool(e.state & Gdk.ModifierType.CONTROL_MASK))  # no zoom
        wv.connect("decide-policy", self.on_policy)
        wv.connect("web-process-terminated", lambda *a: GLib.timeout_add(500, self.reload_page))
        w.add(wv)
        self.win, self.web = w, wv
        wv.load_uri(GLib.filename_to_uri(UI_PAGE, None))
        wv.show()

    def reload_page(self):
        self.page_ready = False
        self.web.load_uri(GLib.filename_to_uri(UI_PAGE, None))
        return False

    def on_policy(self, view, decision, kind):
        # links never navigate the window away from the app page: open them in the browser instead
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if not uri.startswith("file://"):
                decision.ignore()
                self.open_url(uri)
                return True
        return False

    # ---------- tray ----------
    def tray_icons(self):
        """The app icon with a green (on) or red (off) dot, like upstream's DotIcon."""
        out = {}
        try:
            base = GdkPixbuf.Pixbuf.new_from_file_at_size(os.path.join(DATA, "netunblock.png"), 64, 64)
        except GLib.Error:
            return out
        import cairo
        for name, rgb in (("on", (0.30, 0.82, 0.45)), ("off", (0.90, 0.33, 0.33))):
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
            cr = cairo.Context(surf)
            Gdk.cairo_set_source_pixbuf(cr, base, 0, 0)
            cr.paint()
            cr.arc(48, 48, 13, 0, 6.2832)
            cr.set_source_rgb(0.06, 0.05, 0.08)
            cr.fill()
            cr.arc(48, 48, 10, 0, 6.2832)
            cr.set_source_rgb(*rgb)
            cr.fill()
            p = os.path.join(CACHE, "tray-%s.png" % name)
            surf.write_to_png(p)
            out[name] = p
        return out

    def build_tray(self):
        if AppIndicator is None:
            return
        self.icons = self.tray_icons()
        ind = AppIndicator.Indicator.new("netunblock", self.icons.get("off", "network-wired"),
                                         AppIndicator.IndicatorCategory.APPLICATION_STATUS)
        ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        ind.set_title("NetUnblock")
        menu = Gtk.Menu()
        items = [("open", "Open NetUnblock", lambda *_: self.show_window()),
                 ("toggle", "Turn on", lambda *_: self.on_page_text("toggle")),
                 (None, None, None),
                 ("exit", "Exit", lambda *_: self.exit_app())]
        for key, label, cb in items:
            if key is None:
                menu.append(Gtk.SeparatorMenuItem())
                continue
            it = Gtk.MenuItem(label=label)
            it.connect("activate", cb)
            menu.append(it)
            self.tray_items[key] = it
        menu.show_all()
        ind.set_menu(menu)
        ind.set_secondary_activate_target(self.tray_items["open"])   # middle click opens
        self.indicator = ind

    def refresh_tray(self):
        if not self.indicator:
            return
        on = self.svc.get("on")
        self.indicator.set_icon_full(self.icons.get("on" if on else "off", "network-wired"),
                                     "NetUnblock is on" if on else "NetUnblock is off")
        self.tray_items["toggle"].set_label("Turn off" if on else "Turn on")

    def notify(self, title, body):
        if Notify:
            try:
                Notify.Notification.new(title, body, os.path.join(DATA, "netunblock.png")).show()
            except GLib.Error:
                pass

    # ---------- window ----------
    def show_window(self):
        self.win.show()
        self.win.deiconify()
        self.win.present()
        self.update_live()

    def hide_to_tray(self):
        if self.indicator is None:
            self.win.iconify()                 # no tray here: keep it on the dock instead
            return
        self.win.hide()
        self.update_live()
        if not self.settings.get("tray_tip"):
            self.settings["tray_tip"] = True
            self.settings.save()
            self.notify("NetUnblock is still running",
                        "It keeps working in the background. Open it from the tray icon in the top bar, "
                        "or choose Exit there to turn it off.")

    def on_delete(self, *_):
        self.hide_to_tray()
        return True

    def exit_app(self):
        if self.exiting:
            return
        self.exiting = True
        self.cancel_auto()
        if self.live:
            self.live.stop()
        self.set_overlay(False)

        def done(_reply):
            if self.client:
                self.client.close()
            self.release()
            self.quit()
        # like upstream's Exit: DNS goes back to normal; the bypass stops unless it starts with the system
        self.service("app", done, active=False)

    def on_press(self, view, ev):
        self.press = (ev.button, ev.x_root, ev.y_root, ev.time)
        return False

    # ---------- page ----------
    def page(self, js):
        if self.page_ready:
            self.web.evaluate_javascript(js, -1, None, None, None, None, None)

    def on_page_message(self, ucm, res):
        try:
            text = res.get_js_value().to_string()
        except Exception:
            return
        self.on_page_text(text)

    def push_state(self):
        theme = self.settings.get("theme") if self.settings.get("theme") in THEMES else "ember"
        st = {"on": bool(self.svc.get("on")), "mode": self.svc.get("mode", 5), "auto": bool(self.svc.get("autostart")),
              "discord": bool(self.svc.get("discord")), "riot": False, "ver": VERSION, "theme": theme,
              "anim": self.settings.get("anim", True)}
        self.page("nuState(%s)" % json.dumps(st))
        self.refresh_tray()

    def log(self, s):
        self.add_line(time.strftime("%H:%M:%S") + "  " + s)

    def add_line(self, line):
        self.lines.append(line)
        self.page("nuLog(%s)" % js_str(line))

    def on_page_text(self, m):
        a = m.split(":")
        k = a[0]
        if k == "ready":
            self.page_ready = True
            for line in self.lines:
                self.page("nuLog(%s)" % js_str(line))
            self.page("nuGames(%s)" % json.dumps(netcheck.GAME_NAMES))
            self.push_state()
            self.push_update("")
        elif k == "toggle":
            self.cancel_auto()
            if self.svc.get("on"):
                self.service("stop")
            elif not self.svc.get("mode_chosen"):
                self.run_auto(first=True)      # first time on this PC: find the right mode for this network
            else:
                self.service("start")
        elif k == "opt" and len(a) == 3:
            v = a[2] == "1"
            if a[1] == "auto":
                self.set_autostart(v)
            elif a[1] == "discord":
                self.service("discord", on=v)
            self.push_state()
        elif k == "mode" and len(a) == 2 and a[1].isdigit() and modes.valid_mode(int(a[1])):
            self.cancel_auto()
            self.service("mode", mode=int(a[1]))
        elif k == "theme" and len(a) == 2 and a[1] in THEMES:
            self.settings["theme"] = a[1]
            self.settings.save()
        elif k == "anim" and len(a) == 2:
            self.settings["anim"] = a[1] != "0"
            self.settings.save()
            self.push_state()
        elif k == "test":
            self.run_tests()
        elif k == "net" and len(a) == 2:
            self.run_net_test(a[1])
        elif k == "auto":
            if self.auto_run:
                self.cancel_auto()
            else:
                self.run_auto(first=False)
        elif k == "regions":
            self.run_regions()
        elif k == "game" and len(a) == 2 and a[1].isdigit() and int(a[1]) < len(netcheck.GAME_NAMES):
            self.run_game(int(a[1]))
        elif k == "live":
            self.live_shown = len(a) == 2 and a[1] == "1"
            self.update_live()
        elif k == "overlay":
            self.set_overlay(len(a) == 2 and a[1] == "1")
        elif k == "update":
            self.run_update()
        elif k == "report":
            self.copy_report()
        elif k == "guide":
            self.show_text("Read before use", GUIDE)
        elif k == "support":
            self.show_support()
        elif k == "drag":
            if self.press is not None:
                button, x, y, t = self.press
                self.win.begin_move_drag(button, int(x), int(y), t)
        elif k == "min":
            self.win.iconify()
        elif k == "close":
            self.hide_to_tray()

    # ---------- service ----------
    def service(self, cmd, then=None, **args):
        """Ask the root service without blocking the window; `then(reply)` runs on the UI thread."""
        def run():
            r = self.client.call(cmd, **args)
            if not r.get("ok") and r.get("error") not in (None, "service not running"):
                GLib.idle_add(self.log, "Service: %s" % r.get("error"))
            if r.get("state"):
                GLib.idle_add(self.on_service, {"event": "state", "state": r["state"]})
            if then:
                GLib.idle_add(then, r)
        threading.Thread(target=run, daemon=True).start()

    def on_service(self, msg):
        ev = msg.get("event")
        if ev == "hello":
            self.service_ok = True
            hist = msg.get("log") or []
            if self.last_svc_line in hist:
                hist = hist[hist.index(self.last_svc_line) + 1:]
            for line in hist:
                self.add_line(line)
            if hist:
                self.last_svc_line = hist[-1]
            self.svc.update(msg.get("state") or {})
            if not self.exiting:
                self.service("app", active=True)
            self.push_state()
        elif ev == "state":
            self.svc.update(msg.get("state") or {})
            self.push_state()
        elif ev == "log":
            self.last_svc_line = msg["line"]
            self.add_line(msg["line"])
        elif ev == "down":
            if self.service_ok is not False:
                self.log("The NetUnblock service is not running. Start it with: sudo systemctl start netunblock "
                         "(or install it with sudo ./install.sh).")
            self.service_ok = False
            self.svc["on"] = False
            self.push_state()
        elif ev == "denied":
            self.log("This account may not control NetUnblock. Run the installer again as this user "
                     "(it lists the users in /etc/netunblock/users).")
        return False

    def set_autostart(self, on):
        """Upstream: Windows service + login task. Here: the service starts the bypass at boot, and an
        autostart entry opens the app in the tray at login (for the Discord fix)."""
        self.service("autostart", on=on)
        try:
            if on:
                os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
                exe = os.path.join(ROOT, "bin", "netunblock")
                with open(AUTOSTART, "w", encoding="utf-8") as f:
                    f.write("[Desktop Entry]\nType=Application\nName=NetUnblock\nComment=Opens NetUnblock in the "
                            "tray at login\nExec=%s --tray\nIcon=netunblock\nX-GNOME-Autostart-enabled=true\n"
                            "NoDisplay=true\n" % exe)
            elif os.path.exists(AUTOSTART):
                os.remove(AUTOSTART)
        except OSError as e:
            self.log("Could not change the login entry: %s" % e)

    # ---------- Auto mode ----------
    def push_auto(self, running, text):
        self.page("nuAuto(%s)" % json.dumps({"running": running, "text": text}))

    def cancel_auto(self):
        if not self.auto_run:
            return
        self.auto_run = 0
        self.log("Auto mode: stopped.")
        self.push_auto(False, "Stopped")

    @staticmethod
    def short(m):
        return modes.NAMES[m]

    def run_auto(self, first):
        run = self.auto_run = next(self.counter)
        before = self.svc.get("mode", modes.DEFAULT_MODE)
        self.log("Auto mode: testing the modes...")
        if first:
            self.page("nuAutoOpen()")
        self.push_auto(True, "Checking your connection...")

        def ui(f, *a):
            GLib.idle_add(lambda: (f(*a) if self.auto_run == run else None) and False)

        def work():
            end, best, score = None, -1, 0
            if netcheck.site_test("www.google.com") == netcheck.NOANSWER:
                end = "No internet connection"
            else:
                for m in netcheck.AUTO_ORDER:
                    if self.auto_run != run:
                        return
                    ui(self.push_auto, True, "Testing %s..." % self.short(m))
                    r = self.client.call("start", mode=m)      # switch and make sure the engine runs
                    if r.get("state"):
                        GLib.idle_add(self.on_service, {"event": "state", "state": r["state"]})
                    if not r.get("ok") or not r["state"].get("on"):
                        end = "Could not start the bypass (%s)" % (r.get("error") or "see Activity")
                        break
                    time.sleep(1.5)                            # let the engine settle
                    ok = netcheck.count_open()
                    if self.auto_run != run:
                        return
                    ui(self.log, "Auto mode: %s opened %d of %d test sites." % (self.short(m), ok, len(netcheck.AUTO_SITES)))
                    if ok > score:
                        score, best = ok, m
                    if ok >= len(netcheck.AUTO_SITES) - 1:
                        break

            def finish():
                if self.auto_run != run:
                    return False
                nonlocal end
                if best >= 0:
                    self.service("start", mode=best)
                    end = "Picked %s · opened %d of %d test sites" % (self.short(best), score, len(netcheck.AUTO_SITES))
                elif end is None:
                    self.service("start", mode=before)
                    end = "No mode got through on this network"
                self.auto_run = 0
                self.log("Auto mode: %s." % end)
                self.push_auto(False, end)
                return False
            GLib.idle_add(finish)
        threading.Thread(target=work, daemon=True, name="auto").start()

    # ---------- Test sites ----------
    def run_tests(self):
        self.log("Testing...")

        def work():
            for url in netcheck.TEST_URLS:
                host, res, ms = netcheck.test_url(url)
                GLib.idle_add(self.log, "%-28s %s  %d ms" % (host, res, ms))
        threading.Thread(target=work, daemon=True, name="tests").start()

    # ---------- check my game ----------
    def run_game(self, i):
        run = self.game_run = next(self.counter)
        parts = netcheck.game_parts(i)

        def push(done):
            rows = [{"name": p["name"], "r": p["r"]} for p in parts]
            self.page("nuGame(%s)" % json.dumps({"i": i, "done": done, "on": bool(self.svc.get("on")), "rows": rows}))
            return False
        push(False)

        def work():
            netcheck.check_game(parts, lambda: GLib.idle_add(lambda: run == self.game_run and push(False)))

            def fin():
                if run != self.game_run:
                    return False
                push(True)
                word = {netcheck.OK: "OK", netcheck.BLOCKED: "BLOCKED"}
                self.log("Game check: %s: %s" % (netcheck.GAME_NAMES[i], ", ".join(
                    "%s %s" % (p["name"], word.get(p["r"], "no answer")) for p in parts)))
                return False
            GLib.idle_add(fin)
        threading.Thread(target=work, daemon=True, name="game").start()

    # ---------- ping by region ----------
    def run_regions(self):
        run = self.region_run = next(self.counter)

        def show(rows):
            GLib.idle_add(lambda: run == self.region_run and self.page("nuRegions(%s)" % json.dumps(rows, ensure_ascii=False)) and False)
        threading.Thread(target=netcheck.measure_regions,
                         args=(show, lambda: run != self.region_run or self.exiting), daemon=True).start()

    # ---------- network test ----------
    def run_net_test(self, what):
        if self.net_test:
            self.net_test.cancel()
            self.net_test = None
        if what not in ("full", "ping"):
            return
        mine = None

        def show(d):
            GLib.idle_add(lambda: self.net_test is mine and self.page("nuNet(%s)" % json.dumps(d)) and False)
        mine = netcheck.NetTest(show, lambda s: GLib.idle_add(self.log, s))
        self.net_test = mine
        threading.Thread(target=mine.run, args=(what == "full",), daemon=True, name="nettest").start()

    # ---------- live ping + overlay ----------
    def update_live(self):
        visible = self.win.get_visible() and not (self.win.get_window() and
                                                  self.win.get_window().get_state() & Gdk.WindowState.ICONIFIED)
        want = (self.live_shown and visible) or self.overlay is not None
        if want and self.live is None:
            self.live = netcheck.LivePing(lambda p: GLib.idle_add(self.push_live, p))
        elif not want and self.live is not None:
            p, self.live = self.live, None
            p.stop()
            if p.average >= 0:
                self.log("Live ping: average %d ms, %d lag spikes, loss %.1f%%." % (round(p.average), p.spikes, p.loss))
        return False

    def push_live(self, p):
        if p is not self.live:
            return False
        snap = p.snapshot()
        if self.overlay is not None:
            try:
                self.overlay.stdin.write(json.dumps(snap) + "\n")
                self.overlay.stdin.flush()
            except (OSError, ValueError):
                self.overlay = None
                self.page("nuOverlay(false)")
        if self.live_shown:
            self.page("nuLive(%s)" % json.dumps(snap))
        return False

    def set_overlay(self, on):
        if on and self.overlay is None:
            env = dict(os.environ, GDK_BACKEND="x11")      # X11 windows may stay on top; Wayland ones may not
            try:
                self.overlay = subprocess.Popen([sys.executable, "-m", "netunblock.overlay"], cwd=ROOT, env=env,
                                                stdin=subprocess.PIPE, text=True)
            except OSError as e:
                self.log("Could not open the ping overlay: %s" % e)
        elif not on and self.overlay is not None:
            try:
                self.overlay.stdin.close()
                self.overlay.terminate()
            except OSError:
                pass
            self.overlay = None
        self.update_live()
        self.page("nuOverlay(%s)" % ("true" if self.overlay else "false"))

    # ---------- updates ----------
    def push_update(self, text):
        self.page("nuUpdate(%s)" % json.dumps({"ver": self.newest or "", "busy": self.updating, "text": text}))

    def watch_updates(self):
        """Asks GitHub for the newest version number shortly after the start, then once a day (as upstream)."""
        def work():
            try:
                v = updates.latest()
                GLib.idle_add(self.found_version, v)
                delay = 24 * 3600
            except Exception:
                delay = 600
            GLib.timeout_add_seconds(delay, self.watch_updates)
        threading.Thread(target=work, daemon=True).start()
        return False

    def found_version(self, v):
        if v and updates.newer(v, VERSION) and v != self.newest:
            self.newest = v
            self.log("NetUnblock for Linux %s is out." % v)
            self.push_update("")
        return False

    def run_update(self):
        """The Windows app installs its update itself; here it opens the Linux release's page."""
        if self.newest:
            self.open_url(updates.release_url(self.newest))
            self.push_update("Release notes opened. Update with git pull, then sudo ./install.sh")
            return
        if self.updating:
            return
        self.updating = True
        self.push_update("Looking for updates...")

        def work():
            try:
                v = updates.latest()
                GLib.idle_add(self.found_version, v)
                text = "" if v and updates.newer(v, VERSION) else "You have the newest version"
            except Exception as e:
                text = "Could not check: %s" % e
            def fin():
                self.updating = False
                self.push_update(text)
                return False
            GLib.idle_add(fin)
        threading.Thread(target=work, daemon=True).start()

    # ---------- report ----------
    def report(self):
        """What is needed to help someone, without anything personal: no user name, addresses or network names."""
        osname = ""
        try:
            with open("/etc/os-release", encoding="utf-8") as f:
                osname = dict(l.rstrip().split("=", 1) for l in f if "=" in l).get("PRETTY_NAME", "").strip('"')
        except OSError:
            pass
        conn = ""
        try:
            out = subprocess.run(["nmcli", "-t", "-f", "TYPE,STATE", "device"], capture_output=True, text=True,
                                 timeout=5).stdout
            conn = ", ".join(sorted({l.split(":")[0] for l in out.splitlines() if l.endswith(":connected")}))
        except (OSError, subprocess.TimeoutExpired):
            pass
        s = self.svc
        lines = ["NetUnblock for Linux %s report" % VERSION,
                 "System: %s, kernel %s" % (osname, platform.release()),
                 "On: %s%s" % ("yes" if s.get("on") else "no", " (starts with the system)" if s.get("autostart") else ""),
                 "Mode: %s, decoy distance %s" % (modes.NAMES.get(s.get("mode"), "?"), s.get("hops")),
                 "Discord fix: %s%s" % ("on" if s.get("discord") else "off",
                                         ", all lookups redirected (Cloudflare range blocked)" if s.get("range_blocked") else ""),
                 "Service: %s" % ("running" if self.service_ok else "not running"),
                 "Connection: %s" % (conn or "unknown"), "", "Activity:"]
        lines += list(self.lines)[-60:]
        text = "\n".join(lines) + "\n"
        text = text.replace(os.path.expanduser("~"), "~")
        return re.sub(r"\b(?!127\.0\.0\.1\b)(\d{1,3}\.){3}\d{1,3}\b", "x.x.x.x", text)

    def copy_report(self):
        ok = True
        try:
            cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            cb.set_text(self.report(), -1)
            cb.store()
        except Exception:
            ok = False
        self.page("nuReport(%s)" % ("true" if ok else "false"))

    # ---------- dialogs ----------
    def show_text(self, title, text):
        d = Gtk.Dialog(title=title, transient_for=self.win, modal=True)
        d.add_button("OK", Gtk.ResponseType.OK)
        d.set_default_size(560, 460)
        tv = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD,
                          left_margin=14, right_margin=14, top_margin=12, bottom_margin=12)
        tv.get_buffer().set_text(text)
        sw = Gtk.ScrolledWindow(vexpand=True)
        sw.add(tv)
        d.get_content_area().pack_start(sw, True, True, 0)
        d.show_all()
        d.run()
        d.destroy()

    def show_support(self):
        info = {}
        try:
            with open(os.path.join(DATA, "donate.txt"), encoding="utf-8") as f:
                info = dict(l.strip().split("=", 1) for l in f if "=" in l and not l.startswith("#"))
        except OSError:
            pass
        d = Gtk.Dialog(title="Support NetUnblock", transient_for=self.win, modal=True)
        d.add_button("Close", Gtk.ResponseType.CLOSE)
        box = d.get_content_area()
        box.set_spacing(10)
        box.set_border_width(18)
        lab = Gtk.Label(wrap=True, max_width_chars=44, justify=Gtk.Justification.CENTER)
        lab.set_markup("NetUnblock is made by its original author; this is an unofficial Linux port of it.\n"
                       "If it helps you, support the original project:")
        box.pack_start(lab, False, False, 0)
        qr = os.path.join(DATA, "upi_qr.png")
        if os.path.exists(qr):
            pb = GdkPixbuf.Pixbuf.new_from_file(qr)
            pb = pb.scale_simple(200, 200 * pb.get_height() // max(1, pb.get_width()), GdkPixbuf.InterpType.NEAREST)
            box.pack_start(Gtk.Image.new_from_pixbuf(pb), False, False, 0)
        if info.get("upi_id"):
            box.pack_start(Gtk.Label(label="India (UPI): " + info["upi_id"], selectable=True), False, False, 0)
        for key, label in (("international", "Outside India: Ko-fi"), ("github", "NetUnblock on GitHub")):
            if info.get(key):
                box.pack_start(Gtk.LinkButton(uri=info[key], label=label), False, False, 0)
        d.show_all()
        d.run()
        d.destroy()

    def open_url(self, url):
        try:
            Gtk.show_uri_on_window(self.win, url, Gdk.CURRENT_TIME)
        except GLib.Error:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    app = NetUnblockApp()
    sys.exit(app.run(sys.argv))


if __name__ == "__main__":
    main()
