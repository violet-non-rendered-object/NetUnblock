"""Tiny local DNS server for the Discord fix (port of upstream's DiscordDns).

Discord names are answered with an unblocked Cloudflare address; everything else is forwarded unchanged to
the network's own DNS servers (plus 8.8.8.8 and 1.1.1.1), asking all at once and passing on the first reply.
On networks that drop a whole block of Cloudflare addresses (162.159.x.x: Discord, X, Medium, Vimeo,
Quora...), those addresses in every answer are swapped for one that works, since every Cloudflare
address serves every Cloudflare site.

systemd-resolved sends all lookups here while the fix is on (see resolved.py).
"""
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

CF_IP = "104.16.0.1"
DISCORD_SUFFIXES = ("discord.com", "discord.gg", "discord.media", "discordapp.com", "discordapp.net",
                    "discord.dev", "discord.new", "discord.co")
# Riot's patch/download CDN flips between Cloudflare and CloudFront; the CloudFront route is blocked.
RIOT_SUFFIXES = ("riotcdn.net",)


# ---------- packet helpers (pure) ----------

def parse_question(p: bytes):
    """-> (lowercase name, qtype, offset just past the question) or None."""
    if len(p) < 17:
        return None
    labels, off = [], 12
    while off < len(p) and p[off] != 0:
        n = p[off]
        if n > 63 or off + 1 + n > len(p):
            return None
        labels.append(p[off + 1:off + 1 + n].decode("ascii", "replace"))
        off += 1 + n
    off += 1
    if off + 4 > len(p):
        return None
    qtype = (p[off] << 8) | p[off + 1]
    return ".".join(labels).lower(), qtype, off + 4


def matches(name: str, suffixes) -> bool:
    return any(name == s or name.endswith("." + s) for s in suffixes)


def build_answer(q: bytes, qend: int, qtype: int, ip: bytes) -> bytes:
    """A record for type A; an empty NOERROR answer for anything else, so IPv4 is used."""
    a = qtype == 1
    out = q[0:2] + b"\x81\x80" + struct.pack(">HHHH", 1, 1 if a else 0, 0, 0) + q[12:qend]
    if a:
        out += b"\xc0\x0c\x00\x01\x00\x01" + struct.pack(">IH", 60, 4) + ip
    return out


def _skip_name(p: bytes, o: int) -> int:
    while p[o] != 0:
        if p[o] & 0xC0 == 0xC0:
            return o + 2
        o += p[o] + 1
    return o + 1


def replace_blocked(p: bytes, ip: bytes) -> bytes:
    """Swap 162.159.x.x in A records and in HTTPS records' ipv4hint for `ip`."""
    b = bytearray(p)

    def swap(o):
        if b[o] == 162 and b[o + 1] == 159:
            b[o:o + 4] = ip

    o = 12
    for _ in range((b[4] << 8) | b[5]):
        o = _skip_name(b, o) + 4
    for _ in range((b[6] << 8) | b[7]):
        o = _skip_name(b, o)
        rtype = (b[o] << 8) | b[o + 1]
        rlen = (b[o + 8] << 8) | b[o + 9]
        end = o + 10 + rlen
        o += 10
        if rtype == 1 and rlen == 4:
            swap(o)
        elif rtype == 65:   # HTTPS: browsers also take addresses from "ipv4hint" (key 4)
            k = _skip_name(b, o + 2)
            while k + 4 <= end:
                key = (b[k] << 8) | b[k + 1]
                ln = (b[k + 2] << 8) | b[k + 3]
                k += 4
                if key == 4:
                    i = k
                    while i + 4 <= k + ln and i + 4 <= end:
                        swap(i)
                        i += 4
                k += ln
        o = end
    return bytes(b)


