#!/usr/bin/env python3
"""launchd-add.py [--sensd] IN.plist OUT.plist [FASTRPCD ARG...] - add the fastrpcd job (and with --sensd the
sensd --daemon job) to a copy of an iOS 16 /System/Library/xpc/launchd.plist (launchd reads its jobs from there,
not from /Library/LaunchDaemons).

The job (from ios-redfin's org.iosonpixel.fastrpcd.plist): /usr/local/bin/fastrpcd, RunAtLoad, restarted when it
exits non-zero (the sensor PD went away and comes back: it attaches again), 5 s throttle, nice -20 (every DSP
call waits on it), log /private/var/local/fastrpcd.log. Off: /var/local/fastrpcd.off.
"""
import plistlib
import sys

argv = sys.argv[1:]
sensd = argv[:1] == ['--sensd']
if sensd:
    argv = argv[1:]
src, dst, args = argv[0], argv[1], argv[2:]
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
if sensd:
    # ios-redfin org.iosonpixel.sensd: streams what iOS asks for into /dev/redwood-motion (kernel 0295/0296,
    # sweetmotion=MASK); waits for the DSP itself; restarted 10 s after a failure.
    d['LaunchDaemons']['/System/Library/LaunchDaemons/org.iosonpixel.sensd.plist'] = {
        'Label': 'org.iosonpixel.sensd',
        'ProgramArguments': ['/usr/local/bin/sensd', '--daemon'],
        'RunAtLoad': True,
        'KeepAlive': {'SuccessfulExit': False},
        'ThrottleInterval': 10,
        'UserName': 'root',
        'StandardOutPath': '/private/var/local/sensd.log',
        'StandardErrorPath': '/private/var/local/sensd.log',
    }
plistlib.dump(d, open(dst, 'wb'), fmt=plistlib.FMT_BINARY)
print('%s: fastrpcd job added (%s)%s' % (dst, ' '.join(args) or 'no arguments', ', sensd --daemon' if sensd else ''))
