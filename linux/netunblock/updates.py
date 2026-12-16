"""Update check for the Linux app: Linux releases are tagged linux-vX.Y.Z in the NetUnblock repo, next to the
Windows ones (vX.Y.Z), so only those tags count.

The tag list is read the way `git ls-remote` reads it: no API key, so no 60-an-hour limit, which a shared
campus or office address can use up.
"""
import re
import urllib.request

from . import UPSTREAM_REPO

TAG_PREFIX = "linux-v"
_TAG = re.compile(r"refs/tags/%s(\d+)\.(\d+)\.(\d+)(?=[\s\x00])" % re.escape(TAG_PREFIX))


def newest(refs: str):
    """The highest linux-vX.Y.Z in a git ref listing, as 'X.Y.Z', or None."""
    found = {tuple(int(x) for x in m.groups()) for m in _TAG.finditer(refs)}
    return ".".join(map(str, max(found))) if found else None


def newer(a: str, b: str) -> bool:
    return tuple(int(x) for x in a.split(".")) > tuple(int(x) for x in b.split("."))


def release_url(version: str) -> str:
    return "https://github.com/%s/releases/tag/%s%s" % (UPSTREAM_REPO, TAG_PREFIX, version)


def latest(timeout: float = 15):
    """The newest Linux release on GitHub, or None if there is none yet."""
    req = urllib.request.Request("https://github.com/%s.git/info/refs?service=git-upload-pack" % UPSTREAM_REPO,
                                 headers={"User-Agent": "NetUnblock-Linux"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return newest(r.read(1 << 20).decode("latin-1"))
