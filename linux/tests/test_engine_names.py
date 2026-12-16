"""No engine names in public text: the README, the unit and desktop files, and anything the app shows
or logs (the license files are the exception)."""
import io
import os
import re
import tokenize

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = re.compile(r"zapret|nfqws|winws|goodbyedpi|windivert", re.I)


@pytest.mark.parametrize("path", ["README.md", "data/netunblock.service", "data/io.netunblock.Linux.desktop"])
def test_public_files_do_not_name_the_engine(path):
    text = open(os.path.join(ROOT, path), encoding="utf-8").read()
    assert not NAMES.findall(text), path


def test_app_messages_do_not_name_the_engine():
    """Every string the app can show or log (docstrings aside); the binary's file name is not shown."""
    found = []
    pkg = os.path.join(ROOT, "netunblock")
    for name in sorted(os.listdir(pkg)):
        if not name.endswith(".py"):
            continue
        src = open(os.path.join(pkg, name), encoding="utf-8").read()
        for t in tokenize.generate_tokens(io.StringIO(src).readline):
            s = t.string
            if t.type != tokenize.STRING or s.lstrip("rbuRBU").startswith(('"""', "'''")) or s == '"nfqws"':
                continue
            if NAMES.search(s):
                found.append("%s:%d %s" % (name, t.start[0], s[:60]))
    assert not found, found


def test_installer_output_does_not_name_the_engine():
    for line in open(os.path.join(ROOT, "install.sh"), encoding="utf-8"):
        if line.strip().startswith("echo"):
            assert not NAMES.search(line), line
