"""Network tools behind the window (ports of upstream's Tools.cs and NetTest.cs). None of them need root.

SiteCheck opens a real connection the way a game does; "blocked" means the connection opened and was then
cut or answered by somebody else (the network reads the server name in the TLS hello).
"""
import http.client
import os
import random
import socket
import ssl
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

OK, BLOCKED, NOANSWER = "ok", "blocked", "noanswer"


def _ipv4(host):
    try:
        return [a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)]
    except OSError:
        return []


def _connect(host, port, timeout):
    for ip in list(dict.fromkeys(_ipv4(host)))[:3]:
        try:
            return socket.create_connection((ip, port), timeout=timeout)
        except OSError:
            continue
    return None


def site_once(host, port=443, tls=True):
    c = _connect(host, port, 3)
    if c is None:
        return NOANSWER
    with c:
        if not tls:
            return OK
        c.settimeout(5)
        try:
            ctx = ssl.create_default_context()
            with ctx.wrap_socket(c, server_hostname=host):
                return OK
        except (OSError, ssl.SSLError):
            return BLOCKED


def site_test(host, port=443, tls=True):
    """A single failure can be plain bad Wi-Fi, so it only counts when the second try fails too."""
    r = site_once(host, port, tls)
    return r if r == OK else site_once(host, port, tls)


# ---------- Auto mode ("Find the best mode") ----------
AUTO_ORDER = (5, 1, 2, 3, 4)
AUTO_SITES = ("store.steampowered.com", "sg-hyp-api.hoyoverse.com", "auth.riotgames.com", "accounts.ea.com",
              "store.epicgames.com", "www.roblox.com", "steamcommunity.com", "www.twitch.tv", "account.battle.net",
              "public-ubiservices.ubi.com")


def count_open(sites=AUTO_SITES) -> int:
    with ThreadPoolExecutor(len(sites)) as ex:
        return sum(1 for r in ex.map(site_test, sites) if r == OK)


# ---------- Test sites ----------
TEST_URLS = ("https://www.roblox.com/", "https://accounts.ea.com/", "https://store.steampowered.com/",
             "https://discord.com/", "https://sg-hyp-api.hoyoverse.com/", "https://www.google.com/")


def test_url(url):
    """'OK (status)' for any HTTP answer, else 'BLOCKED (reason)'. -> (host, result, ms)"""
    host = url.split("/")[2]
    t = time.monotonic()
    try:
        c = http.client.HTTPSConnection(host, timeout=8, context=ssl.create_default_context())
        c.request("GET", "/", headers={"User-Agent": "Mozilla/5.0 NetUnblock"})
        res = "OK (%d)" % c.getresponse().status
        c.close()
    except (OSError, ssl.SSLError, http.client.HTTPException) as e:
        reason = {ConnectionResetError: "connection reset", TimeoutError: "timeout",
                  socket.timeout: "timeout"}.get(type(e), type(e).__name__)
        res = "BLOCKED (%s)" % reason
    return host, res, int((time.monotonic() - t) * 1000)


