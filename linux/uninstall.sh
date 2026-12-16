#!/usr/bin/env bash
# Removes NetUnblock for Linux and undoes everything it changed: packet rules, DNS routing, hosts block,
# service, login entry, files.   sudo /opt/netunblock/uninstall.sh   (or sudo ./uninstall.sh)
set -uo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run it with sudo: sudo $0"; exit 1; }

systemctl disable --now netunblock 2>/dev/null       # ExecStopPost removes the nft table and the DNS drop-in
nft delete table inet netunblock 2>/dev/null
if [ -f /etc/systemd/resolved.conf.d/netunblock.conf ]; then
    rm -f /etc/systemd/resolved.conf.d/netunblock.conf
    systemctl reload-or-restart systemd-resolved 2>/dev/null
fi
# the Discord hosts block
if grep -q '^# NetUnblock-Discord BEGIN' /etc/hosts 2>/dev/null; then
    cp -p /etc/hosts /etc/hosts.netunblock-bak
    sed -i '/^# NetUnblock-Discord BEGIN/,/^# NetUnblock-Discord END/d' /etc/hosts
fi
resolvectl flush-caches 2>/dev/null

rm -f /etc/systemd/system/netunblock.service
systemctl daemon-reload
rm -f /usr/share/applications/io.netunblock.Linux.desktop /usr/share/icons/hicolor/256x256/apps/netunblock.png
rm -f /usr/local/bin/netunblock
gtk-update-icon-cache -q /usr/share/icons/hicolor 2>/dev/null
rm -rf /etc/netunblock /var/lib/netunblock /opt/netunblock
# login entries of every user who turned on "Start with Ubuntu"
for h in /home/*; do rm -f "$h/.config/autostart/netunblock.desktop"; done
echo "NetUnblock removed. If its window is still open, choose Exit in its tray menu."
