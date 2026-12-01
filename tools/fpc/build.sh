#!/bin/bash
# build.sh - sweetfpcd (FPC fingerprint TA daemon behind the SweetMesa persona, kernel 0293) into out/, ad-hoc signed.
# Sources from ios-redfin (DenialOfGravity/ios-redfin 23019ab, phone/fpc, MIT, LICENSE.ios-redfin) on our
# tools/qsee fork. The host test of the hold logic runs first.
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode-15.4.0.app/Contents/Developer}
V=$(git rev-parse --short HEAD 2>/dev/null || date +%F)
mkdir -p out/host
cc -O2 -Wall -pthread -o out/host/test_hold test_hold.c fpcd_hold.c
out/host/test_hold > /dev/null
xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -Wextra -Wno-unused-parameter \
	-DFPCD_VERSION="\"$V\"" -o out/sweetfpcd \
	sweetfpcd.c fpcd_hold.c ../qsee/qsee_lib.c ../qsee/qsee_gk.c ../qsee/qsee_wl.c ../qsee/pmem.c \
	-framework IOKit -framework CoreFoundation
xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -o out/fpcd_start fpcd_start.c
codesign -s - -f out/sweetfpcd out/fpcd_start
ls -la out/sweetfpcd out/fpcd_start
