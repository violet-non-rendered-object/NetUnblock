"""Small always-on-top live ping graph in the top-right corner (port of upstream's PingOverlay).

Clicks pass through it and it never takes the focus. It is an ordinary window, nothing is injected into the
game, so it does not show over exclusive full screen. It runs as its own X11 (XWayland) process because
GNOME does not let Wayland windows stay on top; it shows over games that run through XWayland (most
Steam/Proton games). Reads LivePing snapshots as JSON lines on stdin; exits when stdin closes.
"""
import json
import os
import sys

os.environ.setdefault("GDK_BACKEND", "x11")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
import cairo  # noqa: E402

from .netcheck import is_spike, median  # noqa: E402

W, H = 210, 58


class Overlay(Gtk.Window):
    def __init__(self):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.data = {"v": [], "loss": 0}
        self.set_app_paintable(True)
        self.set_keep_above(True)
        self.set_accept_focus(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        self.set_default_size(W, H)
        vis = self.get_screen().get_rgba_visual()
        if vis:
            self.set_visual(vis)
        mon = Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(0)
        a = mon.get_workarea()
        self.move(a.x + a.width - W - 14, a.y + 14)
        self.connect("draw", self.draw)
        self.connect("realize", lambda w: w.get_window().input_shape_combine_region(cairo.Region(), 0, 0))
        GLib.io_add_watch(GLib.IOChannel.unix_new(sys.stdin.fileno()), GLib.PRIORITY_DEFAULT,
                          GLib.IOCondition.IN | GLib.IOCondition.HUP, self.read)

    def read(self, ch, cond):
        line = sys.stdin.readline()
        if not line:
            Gtk.main_quit()
            return False
        try:
            self.data = json.loads(line)
        except ValueError:
            return True
        self.queue_draw()
        return True

    def draw(self, w, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(14 / 255, 12 / 255, 18 / 255, 0.82)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        v = self.data.get("v") or []
        now = v[-1] if v else -1
        usual = median(v)
        if now < 0 or now > 150:
            col = (1, 110 / 255, 110 / 255)
        elif now > 90 or is_spike(now, usual):
            col = (1, 205 / 255, 110 / 255)
        else:
            col = (120 / 255, 225 / 255, 150 / 255)
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(22)
        cr.set_source_rgb(*col)
        cr.move_to(8, 30)
        cr.show_text("..." if not v else "lost" if now < 0 else str(round(now)))
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(10)
        cr.set_source_rgb(190 / 255, 190 / 255, 200 / 255)
        cr.move_to(9, 49)
        cr.show_text("ms  loss %d%%" % round(self.data.get("loss") or 0))
        x0, w, top, h, n = 80, 122, 8, 42, 60
        part = v[-n:]
        top_ms = max([100] + [x for x in part if x >= 0])
        step = w / n
        for i, x in enumerate(part):
            bad = x < 0 or is_spike(x, usual)
            bh = h if x < 0 else max(2, x / top_ms * h)
            cr.set_source_rgb(*((1, 110 / 255, 110 / 255) if bad else (150 / 255, 170 / 255, 1)))
            cr.rectangle(x0 + w - (len(part) - i) * step, top + h - bh, step - 0.5, bh)
            cr.fill()
        return True


def main():
    o = Overlay()
    o.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
