#!/bin/bash
# build.sh - qseeprobe (QSEE / TrustZone app client over /dev/pmem, kernel 0273 bluepmem=1), ad-hoc signed, into out/.
# Sources from ios-redfin (DenialOfGravity/ios-redfin redfin-int cefcd91, phone/qsee + phone/video/pmem.*, MIT,
# LICENSE.ios-redfin). The host test of the SMC whitelist runs first.
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode-15.4.0.app/Contents/Developer}
mkdir -p out/host
cc -O1 -Wall -o out/host/test_wl test_wl.c qsee_wl.c
out/host/test_wl
xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -Wno-unused-parameter \
	-o out/qseeprobe qseeprobe.c qsee_lib.c qsee_wl.c pmem.c
codesign -s - -f out/qseeprobe
ls -la out/qseeprobe
