"""How many hops away the network's filter is (port of upstream's FilterProbe), for Mode 5's decoy TTL.

Small web requests naming a blocked site are sent with a growing lifetime (TTL); the first one that gets
an answer (a block page or a reset) shows the filter's distance. The same with a harmless name shows
where the real server is, for comparison. The probe's packets carry PROBE_MARK, so the engine leaves them
alone (upstream used the OPTIONS method because GoodbyeDPI ignores it; nfqws does not).
"""
import socket
import threading
import time

from .modes import PROBE_MARK

MAX_HOPS = 12
TARGET = ("104.16.0.1", 2053)
NAMES = ("store.steampowered.com", "gosredirector.ea.com", "sg-hyp-api.hoyoverse.com", "discord.com")
SO_MARK = getattr(socket, "SO_MARK", 36)


def answered(name: str, ttl: int, mark: bool = True) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if mark:
                s.setsockopt(socket.SOL_SOCKET, SO_MARK, PROBE_MARK)
            s.settimeout(3)
            s.connect(TARGET)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
            s.settimeout(1.2)
            s.sendall(("OPTIONS / HTTP/1.1\r\nHost: %s\r\n\r\n" % name).encode())
            try:
                return len(s.recv(16)) > 0
            except (ConnectionResetError, ConnectionAbortedError):
                return True
            except socket.timeout:
                return False
    except OSError:
        return False


def first(name: str, mark: bool = True) -> int:
    """Smallest TTL that gets an answer; the next one must agree, so one stray reset cannot mislead."""
    hit = [False] * (MAX_HOPS + 2)

    def run(h):
        hit[h] = answered(name, h, mark) or answered(name, h, mark)

    ts = [threading.Thread(target=run, args=(h,), daemon=True) for h in range(1, MAX_HOPS + 2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(12)
    for h in range(1, MAX_HOPS + 1):
        if hit[h] and hit[h + 1]:
            return h
    return 0


def distance(stop=lambda: False, mark: bool = True) -> int:
    """Hops to the filter, or 0 when no filter answers before the real server."""
    for _ in range(3):
        if stop():
            return 0
        server = first("example.com", mark)
        for name in NAMES:
            f = first(name, mark)
            if 0 < f and 0 < server and f < server:
                return f
        if server > 0:
            return 0
        time.sleep(5)          # a fresh connection may need a moment
    return 0
