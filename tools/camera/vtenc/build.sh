#!/bin/bash
# build.sh - vtenc (encode through iOS's unregistered software H.264/HEVC encoders), ad-hoc signed, into out/
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode-15.4.0.app/Contents/Developer}
mkdir -p out
xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -fobjc-arc -framework Foundation \
	-framework AVFoundation -framework VideoToolbox -framework CoreMedia -framework CoreVideo -o out/vtenc vtenc.m
codesign -s - -f out/vtenc
ls -la out/vtenc
