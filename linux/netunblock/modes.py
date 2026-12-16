"""The five bypass modes, translated from the upstream GoodbyeDPI arguments to nfqws, and the nftables
rules that hand each new connection's first packets to nfqws.

Upstream (src/NetUnblock.cs) -> GoodbyeDPI 0.2.3rc3 meaning (src/goodbyedpi.c) -> nfqws here:

  Mode 1 Fragment   "-5 -e1 --native-frag --reverse-frag"
                    decoy request with auto TTL; HTTP split at 2, TLS split at 1, pieces sent in reverse
                    -> fake,multidisorder  split 1 (tls) / 2 (http)  autottl -4:3-10 (GoodbyeDPI's 1-4-10)
  Mode 2 SNI split  "-9 --frag-by-sni"
                    decoys with wrong seq + wrong checksum; TLS split right before the server name; -q (block QUIC)
                    -> fake,multidisorder  split host (tls) / 2 (http)  fooling badseq,badsum  + drop UDP 443
  Mode 3 Fake       "-9 --fake-gen=5 --fake-from-hex=160301"
                    as Mode 4, with 6 nameless decoys: bytes 16 03 01 and 5 random blobs (new each start)
                    -> as Mode 4 with those 6 decoys
  Mode 4 Basic      "-9"
                    decoys with wrong seq + wrong checksum; split at 2, reversed; block QUIC
                    -> fake,multidisorder  split 2  fooling badseq,badsum  + drop UDP 443
  Mode 5 Fixed TTL  "-5 --set-ttl N -e1 --native-frag --reverse-frag"  (N = measured filter distance, 4..12)
                    -> as Mode 1 with --dpi-desync-ttl=N

Decoy contents are GoodbyeDPI's own (see GDPI_FAKE_*): a TLS hello and an HTTP request naming www.w3.org.
nfqws's default decoy names a random site instead, and a filter that judges the connection by the decoy
blocks it whenever that random name is an unknown site; never leave the decoys to nfqws's defaults.

Upstream adds " --max-payload 0 -w" and patches the engine to handle TLS/HTTP on every TCP port; here the
nftables rule queues the first packets of every outgoing TCP connection and nfqws recognizes TLS and HTTP
itself, whatever the port.
"""

import random

# GoodbyeDPI 0.2.3rc3 src/fakepackets.c (Apache-2.0): the decoys the original's engine sends.
GDPI_FAKE_HTTP = b'GET / HTTP/1.1\r\nHost: www.w3.org\r\nUser-Agent: curl/7.65.3\r\nAccept: */*\r\nAccept-Encoding: deflate, gzip, br\r\n\r\n'
GDPI_FAKE_TLS = bytes.fromhex(
    "1603010200010001fc03039a8fa76a5d57f36219be468245e2595cb44831121514792caacdeadaf0e1fdbb20f4832a94"
    "f1483b9db674ba3c8163bc18cc1445576c80f925cf9c866050312ee90022130113031302c02bc02fcca9cca8c02cc030"
    "c00ac009c013c01400330039002f0035010001910000000f000d00000a7777772e77332e6f726700170000ff01000100"
    "000a000e000c001d00170018001901000101000b00020100002300000010000e000c02683208687474702f312e310005"
    "000501000000000033006b0069001d0020b0e4da34b4298dd35c70d3bee8a72a6be411198b189d839a497c837fa9038c"
    "3c00170041044c04a4714c497555d1181e2262195300de742fb3de1354e6780794550eb26cb003ee79a9961e0e981778"
    "24440c8880068bd480bf677c376a5b464ca7986fb922002b0009080304030303020301000d0018001604030503060308"
    "040805080604010501060102030201002d00020101001c00024001001500960000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000000000000000000000000000000000000000000000"
)  # 517-byte TLS ClientHello for www.w3.org

QNUM = 200
DESYNC_MARK = 0x40000000   # nfqws marks the packets it makes; they must not be queued again
PROBE_MARK = 0x20000000    # the filter-distance probe's own packets: never desynced
DEFAULT_MODE = 5
DEFAULT_HOPS = 4
MIN_HOPS, MAX_HOPS = 4, 12
TABLE = "netunblock"

NAMES = {
    1: "Mode 1 · Fragment",
    2: "Mode 2 · SNI split",
    3: "Mode 3 · Fake packets",
    4: "Mode 4 · Basic",
    5: "Mode 5 · Fixed TTL",
}

# upstream's private ranges (plus CGNAT, used by Tailscale and carriers), left alone in both directions
PRIVATE4 = ["0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
            "224.0.0.0/4"]
PRIVATE6 = ["::1/128", "2001::/32", "fc00::/7", "fe80::/10", "ff00::/8"]


def valid_mode(mode) -> bool:
    return isinstance(mode, int) and not isinstance(mode, bool) and mode in NAMES


def clamp_hops(hops) -> int:
    try:
        n = int(hops)
    except (TypeError, ValueError):
        return DEFAULT_HOPS
    return max(MIN_HOPS, min(MAX_HOPS, n))


def blocks_quic(mode: int) -> bool:
    """GoodbyeDPI -9 includes -q: drop QUIC so browsers fall back to TCP, where the tricks work."""
    return mode in (2, 3, 4)


