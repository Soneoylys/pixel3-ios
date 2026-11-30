#!/bin/sh
# Builds out/screenprobe.dylib (ad-hoc signed) for DYLD_INSERT_LIBRARIES on the phone.
set -e
cd "$(dirname "$0")"
mkdir -p out
xcrun -sdk iphoneos clang -arch arm64 -miphoneos-version-min=16.0 -O2 -Wall -dynamiclib \
	-install_name /usr/lib/screenprobe.dylib -o out/screenprobe.dylib screenprobe.c \
	-framework CoreFoundation -framework Foundation -lobjc -Wl,-no_warn_inits
codesign -f -s - out/screenprobe.dylib
echo "built out/screenprobe.dylib"