# ---------- Check my game ----------
# name | part=host[:port][!] ...   ("!" = the server does not speak TLS, so only the connection is checked)
# Valorant and League of Legends are left out: Riot's Vanguard anti-cheat does not run on Linux.
GAMES_TABLE = (
    "Steam (CS2, Dota 2)|Login=login.steampowered.com|Store=store.steampowered.com|Community=steamcommunity.com|Game services=api.steampowered.com",
    "EA (FC, Battlefield, Apex, A Way Out)|Login=accounts.ea.com|Account=signin.ea.com|Store=www.ea.com|Game server=winter15.gosredirector.ea.com:42230!|Game services=gateway.ea.com",
    "Ubisoft|Login=public-ubiservices.ubi.com|Connect=connect.ubisoft.com|Store=store.ubisoft.com|Account=account.ubisoft.com",
    "Fortnite|Login=account-public-service-prod.ol.epicgames.com|Store=store.epicgames.com|Game server=fortnite-public-service-prod11.ol.epicgames.com|Chat and friends=xmpp-service-prod.ol.epicgames.com",
    "Rocket League|Login=account-public-service-prod.ol.epicgames.com|Store=store.epicgames.com|Website=www.rocketleague.com|Anti-cheat=modules-cdn.eac-prod.on.epicgames.com",
    "Genshin Impact|Login=hk4e-sdk-os.hoyoverse.com|Game server=osasiadispatch.yuanshen.com|Updates=autopatchhk.yuanshen.com|Launcher=sg-hyp-api.hoyoverse.com",
    "Honkai: Star Rail|Login=account.hoyoverse.com|Game server=globaldp-prod-os01.starrails.com|Launcher=sg-hyp-api.hoyoverse.com|Website=hsr.hoyoverse.com",
    "Wuthering Waves|Launcher=prod-alicdn-gamestarter.kurogame.com|Website=wutheringwaves.kurogames.com",
    "Roblox|Login=auth.roblox.com|Website=www.roblox.com|Joining a game=gamejoin.roblox.com|Updates=setup.rbxcdn.com",
    "Minecraft Java|Login=login.live.com|Game services=api.minecraftservices.com|Joining a server=sessionserver.mojang.com|Updates=piston-data.mojang.com|Hypixel=mc.hypixel.net:25565!",
    "Xbox and Forza|Login=login.live.com|Xbox sign-in=user.auth.xboxlive.com|Multiplayer=sessiondirectory.xboxlive.com|Game services=title.mgt.xboxlive.com",
    "Call of Duty|Login=s.activision.com|Account=profile.callofduty.com|Game server=prod.umbrella.demonware.net|Matchmaking=prod.uno.demonware.net",
    "Overwatch 2 and Battle.net|Login=account.battle.net|Game server=kr.actual.battle.net:1119|Store=shop.battle.net|Website=overwatch.blizzard.com",
    "GTA Online and Red Dead|Login=signin.rockstargames.com|Game server=prod.ros.rockstargames.com|Social Club=socialclub.rockstargames.com",
    "PUBG|Login=accounts.krafton.com|Game server=prod-live-front.playbattlegrounds.com|Website=www.pubg.com|Anti-cheat=www.battleye.com",
    "Free Fire|Login=100067.connect.garena.com|Game server=loginbp.ggblueshark.com|Account=sso.garena.com",
    "Clash of Clans|Login=id.supercell.com|Game server=game.clashofclans.com:9339!|Store=store.supercell.com",
    "Clash Royale|Login=id.supercell.com|Game server=game.clashroyaleapp.com:9339!|Store=store.supercell.com",
    "Brawl Stars|Login=id.supercell.com|Game server=game.brawlstarsgame.com:9339!|Store=store.supercell.com",
    "Mobile Legends|Account=mtacc.mobilelegends.com|Game server=login.ml.youngjoygame.com:30021!|Website=m.mobilelegends.com",
    "Phasmophobia|Steam=store.steampowered.com|Server list=ns.photonengine.io|Game server=ns.photonengine.io:19093",
    "Elden Ring and Nightreign|Steam=store.steampowered.com|Game server=cl-steam.fromsoftware-game.net|Website=en.bandainamcoent.eu",
    "Dead by Daylight|Game server=steam.live.bhvrdbd.com|Website=www.deadbydaylight.com|Anti-cheat=modules-cdn.eac-prod.on.epicgames.com",
    "Warframe|Login=api.warframe.com|Updates=content.warframe.com|Game server=origin.warframe.com",
    "War Thunder|Login=login.gaijin.net|Account=auth.gaijinent.com|Store=store.gaijin.net",
    "Final Fantasy XIV|Login=frontier.ffxiv.com|Account=secure.square-enix.com|Game server=neolobby01.ffxiv.com:54994!",
    "ARC Raiders and The Finals|Login=id.embark.games|Website=www.arcraiders.com|Anti-cheat=modules-cdn.eac-prod.on.epicgames.com",
    "Escape from Tarkov|Launcher=launcher.escapefromtarkov.com|Game server=prod.escapefromtarkov.com|Website=www.escapefromtarkov.com",
    "Discord|App=discord.com|Chat=gateway.discord.gg|Pictures=cdn.discordapp.com",
)

GAME_NAMES = [t.split("|")[0] for t in GAMES_TABLE]


def game_parts(i):
    parts = []
    for p in GAMES_TABLE[i].split("|")[1:]:
        name, h = p.split("=", 1)
        tls = not h.endswith("!")
        hp = h.rstrip("!").split(":")
        parts.append({"name": name, "host": hp[0], "port": int(hp[1]) if len(hp) > 1 else 443, "tls": tls, "r": ""})
    return parts


def check_game(parts, progress):
    """Tests every part at once and reports after each one."""
    lock = threading.Lock()

    def one(p):
        r = site_test(p["host"], p["port"], p["tls"])
        with lock:
            p["r"] = r
            progress()
    with ThreadPoolExecutor(len(parts)) as ex:
        list(ex.map(one, parts))