def gdpi_random_fakes(rng=None) -> list:
    """GoodbyeDPI --fake-from-hex=160301 --fake-gen=5: 16 03 01, then 5 blobs of 8..207 bytes (rand % 0xFF)."""
    rng = rng or random.SystemRandom()
    out = [b"\x16\x03\x01"]
    for _ in range(5):
        out.append(bytes(rng.randrange(0xFF) for _ in range(8 + rng.randrange(200))))
    return out


def _fakes(opt: str, items) -> list:
    return ["--%s=0x%s" % (opt, b.hex()) for b in items]


def nfqws_args(mode: int, hops: int = DEFAULT_HOPS, rng=None) -> list:
    if not valid_mode(mode):
        raise ValueError("unknown mode %r" % (mode,))
    common = ["--qnum=%d" % QNUM, "--dpi-desync-fwmark=0x%08x" % DESYNC_MARK]
    if mode == 3:
        fakes = gdpi_random_fakes(rng)
        tls_fake = _fakes("dpi-desync-fake-tls", fakes)
        http_fake = _fakes("dpi-desync-fake-http", fakes)
    else:
        tls_fake = _fakes("dpi-desync-fake-tls", [GDPI_FAKE_TLS])
        http_fake = _fakes("dpi-desync-fake-http", [GDPI_FAKE_HTTP])
    tls_fake.append("--dpi-desync-fake-tls-mod=none")
    http_fake.append("--dpi-desync-fake-tls-mod=none")   # the HTTP profile's unused TLS decoy: no random name
    if mode in (1, 5):
        # Mode 1: GoodbyeDPI --auto-ttl 1-4-10 (min 3 hops) ~ decoy TTL = server hops - 4, at most 10; exact
        # from 8 hops on, within 1 below. When no guess is possible GoodbyeDPI sends no decoy; nfqws would
        # send it at the normal TTL (reaching the server), so fall back to TTL 1 (dies at our own router).
        ttl = (["--dpi-desync-autottl=-4:3-10", "--dpi-desync-ttl=1"] if mode == 1
               else ["--dpi-desync-ttl=%d" % clamp_hops(hops)])
        tls = ["--dpi-desync=fake,multidisorder", "--dpi-desync-split-pos=1"] + ttl
        http = ["--dpi-desync=fake,multidisorder", "--dpi-desync-split-pos=2"] + ttl
    else:
        fool = ["--dpi-desync-fooling=badseq,badsum"]
        tls_pos = "host" if mode == 2 else "2"
        tls = ["--dpi-desync=fake,multidisorder", "--dpi-desync-split-pos=" + tls_pos] + fool
        http = ["--dpi-desync=fake,multidisorder", "--dpi-desync-split-pos=2"] + fool
    return common + ["--filter-l7=tls"] + tls + tls_fake + ["--new", "--filter-l7=http"] + http + http_fake


def nft_ruleset(mode: int) -> str:
    """A complete `nft -f` script: (re)creates table inet netunblock for this mode."""
    if not valid_mode(mode):
        raise ValueError("unknown mode %r" % (mode,))
    skip_marks = "0x%08x" % (DESYNC_MARK | PROBE_MARK)
    quic = "        udp dport 443 drop comment \"block QUIC\"\n" if blocks_quic(mode) else ""
    return (
        "table inet %(t)s\n"
        "delete table inet %(t)s\n"
        "table inet %(t)s {\n"
        "    set private4 { type ipv4_addr; flags interval; elements = { %(p4)s } }\n"
        "    set private6 { type ipv6_addr; flags interval; elements = { %(p6)s } }\n"
        "    chain post {\n"
        "        type filter hook postrouting priority mangle; policy accept;\n"
        "        meta mark & %(m)s != 0 return\n"
        "        ip daddr @private4 return\n"
        "        ip6 daddr @private6 return\n"
        "%(quic)s"
        "        meta l4proto tcp ct original packets 1-6 queue num %(q)d bypass\n"
        "    }\n"
        "    chain pre {\n"
        "        type filter hook prerouting priority filter; policy accept;\n"
        "        ip saddr @private4 return\n"
        "        ip6 saddr @private6 return\n"
        "        tcp flags & (syn | ack) == syn | ack ct reply packets 1-3 queue num %(q)d bypass\n"
        "    }\n"
        "}\n"
    ) % {"t": TABLE, "p4": ", ".join(PRIVATE4), "p6": ", ".join(PRIVATE6), "m": skip_marks,
         "quic": quic, "q": QNUM}


def describe(mode: int, hops: int = DEFAULT_HOPS) -> str:
    """One log line, like upstream's 'Started: <args> + all ports'."""
    def short(x):
        name, _, val = x.partition("=0x")
        if not val:
            return x
        b = bytes.fromhex(val)
        what = {GDPI_FAKE_TLS: "w3.org-hello", GDPI_FAKE_HTTP: "w3.org-GET"}.get(b, "%d-bytes" % len(b))
        return "%s=<%s>" % (name, what)
    skip = ("--qnum", "--dpi-desync-fwmark", "--dpi-desync-fake-tls-mod")
    args = [short(x) for x in nfqws_args(mode, hops) if not x.startswith(skip)]
    if mode == 3:   # 6 decoys per profile: one entry each is enough for the log
        args = [x for x in args if not (x.startswith("--dpi-desync-fake-") and not x.endswith("<3-bytes>"))]
        args = [x.replace("<3-bytes>", "<160301 + 5 random>") for x in args]
    a = " ".join(args)
    return "%s (%s%s + all ports)" % (NAMES[mode], a, ", QUIC blocked" if blocks_quic(mode) else "")
