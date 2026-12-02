#!/bin/bash
# Relink the upstream Touch ID module from Apple's matching iPhone 8 build.
set -euo pipefail

work=$1
out=$2
mkdir -p "$work/mnt" "$work/tools" "$(dirname "$out")"
ipsw="$work/iphone8.ipsw"
dmg="$work/087-86580-047.dmg"
url=https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77002/0281BFC6-38ED-485A-A8BE-8871861174B1/iPhone_4.7_P3_16.7.16_20H392_Restore.ipsw
curl --fail --location --retry 4 --output "$ipsw" "$url"
echo "601cb23e740dacf8b61271fe02ffd5b3c146b518abb5a6e6b286e5f0475fe43b  $ipsw" | shasum -a 256 -c -
unzip -q "$ipsw" "${dmg##*/}" -d "$work"
rm "$ipsw"

archive="$work/ipsw.tar.gz"
curl --fail --location --retry 4 --output "$archive" \
  https://github.com/blacktop/ipsw/releases/download/v3.1.758/ipsw_3.1.758_macOS_x86_64.tar.gz
echo "7a799e86e31b7d9ffa0c5479a78f62176e9840ba28ae0e6d9e9cca6f9c78a230  $archive" | shasum -a 256 -c -
tar -xf "$archive" -C "$work/tools"
ipsw_tool=$(find "$work/tools" -type f -name ipsw -print -quit)
test -x "$ipsw_tool"
python3 -m venv "$work/venv"
# Capstone 4, required by DyldExtractor, imports pkg_resources at runtime.
"$work/venv/bin/python" -m pip install 'setuptools==80.9.0' 'DyldExtractor==2.2.2'
export PATH="$(dirname "$ipsw_tool"):$work/venv/bin:$PATH"
export DYLDEX="$work/venv/bin/dyldex"

dev=$(hdiutil attach -readonly -nobrowse -owners off \
  -imagekey diskimage-class=CRawDiskImage -mountpoint "$work/mnt" "$dmg" | awk 'NR==1{print $1}')
test -n "$dev"
trap 'hdiutil detach -quiet "$dev" || true' EXIT
cache="$work/mnt/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
test -s "$cache"
"$DYLDEX" -e libBKDM1.dylib -o "$work/BKDM1-extracted.dylib" "$cache"
python3 tools/bkdm-relink/relink.py "$work/BKDM1-extracted.dylib" "$out" "$cache" "$work/a2s.json"
test "$(lipo -archs "$out")" = arm64
test "$(otool -D "$out" | sed -n '2p')" = /usr/lib/libBKDM1.dylib
python3 tools/bkdm-relink/check.py "$out"
codesign -f -s - "$out"
codesign --verify "$out"
hdiutil detach -quiet "$dev"
trap - EXIT
rm "$dmg"
