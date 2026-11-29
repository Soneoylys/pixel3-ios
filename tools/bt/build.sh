#!/bin/bash
# build.sh - btup (WCN3990 bring-up through /dev/bluebt), ad-hoc signed, into out/
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode-15.4.0.app/Contents/Developer}
mkdir -p out
xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -o out/btup btup.c
codesign -s - -f out/btup
ls -la out/btup
