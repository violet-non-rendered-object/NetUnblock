import socket
import struct
import threading

import pytest

from netunblock import dnsproxy, hostsfile, modes


# ---------- modes ----------

@pytest.mark.parametrize("mode", [1, 2, 3, 4, 5])
def test_every_mode_has_tls_and_http_profiles(mode):
    a = modes.nfqws_args(mode, 6)
    assert a[0] == "--qnum=200"
    assert "--filter-l7=tls" in a and "--filter-l7=http" in a
    assert a.index("--new") > a.index("--filter-l7=tls")
    assert "--dpi-desync=fake,multidisorder" in a


def test_mode5_uses_measured_distance_clamped():
    assert "--dpi-desync-ttl=7" in modes.nfqws_args(5, 7)
    assert "--dpi-desync-ttl=4" in modes.nfqws_args(5, 1)      # never below 4
    assert "--dpi-desync-ttl=12" in modes.nfqws_args(5, 40)    # never above 12
    assert any(a.startswith("--dpi-desync-autottl=") for a in modes.nfqws_args(1, 7))  # mode 1 measures by itself


def test_split_positions_follow_goodbyedpi():
    assert "--dpi-desync-split-pos=1" in modes.nfqws_args(1)    # -e1
    assert "--dpi-desync-split-pos=host" in modes.nfqws_args(2)  # --frag-by-sni
    assert "--dpi-desync-split-pos=2" in modes.nfqws_args(4)    # -9 default
    tls3 = modes.nfqws_args(3)[:modes.nfqws_args(3).index("--new")]
    assert sum(a.startswith("--dpi-desync-fake-tls=0x") for a in tls3) == 6   # --fake-gen=5 + one from hex


def test_quic_blocked_only_for_minus9_modes():
    assert [m for m in range(1, 6) if modes.blocks_quic(m)] == [2, 3, 4]
    assert "udp dport 443 drop" in modes.nft_ruleset(4)
    assert "udp dport 443 drop" not in modes.nft_ruleset(5)


def test_ruleset_skips_own_packets_and_private_ranges():
    r = modes.nft_ruleset(5)
    assert "meta mark & 0x60000000 != 0 return" in r
    assert "queue num 200 bypass" in r
    assert "192.168.0.0/16" in r and "fe80::/10" in r
    assert r.startswith("table inet netunblock\ndelete table inet netunblock\n")


def test_invalid_modes_rejected():
    for bad in (0, 6, "5", True, None):
        assert not modes.valid_mode(bad)
    with pytest.raises(ValueError):
        modes.nfqws_args(9)


# ---------- hosts file ----------

ORIG = "127.0.0.1 localhost\n127.0.1.1 box\n\n# ipv6\n::1 ip6-localhost\n"


def test_hosts_block_roundtrip_keeps_user_lines():
    on = hostsfile.with_block(ORIG, True)
    assert hostsfile.has_block(on)
    assert "104.16.0.1 gateway.discord.gg" in on
    assert hostsfile.with_block(on, True) == on                 # idempotent
    assert hostsfile.with_block(on, False) == ORIG


def test_hosts_apply_to_file(tmp_path):
    p = tmp_path / "hosts"
    p.write_text(ORIG)
    p.chmod(0o644)
    hostsfile.apply(True, str(p))
    assert hostsfile.has_block(p.read_text())
    assert oct(p.stat().st_mode & 0o777) == "0o644"
    hostsfile.apply(False, str(p))
    assert p.read_text() == ORIG


# ---------- DNS ----------

def query(name, qtype=1, tid=b"\x12\x34"):
    q = tid + b"\x01\x00" + struct.pack(">HHHH", 1, 0, 0, 0)
    for label in name.split("."):
        q += bytes([len(label)]) + label.encode()
    return q + b"\x00" + struct.pack(">HH", qtype, 1)


def response(q, records):
    """records: list of (type, rdata); names compressed to the question."""
    pq = dnsproxy.parse_question(q)
    out = q[:2] + b"\x81\x80" + struct.pack(">HHHH", 1, len(records), 0, 0) + q[12:pq[2]]
    for rtype, rdata in records:
        out += b"\xc0\x0c" + struct.pack(">HHIH", rtype, 1, 300, len(rdata)) + rdata
    return out