# ---------- ping by region ----------
REGIONS = (("Mumbai", "ap-south-1"), ("Singapore", "ap-southeast-1"), ("Hong Kong", "ap-east-1"),
           ("Tokyo", "ap-northeast-1"), ("Seoul", "ap-northeast-2"), ("Dubai", "me-central-1"),
           ("Sydney", "ap-southeast-2"), ("Paris", "eu-west-3"), ("London", "eu-west-2"),
           ("Frankfurt", "eu-central-1"), ("Cape Town", "af-south-1"), ("US East", "us-east-1"),
           ("US West", "us-west-2"), ("São Paulo", "sa-east-1"))


def region_ms(host):
    ips = _ipv4(host)
    if not ips:
        return -1
    got = []
    for i in range(5):
        t = time.monotonic()
        try:
            with socket.create_connection((ips[0], 443), timeout=1.5):
                got.append((time.monotonic() - t) * 1000)
        except OSError:
            if not got and i == 1:
                return -1
    got.sort()
    return got[len(got) // 2] if got else -1


def measure_regions(show, stop):
    """show(rows) with rows = [[name, ms]], ms -1 = no answer, -2 = not measured yet."""
    ms = [-2.0] * len(REGIONS)
    names = [r[0] for r in REGIONS]
    lock = threading.Lock()
    show([list(x) for x in zip(names, ms)])
    nxt = iter(range(len(REGIONS)))

    def worker():
        while not stop():
            with lock:
                i = next(nxt, None)
            if i is None:
                return
            v = region_ms("dynamodb.%s.amazonaws.com" % REGIONS[i][1])
            with lock:
                ms[i] = v
                show([list(x) for x in zip(names, ms)])
    ts = [threading.Thread(target=worker, daemon=True) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()


# ---------- UDP ping (STUN): what game matches use ----------
STUN_SERVERS = (("stun.l.google.com", 19302), ("stun1.l.google.com", 3478), ("global.stun.twilio.com", 3478),
                ("stun.cloudflare.com", 3478))


def stun_question(seq):
    return struct.pack(">HHI", 1, 0, 0x2112A442) + os.urandom(10) + struct.pack(">H", seq & 0xFFFF)


def stun_seq(reply):
    return (reply[18] << 8) | reply[19] if len(reply) >= 20 else -1


def find_server(stop=lambda: False):
    for host, port in STUN_SERVERS:
        if stop():
            return None
        ips = _ipv4(host)
        if not ips:
            continue
        ep = (ips[0], port)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.7)
                s.connect(ep)
                for n in range(3):
                    try:
                        s.send(stun_question(n))
                        if len(s.recv(512)) >= 20:
                            return ep
                    except OSError:
                        pass
        except OSError:
            pass
    return None


def median(v):
    a = sorted(x for x in v if x >= 0)
    return a[len(a) // 2] if a else -1


def jitter(v):
    a = [x for x in v if x >= 0]
    return sum(abs(a[i] - a[i - 1]) for i in range(1, len(a))) / (len(a) - 1) if len(a) >= 2 else 0


def loss(v):
    return 100.0 * sum(1 for x in v if x < 0) / len(v) if v else 0


def is_spike(ms, usual):
    """A spike is a reply far slower than usual, so a steady 150 ms is not a row of spikes."""
    return ms > usual + 40 and ms > usual * 1.5


class LivePing:
    """One small UDP question twice a second, for as long as it is on; keeps the last minute."""
    KEEP, EVERY = 120, 0.5

    def __init__(self, changed):
        self.changed = changed
        self.stop_flag = False
        self.last = []
        self.total = self.lost = self.spikes = 0
        self.sum = 0.0
        self.no_server = False
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True, name="liveping").start()

    def stop(self):
        self.stop_flag = True

    @property
    def average(self):
        return self.sum / (self.total - self.lost) if self.total - self.lost > 0 else -1

    @property
    def loss(self):
        return 100.0 * self.lost / self.total if self.total else 0

    def snapshot(self):
        with self.lock:
            v = list(self.last)
        return {"v": [round(x, 1) for x in v], "avg": round(self.average, 1), "loss": round(self.loss, 1),
                "spikes": self.spikes, "usual": median(v), "noserver": self.no_server}

    def _add(self, ms):
        with self.lock:
            self.total += 1
            if ms < 0:
                self.lost += 1
            else:
                if len(self.last) >= 5 and is_spike(ms, median(self.last)):
                    self.spikes += 1
                self.sum += ms
            self.last.append(ms)
            del self.last[:-self.KEEP]
        if not self.stop_flag:
            self.changed(self)

    def _run(self):
        while not self.stop_flag:
            server = find_server(lambda: self.stop_flag)
            self.no_server = server is None
            if server is None:
                if not self.stop_flag:
                    self.changed(self)
                for _ in range(20):
                    if self.stop_flag:
                        return
                    time.sleep(0.1)
                continue
            try:
                self._session(server)
            except OSError:
                pass

    def _session(self, server):
        """Ends after 5 losses in a row: the network may have changed, so a fresh server is needed."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(server)
            seq = bad = 0
            while not self.stop_flag and bad < 5:
                t = time.monotonic()
                ms = -1
                seq = (seq + 1) & 0xFFFF
                try:
                    s.send(stun_question(seq))
                    while ms < 0 and time.monotonic() - t < 1:
                        s.settimeout(max(0.005, 1 - (time.monotonic() - t)))
                        try:
                            if stun_seq(s.recv(512)) == seq:
                                ms = (time.monotonic() - t) * 1000
                        except socket.timeout:
                            break
                except OSError:
                    time.sleep(0.2)
                bad = bad + 1 if ms < 0 else 0
                if self.stop_flag:
                    return
                self._add(ms)
                left = self.EVERY - (time.monotonic() - t)
                if left > 0:
                    time.sleep(left)


# ---------- network test: ping, jitter, loss, speed, ping when busy ----------
SPEED_HOST = "speed.cloudflare.com"


class NetTest:
    MAX_BYTES = 60 * 1000 * 1000         # the most one direction of a full test may use
    SECONDS, STREAMS, PROBES = 6, 4, 40

    def __init__(self, show, log):
        self.show, self.log = show, log    # show(dict) for the page
        self.stop = False
        self.idle = None
        self.udp = True
        self.loaded = self.down = self.up = -1
        self.phase = ""
        self.verdict = ""
        self.level = 0
        self.full = False

    def cancel(self):
        self.stop = True

    def push(self):
        v = list(self.idle) if self.idle is not None else []
        anyok = any(x >= 0 for x in v)
        self.show({"phase": self.phase, "full": self.full, "udp": self.udp, "bars": [round(x, 1) for x in v],
                   "ping": round(median(v), 1) if anyok else -1, "jitter": round(jitter(v), 1) if anyok else -1,
                   "loss": round(loss(v), 1) if v else -1, "down": round(self.down, 1), "up": round(self.up, 1),
                   "loaded": round(self.loaded, 1), "level": self.level, "verdict": self.verdict})

    def run(self, with_speed):
        self.full = with_speed
        try:
            self.phase = "ping"
            self.push()
            server = find_server(lambda: self.stop)
            self.udp = server is not None
            self.idle = []
            if self.udp:
                self._ping(server, self.idle, lambda: len(self.idle) >= self.PROBES, True)
            else:
                self._tcp_ping(self.idle)
            if self.stop:
                return
            if with_speed and any(x >= 0 for x in self.idle):
                self.phase = "down"
                self.push()
                busy, done = [], [False]
                p = None
                if self.udp:
                    p = threading.Thread(target=self._ping, args=(server, busy, lambda: done[0], False), daemon=True)
                    p.start()
                self.down = self._transfer(False)
                done[0] = True
                if p:
                    p.join(3)
                if self.down > 0 and len(busy) >= 10:
                    self.loaded = median(busy)
                if self.stop:
                    return
                self.phase = "up"
                self.push()
                self.up = self._transfer(True)
                if self.stop:
                    return
            self._judge()
            self.phase = "done"
            self.push()
            v = self.idle
            msg = "%s (ping %s ms, jitter %s, loss %s%%" % (self.verdict, round(median(v)), round(jitter(v)),
                                                            round(loss(v)))
            if self.down >= 0:
                msg += ", down %.1f / up %.1f Mbps" % (self.down, self.up)
            if self.loaded >= 0:
                msg += ", ping while downloading %d ms" % round(self.loaded)
            self.log("Network test: " + msg + ")")
        except Exception as e:      # never leave the page spinning
            self.phase, self.level, self.verdict = "done", 2, "Test failed: %s" % e
            self.push()

    def _judge(self):
        v = self.idle
        if not v or not any(x >= 0 for x in v):
            self.level, self.verdict = 2, "No connection. Check your Wi-Fi or cable."
        elif not self.udp:
            self.level, self.verdict = 2, "This network blocks UDP. Logins can work, but most online matches will not."
        elif loss(v) >= 3:
            self.level, self.verdict = 2, ("Packets are getting lost. Expect rubber-banding and disconnects. "
                                           "Move closer to the router or use a cable.")
        elif jitter(v) > 20:
            self.level, self.verdict = 1, "Your ping is jumping around. Expect lag spikes."
        elif median(v) > 120:
            self.level, self.verdict = 1, "Stable, but the ping is high for fast games."
        elif self.loaded >= 0 and self.loaded - median(v) > 60:
            self.level, self.verdict = 1, ("Good for games, but ping rises while something downloads. "
                                           "Pause downloads when you play.")
        elif 0 <= self.down < 3:
            self.level, self.verdict = 1, "Good for matches, but downloads and streaming will be slow."
        else:
            self.level, self.verdict = 0, "Good for online games."

    def _ping(self, server, to, finished, live):
        """One question every 100 ms; replies are matched by number, so a late one is not mistaken for the next."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(server)
            s.setblocking(False)
            sent, got = {}, {}
            start = time.monotonic()
            seq, nxt, end = 0, 0.0, -1.0
            import select
            while not self.stop:
                now = (time.monotonic() - start) * 1000
                if end < 0 and now >= nxt:
                    sent[seq] = now
                    try:
                        s.send(stun_question(seq))
                    except OSError:
                        pass
                    seq += 1
                    nxt = now + 100
                    # anything older than a second counts as lost
                    to[:] = [got[i] if i in got else -1 for i in range(seq) if i in got or now - sent[i] > 1000]
                    if live:
                        self.push()
                    if finished():
                        end = now
                if end >= 0 and now - end > 1000:
                    break
                r, _, _ = select.select([s], [], [], 0.005)
                if not r:
                    continue
                try:
                    data = s.recv(512)
                except OSError:
                    continue
                at = (time.monotonic() - start) * 1000
                i = stun_seq(data)
                if i in sent and i not in got and at - sent[i] <= 1000:
                    got[i] = at - sent[i]
            to[:] = [got.get(i, -1) for i in range(seq)]

    def _tcp_ping(self, to):
        """UDP is blocked: time plain connections instead."""
        ips = _ipv4("www.google.com")
        if not ips:
            return
        for _ in range(15):
            if self.stop:
                return
            t = time.monotonic()
            try:
                with socket.create_connection((ips[0], 443), timeout=1.5):
                    to.append((time.monotonic() - t) * 1000)
            except OSError:
                to.append(-1)
            self.push()
            time.sleep(0.1)

    def _transfer(self, upload):
        """Several connections at once for a few seconds; the first second (ramp-up) is not counted."""
        total = [0]
        lock = threading.Lock()
        over = [False]
        size = 10 * 1000 * 1000          # the server refuses more in one go
        ctx = ssl.create_default_context()

        def stream(i):
            buf = random.Random(i).randbytes(32768) if upload else None
            fails = 0
            while not over[0] and not self.stop and fails < 3:
                try:
                    c = http.client.HTTPSConnection(SPEED_HOST, timeout=8, context=ctx)
                    if upload:
                        c.putrequest("POST", "/__up")
                        c.putheader("Content-Type", "application/octet-stream")
                        c.putheader("Content-Length", str(size))
                        c.putheader("User-Agent", "Mozilla/5.0")
                        c.endheaders()
                        left = size
                        while left > 0 and not over[0] and not self.stop:
                            n = min(len(buf), left)
                            c.send(buf[:n])
                            left -= n
                            with lock:
                                total[0] += n
                    else:
                        c.request("GET", "/__down?bytes=%d" % size, headers={"User-Agent": "Mozilla/5.0"})
                        r = c.getresponse()
                        if r.status != 200:
                            fails += 1
                            time.sleep(0.3)
                            continue
                        while not over[0] and not self.stop:
                            chunk = r.read(32768)
                            if not chunk:
                                break
                            with lock:
                                total[0] += len(chunk)
                    c.close()
                except (OSError, http.client.HTTPException):
                    fails += 1
        ts = [threading.Thread(target=stream, args=(i,), daemon=True) for i in range(self.STREAMS)]
        for t in ts:
            t.start()
        for _ in range(80):
            if self.stop or total[0] or not any(t.is_alive() for t in ts):
                break
            time.sleep(0.1)
        start = time.monotonic()
        at1, t1, mbps = -1, 0.0, -1.0
        while (not self.stop and time.monotonic() - start < self.SECONDS + 1 and total[0] < self.MAX_BYTES
               and any(t.is_alive() for t in ts)):
            time.sleep(0.2)
            now = time.monotonic() - start
            s = total[0]
            if at1 < 0:
                if now >= 1:
                    at1, t1 = s, now
                elif s > 0:
                    mbps = s * 8 / 1e6 / now
            elif now - t1 >= 0.4:
                mbps = (s - at1) * 8 / 1e6 / (now - t1)
            if upload:
                self.up = mbps
            else:
                self.down = mbps
            self.push()
        over[0] = True
        return -1 if total[0] == 0 else mbps
