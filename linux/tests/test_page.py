"""The window page built for Linux: no build switching (Z BUILD) and no notes about the Windows builds."""
import importlib.util
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_page_hides_build_switch_and_windows_update_notes(tmp_path):
    spec = importlib.util.spec_from_file_location("build_ui", os.path.join(ROOT, "ui", "build_ui.py"))
    build_ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_ui)
    src = os.path.join(ROOT, "..", "src", "ui", "index.html")
    if not os.path.exists(src):
        pytest.skip("not inside the NetUnblock repo")
    out = tmp_path / "index.html"
    build_ui.build(src, str(out), str(tmp_path))
    html = out.read_text(encoding="utf-8")
    assert "Start with Ubuntu" in html and "Start with Windows" not in html
    assert "[data-a=zbuild]{display:none!important}" in html
    assert "[data-a=news]{display:none!important}" in html
    assert (tmp_path / "donate.txt").exists() and (tmp_path / "upi_qr.png").exists()