def test_parse_question():
    name, qtype, qend = dnsproxy.parse_question(query("Gateway.Discord.GG", 28))
    assert (name, qtype) == ("gateway.discord.gg", 28)
    assert qend == len(query("gateway.discord.gg"))
    assert dnsproxy.parse_question(b"\x00" * 10) is None


def test_suffix_match_is_label_aware():
    s = dnsproxy.DISCORD_SUFFIXES
    assert dnsproxy.matches("discord.com", s)
    assert dnsproxy.matches("c-bom06-1234.discord.media", s)
    assert not dnsproxy.matches("notdiscord.com", s)


def test_build_answer_a_and_aaaa():
    q = query("discord.com", 1)
    pq = dnsproxy.parse_question(q)
    a = dnsproxy.build_answer(q, pq[2], 1, socket.inet_aton("104.16.0.1"))
    assert a[:2] == b"\x12\x34" and a[6:8] == b"\x00\x01"       # one answer
    assert a.endswith(socket.inet_aton("104.16.0.1"))
    q6 = query("discord.com", 28)
    aaaa = dnsproxy.build_answer(q6, dnsproxy.parse_question(q6)[2], 28, b"\0\0\0\0")
    assert aaaa[6:8] == b"\x00\x00"                             # empty: the app falls back to IPv4


def test_replace_blocked_swaps_only_cloudflare_range():
    q = query("x.com")
    r = response(q, [(1, socket.inet_aton("162.159.140.229")), (1, socket.inet_aton("8.8.4.4")),
                     (5, b"\x01a\x00")])
    fixed = dnsproxy.replace_blocked(r, socket.inet_aton("104.16.0.1"))
    assert socket.inet_aton("162.159.140.229") not in fixed
    assert fixed.count(socket.inet_aton("104.16.0.1")) == 1
    assert socket.inet_aton("8.8.4.4") in fixed
    assert len(fixed) == len(r)


def test_replace_blocked_https_ipv4hint():
    q = query("medium.com", 65)
    hint = socket.inet_aton("162.159.153.4") + socket.inet_aton("1.2.3.4")
    rdata = struct.pack(">H", 1) + b"\x00" + struct.pack(">HH", 1, 3) + b"\x02h2" + struct.pack(">HH", 4, len(hint)) + hint
    r = response(q, [(65, rdata)])
    fixed = dnsproxy.replace_blocked(r, socket.inet_aton("104.16.0.1"))
    assert socket.inet_aton("104.16.0.1") + socket.inet_aton("1.2.3.4") in fixed


class FakeUpstream:
    """UDP DNS server on 127.0.0.1 answering every A query with 162.159.1.2."""
    def __init__(self):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        self.seen = []
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                q, c = self.s.recvfrom(4096)
            except OSError:
                return
            pq = dnsproxy.parse_question(q)
            assert pq, "upstream got a non-DNS packet: %r" % q
            self.seen.append(pq[0])
            self.s.sendto(response(q, [(1, socket.inet_aton("162.159.1.2"))]), c)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ask_udp(port, q):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.sendto(q, ("127.0.0.1", port))
        return s.recv(4096)


def ask_tcp(port, q):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(struct.pack(">H", len(q)) + q)
        n = struct.unpack(">H", s.recv(2))[0]
        data = b""
        while len(data) < n:
            data += s.recv(n - len(data))
        return data


def test_server_redirects_discord_and_forwards_the_rest():
    up = FakeUpstream()
    port = free_port()
    logs = []
    d = dnsproxy.RedirectDns(port, ["127.0.0.1"], logs.append, upstream_port=up.port, reject_loopback=False)
    assert d.start()
    try:
        r = ask_udp(port, query("cdn.discordapp.com"))
        assert r.endswith(socket.inet_aton("104.16.0.1"))
        assert up.seen == []                                     # answered locally
        r = ask_udp(port, query("example.org"))
        assert r.endswith(socket.inet_aton("162.159.1.2"))       # forwarded untouched
        d.range_blocked = True
        r = ask_udp(port, query("example.org"))
        assert r.endswith(socket.inet_aton("104.16.0.1"))        # swapped when the range is blocked
        assert ask_tcp(port, query("discord.gg")).endswith(socket.inet_aton("104.16.0.1"))
    finally:
        d.stop()


def test_loopback_upstreams_are_refused_by_default():
    d = dnsproxy.RedirectDns(free_port(), ["127.0.0.53", "10.0.0.1", "bogus", "10.0.0.1"], print)
    assert d.upstreams == ["10.0.0.1"]
