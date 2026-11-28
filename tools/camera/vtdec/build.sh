#!/bin/bash
# build.sh - vtdec (decode a video file through VTDecompressionSession), ad-hoc signed, into out/
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode-15.4.0.app/Contents/Developer}
mkdir -p out
xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -O2 -Wall -fobjc-arc -framework Foundation \
	-framework AVFoundation -framework VideoToolbox -framework CoreMedia -framework CoreVideo -o out/vtdec vtdec.m
codesign -s - -f out/vtdec
ls -la out/vtdec
