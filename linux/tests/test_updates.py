"""The Linux app looks only at linux-vX.Y.Z tags; Windows releases (vX.Y.Z) never show as updates."""
import re

from netunblock import VERSION, updates

REFS = (
    "001e# service=git-upload-pack\n0000"
    "0155aaaa HEAD\x00multi_ack thin-pack side-band\n"
    "003fbbbb refs/heads/main\n"
    "003fcccc refs/tags/v2.0.0\n"
    "0040dddd refs/tags/linux-v1.2.0\n"
    "0043eeee refs/tags/linux-v1.2.0^{}\n"
    "0041ffff refs/tags/linux-v1.10.0\n"
    "0046abcd refs/tags/linux-v1.11.0-beta\n"
    "0040bcde refs/tags/linux-v1.9.3\n"
    "0000"
)


def test_newest_linux_tag_wins_and_windows_tags_are_ignored():
    assert updates.newest(REFS) == "1.10.0"          # numeric order; v2.0.0 and -beta ignored


def test_no_linux_release_yet():
    assert updates.newest("003fcccc refs/tags/v2.0.0\n003fcccc refs/tags/v1.6.0\n0000") is None


def test_version_compare():
    assert updates.newer("1.10.0", "1.9.9") and not updates.newer("1.0.0", "1.0.0")


def test_own_version_matches_the_tag_scheme():
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)
    assert updates.TAG_PREFIX == "linux-v"
    assert updates.release_url("1.2.3").endswith("/releases/tag/linux-v1.2.3")
