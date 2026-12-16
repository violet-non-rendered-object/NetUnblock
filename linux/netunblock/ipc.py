"""Client side of the service socket: commands with replies, plus pushed events (log lines, state)."""
import itertools
import json
import socket
import threading

from .daemon import SOCK_PATH


class Client:
    """Connects in the background and reconnects when the service restarts.

    on_event(msg) is called from the reader thread for every pushed message: hello (state + log history),
    state, log, denied, and {"event": "down"} when the connection is lost.
    """

    def __init__(self, on_event, path: str = SOCK_PATH):
        self.path = path
        self.on_event = on_event
        self.sock = None
        self.ids = itertools.count(1)
        self.waiting = {}
        self.lock = threading.Lock()
        self.closed = False
        self.connected = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="ipc").start()

    def _loop(self):
        import time
        announced_down = False
        while not self.closed:
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(self.path)
            except OSError:
                if not announced_down:
                    self.on_event({"event": "down"})
                    announced_down = True
                time.sleep(1.5)
                continue
            self.sock = s
            self.connected.set()
            announced_down = False
            try:
                for line in s.makefile("r", encoding="utf-8"):
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if "id" in msg and msg["id"] in self.waiting:
                        slot = self.waiting.pop(msg["id"])
                        slot[1] = msg
                        slot[0].set()
                    elif "event" in msg:
                        self.on_event(msg)
            except OSError:
                pass
            self.connected.clear()
            self.sock = None
            for slot in list(self.waiting.values()):
                slot[0].set()
            if not self.closed:
                self.on_event({"event": "down"})
                announced_down = True
                time.sleep(1)

    def call(self, cmd: str, timeout: float = 30, **args) -> dict:
        """Blocking request; returns the reply ({"ok": ..., "state": ...}) or {"ok": False, "error": ...}."""
        if not self.connected.wait(3) or self.sock is None:
            return {"ok": False, "error": "service not running"}
        i = next(self.ids)
        slot = [threading.Event(), None]
        self.waiting[i] = slot
        try:
            with self.lock:
                self.sock.sendall((json.dumps({"id": i, "cmd": cmd, "args": args}) + "\n").encode())
        except OSError as e:
            self.waiting.pop(i, None)
            return {"ok": False, "error": str(e)}
        slot[0].wait(timeout)
        self.waiting.pop(i, None)
        return slot[1] or {"ok": False, "error": "no reply"}

    def close(self):
        self.closed = True
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
