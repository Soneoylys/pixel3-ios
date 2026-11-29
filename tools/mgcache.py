#!/usr/bin/env python3
"""Set answers in a MobileGestalt cache (com.apple.MobileGestalt.plist) by key name.

  tools/mgcache.py CACHE.plist KEY=true|false|STRING ...
  tools/mgcache.py CACHE.plist --get KEY ...

Values go into CacheExtra under the obfuscated key (base64 of md5("MGCopyAnswer" + name),
22 characters), which MobileGestalt consults before computing an answer. The cache is pushed
at boot to /private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/
Library/Caches/com.apple.MobileGestalt.plist. Used so far: still-camera, video-camera (Camera
shown, LOG cam50) and bluetooth (Settings' Bluetooth row; computed false without Apple's BT
hardware). Check answers on the phone with tools/bluerun mgq.
"""
import base64
import hashlib
import plistlib
import sys


def obf(name):
    return base64.b64encode(hashlib.md5(b'MGCopyAnswer' + name.encode()).digest()).decode()[:22]


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, args = sys.argv[1], sys.argv[2:]
    with open(path, 'rb') as f:
        data = plistlib.load(f)
    extra = data.setdefault('CacheExtra', {})
    if args[0] == '--get':
        for k in args[1:]:
            print(k, obf(k), extra.get(obf(k), '(not in CacheExtra)'))
        return
    for a in args:
        k, v = a.split('=', 1)
        extra[obf(k)] = {'true': True, 'false': False}.get(v, v)
        print('%s (%s) = %r' % (k, obf(k), extra[obf(k)]))
    with open(path, 'wb') as f:
        plistlib.dump(data, f, fmt=plistlib.FMT_BINARY)


if __name__ == '__main__':
    main()
