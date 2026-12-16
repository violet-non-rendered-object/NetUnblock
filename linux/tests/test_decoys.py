"""The engine's decoy packets must carry the same contents as GoodbyeDPI's (the original's engine).

Found on a real filter: nfqws by default writes a *random* server name into its decoy TLS hello, once per
engine start. A filter that judges a connection by the first hello it sees then blocks the whole connection
whenever the random name is an unknown site, so each start of the bypass was a dice roll (mostly lost).
GoodbyeDPI's decoys name a fixed, well-known site (www.w3.org) or, in Mode 3, no site at all.
"""
import os
import random
import struct
import subprocess

import pytest

from netunblock import modes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NFQWS = os.path.join(ROOT, "engine", "out", "nfqws")


def profiles(args):
    """nfqws args -> [tls profile, http profile] (each a list of options; --new separates them)."""
    out, cur = [], []
    for a in args:
        if a == "--new":
            out.append(cur)
            cur = []
        else:
            cur.append(a)
    out.append(cur)
    return out


def blobs(profile, opt):
    p = "--%s=0x" % opt
    return [bytes.fromhex(a[len(p):]) for a in profile if a.startswith(p)]


def sni_of(rec: bytes) -> str:
    """Server name from a TLS ClientHello record."""
    assert rec[0] == 0x16 and rec[5] == 0x01, "not a TLS ClientHello record"
    i = 5 + 4 + 2 + 32                      # record hdr, handshake hdr, version, random
    i += 1 + rec[i]                         # session id
    i += 2 + struct.unpack_from("!H", rec, i)[0]   # cipher suites
    i += 1 + rec[i]                         # compression methods
    end = i + 2 + struct.unpack_from("!H", rec, i)[0]
    i += 2
    while i < end:
        etype, elen = struct.unpack_from("!HH", rec, i)
        if etype == 0:                      # server_name: list len, name type, name len, name
            nlen = struct.unpack_from("!H", rec, i + 7)[0]
            return rec[i + 9:i + 9 + nlen].decode()
        i += 4 + elen
    raise AssertionError("no server_name extension")


@pytest.mark.parametrize("mode", [1, 2, 3, 4, 5])
def test_engine_never_invents_decoy_names(mode):
    if not os.path.exists(NFQWS):
        pytest.skip("engine not built (engine/build.sh)")
    r = subprocess.run([NFQWS, "--dry-run", "--debug=1"] + modes.nfqws_args(mode, 4),
                       capture_output=True, text=True, timeout=30)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "generated random SNI" not in out


@pytest.mark.parametrize("mode", [1, 2, 4, 5])
def test_decoys_are_goodbyedpis_w3_org_hello_and_get(mode):
    tls, http = profiles(modes.nfqws_args(mode, 4))
    [hello] = blobs(tls, "dpi-desync-fake-tls")
    assert len(hello) == 517                # GoodbyeDPI fakepackets.c fake_https_request
    assert sni_of(hello) == "www.w3.org"
    assert "--dpi-desync-fake-tls-mod=none" in tls
    [get] = blobs(http, "dpi-desync-fake-http")
    assert get.startswith(b"GET / HTTP/1.1\r\nHost: www.w3.org\r\n") and get.endswith(b"\r\n\r\n")


def test_mode3_decoys_are_goodbyedpis_six_nameless_fakes():
    # GoodbyeDPI -9 --fake-gen=5 --fake-from-hex=160301: one shared list of 6 fakes for HTTP and HTTPS:
    # bytes 16 03 01, then 5 random blobs of 8..207 bytes, each byte rand % 0xFF
    tls, http = profiles(modes.nfqws_args(3, 4, rng=random.Random(7)))
    t, h = blobs(tls, "dpi-desync-fake-tls"), blobs(http, "dpi-desync-fake-http")
    assert t == h and len(t) == 6
    assert t[0] == b"\x16\x03\x01"
    assert all(8 <= len(b) <= 207 and max(b) < 0xFF for b in t[1:])
    assert "--dpi-desync-fake-tls-mod=none" in tls
    assert not any(a.startswith("--dpi-desync-repeats") for a in tls + http)


def test_mode3_random_fakes_differ_per_start():
    a = profiles(modes.nfqws_args(3, 4))[0]
    b = profiles(modes.nfqws_args(3, 4))[0]
    assert blobs(a, "dpi-desync-fake-tls")[1:] != blobs(b, "dpi-desync-fake-tls")[1:]


@pytest.mark.parametrize("mode", [1, 2, 3, 4, 5])
def test_log_line_names_decoys_instead_of_dumping_hex(mode):
    line = modes.describe(mode, 4)
    assert "=0x" not in line and len(line) < 420, line


# ---- Mode 1 decoy TTL: GoodbyeDPI -5 = --auto-ttl with defaults 1-4-10, min hops 3 (goodbyedpi.c) ----

def gdpi_auto_ttl(nhops, a1=1, a2=4, minhops=3, maxttl=10):
    """GoodbyeDPI ttltrack.c tcp_get_auto_ttl; 0 = no decoy is sent."""
    if nhops <= a1 or nhops < minhops:
        return 0
    fake = (nhops - a2) & 0xFF                    # uint8_t arithmetic, as in C
    if fake < a2 and nhops <= 9:
        fake = nhops - a1 - int((a2 - a1) * (nhops / 10))
    return min(fake, maxttl) if maxttl else fake


def nfqws_decoy_ttl(nhops, profile):
    """zapret darkmagic.c autottl_eval + desync.c fallback to --dpi-desync-ttl, else the normal TTL (64)."""
    [spec] = [a.split("=", 1)[1] for a in profile if a.startswith("--dpi-desync-autottl=")]
    delta, rng_ = spec.split(":")
    delta, (lo, hi) = int(delta), map(int, rng_.split("-"))
    fake = min(max(nhops + delta, lo), hi)
    if delta < 0 and fake >= nhops:
        fake = 0
    fixed = [int(a.split("=")[1]) for a in profile if a.startswith("--dpi-desync-ttl=")]
    return fake or (fixed[0] if fixed else 64)


def test_mode1_decoy_ttl_follows_goodbyedpi_auto_ttl():
    for profile in profiles(modes.nfqws_args(1, 4)):
        for nhops in range(8, 40):                # normal internet distances: identical
            assert nfqws_decoy_ttl(nhops, profile) == gdpi_auto_ttl(nhops), nhops
        for nhops in range(4, 8):                 # short paths: within 1, never reaching the server
            ours = nfqws_decoy_ttl(nhops, profile)
            assert abs(ours - gdpi_auto_ttl(nhops)) <= 1 and ours < nhops, nhops
        for nhops in range(1, 4):                 # too close to guess: the decoy must die at our own router
            assert nfqws_decoy_ttl(nhops, profile) == 1, nhops
