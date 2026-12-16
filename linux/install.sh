#!/usr/bin/env bash
# Installs NetUnblock for Linux into /opt/netunblock and starts its service.
# Run it from the source folder:  sudo ./install.sh
# Running it again updates an existing install (settings are kept).
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run it with sudo: sudo ./install.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/netunblock
USER_NAME="${SUDO_USER:-}"
[ -n "$USER_NAME" ] && [ "$USER_NAME" != root ] || { echo "Run it with sudo from your own account (so it knows who may use NetUnblock)."; exit 1; }

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends nftables python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 \
    gir1.2-webkit2-4.1 gir1.2-notify-0.7 gir1.2-ayatanaappindicator3-0.1 libnfnetlink0 zlib1g >/dev/null
echo "   ok"

echo "== engine"
if [ ! -x "$SRC/engine/out/nfqws" ]; then
    sudo -u "$USER_NAME" "$SRC/engine/build.sh"
fi
"$SRC/engine/out/nfqws" --dry-run --qnum=200 >/dev/null
echo "   ok"

echo "== files -> $DEST"
sudo -u "$USER_NAME" python3 "$SRC/ui/build_ui.py" >/dev/null
systemctl stop netunblock 2>/dev/null || true
rm -rf "$DEST.new"
install -d -m 755 "$DEST.new" "$DEST.new/netunblock" "$DEST.new/bin" "$DEST.new/ui" "$DEST.new/data" "$DEST.new/engine"
install -m 644 "$SRC"/netunblock/*.py "$DEST.new/netunblock/"
install -m 755 "$SRC/bin/netunblock" "$SRC/bin/netunblockd" "$DEST.new/bin/"
install -m 644 "$SRC/ui/index.html" "$DEST.new/ui/"
install -m 644 "$SRC"/data/* "$DEST.new/data/"
install -m 755 "$SRC/engine/out/nfqws" "$DEST.new/engine/"
install -m 644 "$SRC/engine/out/LICENSE-zapret.txt" "$DEST.new/engine/" 2>/dev/null || true
install -m 755 "$SRC/uninstall.sh" "$DEST.new/"
install -m 644 "$SRC/README.md" "$DEST.new/"
install -m 644 "$SRC/../LICENSE" "$DEST.new/LICENSE" 2>/dev/null || true
rm -rf "$DEST" && mv "$DEST.new" "$DEST"
echo "   ok"

echo "== access for $USER_NAME"
install -d -m 755 /etc/netunblock
touch /etc/netunblock/users
uid="$(id -u "$USER_NAME")"
grep -qx "$uid" /etc/netunblock/users || echo "$uid" >> /etc/netunblock/users
chmod 644 /etc/netunblock/users
echo "   ok (uid $uid)"

echo "== desktop entry"
install -m 644 "$DEST/data/io.netunblock.Linux.desktop" /usr/share/applications/
install -d /usr/share/icons/hicolor/256x256/apps
install -m 644 "$DEST/data/netunblock.png" /usr/share/icons/hicolor/256x256/apps/netunblock.png
gtk-update-icon-cache -q /usr/share/icons/hicolor 2>/dev/null || true
ln -sf "$DEST/bin/netunblock" /usr/local/bin/netunblock
echo "   ok"

echo "== service"
install -m 644 "$DEST/data/netunblock.service" /etc/systemd/system/netunblock.service
systemctl daemon-reload
systemctl enable --now netunblock >/dev/null 2>&1
sleep 1
systemctl is-active --quiet netunblock && echo "   ok (netunblock.service running)" || { echo "   the service did not start:"; journalctl -u netunblock -n 20 --no-pager; exit 1; }

echo
echo "Installed. Open NetUnblock from the app grid, or run: netunblock"
echo "If the app is already open, quit it from the tray (Exit) and open it again to load the new version."