def reachable(ip: str, port: int = 443, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


# ---------- server ----------

class RedirectDns:
    def __init__(self, port: int, upstreams, log, ip: str = CF_IP, upstream_port: int = 53,
                 reject_loopback: bool = True):
        self.port = port
        self.upstream_port = upstream_port
        self.reject_loopback = reject_loopback   # never forward to ourselves
        self.ip = ip
        self.ip_bytes = socket.inet_aton(ip)
        self.log = log
        self.suffixes = DISCORD_SUFFIXES
        self.upstreams = []
        self.set_upstreams(upstreams)
        self.range_blocked = False
        self.on_changed = None       # called when the Cloudflare range check flips (flush caches)
        self.running = False
        self._socks = []
        self._pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix="dns")

    def set_suffixes(self, suffixes):
        self.suffixes = tuple(suffixes)

    def set_upstreams(self, ips):
        good = []
        for u in ips:
            try:
                socket.inet_aton(u)
            except OSError:
                continue
            if (not self.reject_loopback or not u.startswith("127.")) and u not in good:
                good.append(u)
        self.upstreams = good

    def start(self) -> bool:
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.bind(("127.0.0.1", self.port))
            t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            t.bind(("127.0.0.1", self.port))
            t.listen(16)
        except OSError as e:
            self.log("Redirect DNS could not start: %s (is another DNS tool using port %d?)" % (e, self.port))
            return False
        self._socks = [u, t]
        self.running = True
        threading.Thread(target=self._udp_loop, args=(u,), daemon=True, name="dns-udp").start()
        threading.Thread(target=self._tcp_loop, args=(t,), daemon=True, name="dns-tcp").start()
        return True

    def stop(self):
        self.running = False
        for s in self._socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
        self._socks = []

    # Runs on every new network; nothing is swapped where the addresses work.
    def check_range(self):
        def run():
            blocked = (not reachable("162.159.140.229") and not reachable("162.159.152.4")
                       and reachable(self.ip))
            if blocked and not self.range_blocked:
                self.log("This network blocks part of Cloudflare; sites there (X, Medium, Vimeo...) "
                         "now use a working address.")
            changed = blocked != self.range_blocked
            self.range_blocked = blocked
            if changed and self.on_changed:
                self.on_changed()
        threading.Thread(target=run, daemon=True, name="dns-range").start()

    def answer(self, q: bytes):
        """Local answer for a redirected name, else None."""
        try:
            pq = parse_question(q)
        except Exception:
            pq = None
        if pq and matches(pq[0], self.suffixes):
            return build_answer(q, pq[2], pq[1], self.ip_bytes)
        return None

    def _fix(self, resp: bytes) -> bytes:
        if self.range_blocked:
            try:
                return replace_blocked(resp, self.ip_bytes)
            except Exception:
                return resp
        return resp

    def forward_udp(self, q: bytes, timeout: float = 2.0):
        ups = list(self.upstreams)
        if not ups:
            return None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for _ in range(2):
                for up in ups:
                    try:
                        s.sendto(q, (up, self.upstream_port))
                    except OSError:
                        pass
                deadline = time.monotonic() + timeout
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    s.settimeout(left)
                    try:
                        r, addr = s.recvfrom(4096)
                    except socket.timeout:
                        break
                    except OSError:
                        continue
                    # must answer this query (same id) and come from one of our servers
                    if len(r) >= 12 and r[:2] == q[:2] and addr[0] in ups:
                        return self._fix(r)
        return None

    def forward_tcp(self, q: bytes):
        for up in list(self.upstreams):
            try:
                with socket.create_connection((up, self.upstream_port), timeout=3) as s:
                    s.settimeout(4)
                    s.sendall(struct.pack(">H", len(q)) + q)
                    n = struct.unpack(">H", _recv_exact(s, 2))[0]
                    return self._fix(_recv_exact(s, n))
            except (OSError, ValueError):
                continue
        return None

    def _udp_loop(self, sock):
        while self.running:
            try:
                q, client = sock.recvfrom(4096)
            except OSError:
                if self.running:
                    continue
                break
            if not self.running:
                break                    # shutdown() wakes recvfrom with an empty datagram
            if len(q) < 12:
                continue                 # not a DNS message
            self._pool.submit(self._handle_udp, sock, q, client)

    def _handle_udp(self, sock, q, client):
        r = self.answer(q) or self.forward_udp(q)
        if r:
            try:
                sock.sendto(r, client)
            except OSError:
                pass

    def _tcp_loop(self, sock):
        while self.running:
            try:
                c, _ = sock.accept()
            except OSError:
                if self.running:
                    continue
                break
            self._pool.submit(self._handle_tcp, c)

    def _handle_tcp(self, c):
        with c:
            try:
                c.settimeout(5)
                while True:
                    n = struct.unpack(">H", _recv_exact(c, 2))[0]
                    q = _recv_exact(c, n)
                    r = self.answer(q) or self.forward_tcp(q)
                    if not r:
                        return
                    c.sendall(struct.pack(">H", len(r)) + r)
            except (OSError, ValueError):
                return


def _recv_exact(s, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ValueError("closed")
        buf += chunk
    return buf
