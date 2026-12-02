#!/bin/bash
# hexagon-put.sh [SRC] - install fastrpcd's served tree on the running phone over bluesh (no boot needed):
#   /private/var/local/hexagon/vendor/etc/sensors/{sns_reg_config,hals.conf,sensor_def_qcomdev.conf}
#   .../vendor/etc/sensors/registry/*.json (and the same under config/: the SLPI's registry reads one of them)
#   .../persist/sensors/registry/      (empty, writable: the SLPI writes its parsed registry here, never flash)
#   .../sys/devices/soc0/{soc_id,revision,hw_platform,platform_version,platform_subtype,platform_subtype_id}
#      from kern.blue_socinfo (SMEM item 137, xnu 0294), as Android's socinfo sysfs prints them.
# SRC: the vendor image's /etc/sensors (default work/fw/sensors/sensors: tools/sensors/README.md). Needs bluemkdir.
# HEXAGON_ROOT=DIR: another tree (fastrpcd -r DIR); HEXAGON_SKIP=REGEX: leave out matching registry JSONs (a
# diagnostic, e.g. "sx932x": the SAR).
set -euo pipefail
cd "$(dirname "$0")/../.."
SRC=${1:-work/fw/sensors/sensors}
R=${HEXAGON_ROOT:-/private/var/local/hexagon}
SKIP=${HEXAGON_SKIP:-}
B="python3 tools/bluesh.py"
$B put tools/bluerun/out/bluemkdir /usr/local/bin/bluemkdir 755 > /dev/null
for d in vendor/etc/sensors/registry vendor/etc/sensors/config persist/sensors/registry sys/devices/soc0; do
	$B run /usr/local/bin/bluemkdir "$R/$d" > /dev/null
done
for f in sns_reg_config hals.conf sensor_def_qcomdev.conf; do $B put "$SRC/$f" "$R/vendor/etc/sensors/$f" 644 > /dev/null; done
n=0
for f in "$SRC"/registry/*.json; do
	if [ -n "$SKIP" ] && basename "$f" | grep -Eq "$SKIP"; then continue; fi
	$B put "$f" "$R/vendor/etc/sensors/registry/$(basename "$f")" 644 > /dev/null
	$B put "$f" "$R/vendor/etc/sensors/config/$(basename "$f")" 644 > /dev/null
	n=$((n + 1))
done
# socinfo: "format=.. id=321 version=0x20001 hw_platform=N platform_version=0x.. subtype=N"
si=$($B run /usr/local/bin/bluectl sysctl kern.blue_socinfo | tr ' ' '\n')
val() { echo "$si" | sed -n "s/^$1=//p" | head -1; }
id=$(val id); ver=$(val version); hp=$(val hw_platform); pv=$(val platform_version); st=$(val subtype)
[ -n "$id" ] || { echo "no socinfo from the phone: $si" >&2; exit 1; }
# Pixel 3's sensor configs all want hw_platform "OEM" (Google's kernel prints that for its boards; the SMEM
# number is logged, not mapped)
hpn=OEM
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
printf '%u\n' "$id" > "$tmp/soc_id"
printf '%u.%u\n' $(( (ver >> 16) & 0xff )) $(( ver & 0xff )) > "$tmp/revision"
printf '%s\n' "$hpn" > "$tmp/hw_platform"
printf '%u\n' "$pv" > "$tmp/platform_version"
printf '%u\n' "$st" > "$tmp/platform_subtype_id"
printf 'Unknown\n' > "$tmp/platform_subtype"
for f in soc_id revision hw_platform platform_version platform_subtype platform_subtype_id; do
	$B put "$tmp/$f" "$R/sys/devices/soc0/$f" 644 > /dev/null
done
echo "hexagon tree: $n registry files; soc0: id $id revision $(cat "$tmp/revision") hw_platform $hpn ($hp) platform_version $pv subtype $st"
