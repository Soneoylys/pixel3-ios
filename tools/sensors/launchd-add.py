#!/usr/bin/env python3
"""launchd-add.py IN.plist OUT.plist [FASTRPCD ARG...] - add the fastrpcd job to a copy of an iOS 16
/System/Library/xpc/launchd.plist (launchd reads its jobs from there, not from /Library/LaunchDaemons).

The job (from ios-redfin's org.iosonpixel.fastrpcd.plist): /usr/local/bin/fastrpcd, RunAtLoad, restarted when it
exits non-zero (the sensor PD went away and comes back: it attaches again), 5 s throttle, nice -20 (every DSP
call waits on it), log /private/var/local/fastrpcd.log. Off: /var/local/fastrpcd.off.
"""
import plistlib
import sys

src, dst, args = sys.argv[1], sys.argv[2], sys.argv[3:]
d = plistlib.load(open(src, 'rb'))
d['LaunchDaemons']['/System/Library/LaunchDaemons/org.iosonpixel.fastrpcd.plist'] = {
    'Label': 'org.iosonpixel.fastrpcd',
    'ProgramArguments': ['/usr/local/bin/fastrpcd'] + args,
    'RunAtLoad': True,
    'KeepAlive': {'SuccessfulExit': False},
    'ProcessType': 'Interactive',
    'Nice': -20,
    'ThrottleInterval': 5,
    'UserName': 'root',
    'StandardOutPath': '/private/var/local/fastrpcd.log',
    'StandardErrorPath': '/private/var/local/fastrpcd.log',
}
plistlib.dump(d, open(dst, 'wb'), fmt=plistlib.FMT_BINARY)
print('%s: fastrpcd job added (%s)' % (dst, ' '.join(args) or 'no arguments'))
