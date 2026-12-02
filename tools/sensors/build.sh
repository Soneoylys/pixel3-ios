#!/bin/bash
# build.sh - the SLPI sensors userland (xnu 0294) into out/, ad-hoc signed:
#   fastrpcd  the SLPI sensors' file service over /dev/blueline-fastrpc (ios-redfin phone/fastrpc, built from
#             hexagonrpcd: GPL-3.0-or-later, a separate program; fastrpc/LICENSE.hexagonrpc)
#   sensd     SEE (QMI service 400) client over /dev/blueline-qrtr (ios-redfin phone/sensors, MIT)
# Sources: DenialOfGravity/ios-redfin 23019ab (LICENSE.ios-redfin). Host tests: sh fastrpc/test.sh, sh sensd/test.sh.
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode-15.4.0.app/Contents/Developer}
CC=(xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -Wextra -Wno-unused-parameter)
mkdir -p out
(cd fastrpc && "${CC[@]}" -Wno-missing-field-initializers -I. -Icompat -o ../out/fastrpcd \
	fastrpcd.c transport.c apps_std.c apps_mem.c listener.c localctl.c iobuffer.c hexagonrpc.c handle.c error.c \
	remotectl.c log.c interface/adsp_default_listener.c interface/adsp_listener.c interface/apps_mem.c \
	interface/apps_std.c -lpthread)
(cd sensd && "${CC[@]}" -o ../out/sensd sensd.c sensor.c sns.c pb.c rqrtr.c qmi.c)
codesign -f -s - out/fastrpcd
codesign -f -s - --entitlements sensd/sensd-ents.plist out/sensd	# entitlements: --orient-inject (backboardd)
ls -la out/fastrpcd out/sensd
