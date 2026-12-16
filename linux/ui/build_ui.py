#!/usr/bin/env python3
"""Builds ui/index.html from the Windows app's prebuilt window page (../src/ui/index.html), and copies the
support dialog's files (../src/donate.txt, ../src/upi_qr.png) into data/.

The page itself is upstream's, unchanged in behaviour; this only
  - adds a tiny bridge so `window.chrome.webview.postMessage` (WebView2) goes to WebKitGTK's message handler,
  - says Ubuntu instead of Windows,
  - hides the Valorant switch (Riot's Vanguard anti-cheat does not run on Linux) and re-centres the
    two remaining lanterns of the Lantern Night layout,
  - hides Z BUILD (there is no build switching on Linux) and UPDATE INFO (notes about the Windows builds).
Usage: ui/build_ui.py [path/to/src/ui/index.html]
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SRC = os.path.join(HERE, "..", "..", "src", "ui", "index.html")
ASSETS = ("donate.txt", "upi_qr.png")

BRIDGE = """<script>/* NetUnblock for Linux: WebKitGTK stands in for WebView2 */
(function(){var h=window.webkit&&window.webkit.messageHandlers&&window.webkit.messageHandlers.nu;
if(h){window.chrome=window.chrome||{};window.chrome.webview={postMessage:function(m){h.postMessage(String(m))}};}})();
</script>"""

CSS = """
  /* NetUnblock for Linux */
  [data-opt=riot]{display:none!important}
  #w4 .hang[data-opt=auto]{left:33%!important}
  #w4 .hang[data-opt=discord]{left:67%!important}
  [data-a=zbuild]{display:none!important}
  [data-a=news]{display:none!important}
"""

REPLACE = [
    ("Start with Windows", "Start with Ubuntu"),
]


def build(src, out, data_dir):
    with open(src, encoding="utf-8") as f:
        html = f.read()
    for a, b in REPLACE:
        if a not in html:
            raise SystemExit("upstream page changed: %r not found" % a)
        html = html.replace(a, b)
    if "<head>" not in html or "</style>" not in html:
        raise SystemExit("upstream page changed: no <head>/<style>")
    html = html.replace("<head>", "<head>" + BRIDGE, 1)
    html = html.replace("</style>", CSS + "</style>", 1)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("%s (%d bytes)" % (out, len(html)))
    src_dir = os.path.dirname(os.path.dirname(os.path.abspath(src)))
    for name in ASSETS:
        shutil.copyfile(os.path.join(src_dir, name), os.path.join(data_dir, name))


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SRC, os.path.join(HERE, "index.html"),
          os.path.join(HERE, "..", "data"))
