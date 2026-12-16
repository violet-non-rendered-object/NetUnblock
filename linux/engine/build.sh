#!/usr/bin/env bash
# Builds engine/out/nfqws (zapret's packet desync engine, the Linux sibling of GoodbyeDPI/winws)
# from pinned, hash-verified source. Needs gcc, make, curl, apt (for `apt download`), no root:
# the netfilter dev libraries are downloaded as .debs and unpacked into a temp dir, and
# libnetfilter_queue + libmnl are linked statically, so the binary needs no extra runtime package.
# Usage: engine/build.sh
set -euo pipefail
ZVER=72.13
ZSHA=04696a1b6fe766e35cd6426555520c79d5052a759cdf4d7724a1f46eba4670f6
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/out"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT"

curl -fsSL --retry 3 -o "$WORK/zapret.tar.gz" "https://github.com/bol-van/zapret/archive/refs/tags/v$ZVER.tar.gz"
echo "$ZSHA  $WORK/zapret.tar.gz" | sha256sum -c -
tar -xzf "$WORK/zapret.tar.gz" -C "$WORK"

# headers + static libs, without installing anything system-wide
(cd "$WORK" && apt-get download libnetfilter-queue-dev libnfnetlink-dev libmnl-dev libcap-dev >/dev/null)
for f in "$WORK"/*.deb; do dpkg-deb -x "$f" "$WORK/sys"; done
INC="$WORK/sys/usr/include"
LIB="$WORK/sys/usr/lib/x86_64-linux-gnu"
[ -f "$LIB/libnetfilter_queue.a" ] && [ -f "$LIB/libmnl.a" ]

cd "$WORK/zapret-$ZVER/nfq"
gcc -s -std=gnu99 -O2 -flto=auto -ffunction-sections -fdata-sections -I"$INC" \
    -o "$OUT/nfqws" *.c crypto/*.c \
    "$LIB/libnetfilter_queue.a" "$LIB/libmnl.a" -l:libnfnetlink.so.0 -lz \
    -flto=auto -Wl,--gc-sections
cp "$WORK/zapret-$ZVER/docs/LICENSE.txt" "$OUT/LICENSE-zapret.txt" 2>/dev/null || \
    find "$WORK/zapret-$ZVER" -maxdepth 2 -iname 'license*' -exec cp {} "$OUT/LICENSE-zapret.txt" \; -quit
echo "built $OUT/nfqws (zapret v$ZVER)"
