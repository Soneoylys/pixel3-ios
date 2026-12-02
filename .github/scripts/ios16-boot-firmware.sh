#!/bin/bash
# Stage stock firmware for the iOS 16 Blueline hardware profile.
set -euo pipefail

work=$1
ref="$work/unixnu"
factory="$work/factory"
vendor="$factory/vendor.raw"
fw="$work/out/firmware"
mkdir -p "$fw" "$work/out/vendor/bt" "$work/out/vendor/fpc" "$work/vendor-files"

python3 - "$ref" "$factory" <<'PY'
import json
from pathlib import Path
import runpy
import sys

ref, factory = map(Path, sys.argv[1:])
tools = runpy.run_path(str(ref / "scripts/prepare-blueline-gpu.py"))
pins = json.loads((ref / "firmware/adreno630.json").read_text())
sparse = factory / "vendor.img"
if tools["digest"](sparse) != pins["vendor_sparse_sha256"]:
    raise SystemExit("Pixel 3 factory vendor image differs from the pin")
tools["unsparse"](sparse, factory / "vendor.raw", pins["vendor_raw_bytes"])
PY

7zz e "$vendor" "-o$fw" -y -bso0 -bsp0 \
  'firmware/adsp.*' 'firmware/slpi.*' firmware/wlanmdsp.mbn firmware/bdwlan-blueline.bin \
  firmware/a630_sqe.fw 'firmware/a630_zap.*' firmware/cs40l20.wmfw firmware/cs40l20.bin
for file in adsp.mdt slpi.mdt wlanmdsp.mbn bdwlan-blueline.bin a630_sqe.fw \
    a630_zap.mdt cs40l20.wmfw cs40l20.bin; do
  if [ ! -s "$fw/$file" ]; then
    echo "Missing Pixel 3 vendor firmware: $file" >&2
    exit 1
  fi
done
for processor in adsp slpi; do
  if ! compgen -G "$fw/$processor.b[0-9][0-9]" >/dev/null; then
    echo "Missing split firmware segments for $processor" >&2
    exit 1
  fi
done
bash tools/fetch-gpu-fw.sh
cp work/fw/a630_gmu.bin work/fw/LICENSE.qcom "$fw/"

7zz e "$vendor" "-o$work/out/vendor/bt" -y -bso0 -bsp0 firmware/crbtfw21.tlv firmware/crnv21.bin
7zz e "$vendor" "-o$work/out/vendor/fpc" -y -bso0 -bsp0 'firmware/fpctzappfingerprint.*' 'firmware/cmnlib64.*'
7zz x "$vendor" "-o$work/vendor-files" -y -bso0 -bsp0 'etc/sensors/*'
test -s "$work/out/vendor/bt/crbtfw21.tlv"
test -s "$work/out/vendor/bt/crnv21.bin"
test -s "$work/out/vendor/fpc/fpctzappfingerprint.mdt"
test -s "$work/out/vendor/fpc/cmnlib64.mdt"
test -s "$work/vendor-files/etc/sensors/sns_reg_config"
cp -R "$work/vendor-files/etc/sensors" "$work/out/vendor/"

# The upstream helper serves only the selected stock MCFG files over TFTP.
# Run it in CI scratch space with Intel Homebrew's debugfs and the raw vendor image.
stage="$work/modem"
debugfs="$(brew --prefix e2fsprogs)/sbin/debugfs"
mkdir -p "$stage/tools" "$stage/work/fw/ota"
ln -s "$vendor" "$stage/work/fw/ota/vendor.img"
sed "s|^D=.*|D=$debugfs|" tools/modem-fs.sh > "$stage/tools/modem-fs.sh"
bash "$stage/tools/modem-fs.sh" hw
cp -R "$stage/work/fw/modem/ro" "$fw/modem"
