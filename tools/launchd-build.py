#!/usr/bin/env python3
"""Build the phone's launchd.plist from the IPSW original, with jobs put back.

  tools/launchd-build.py [--bluetooth] OUT [LABEL...]

What tools/iosroot-tweaks.py makes of work/orig/System/Library/xpc/launchd.plist
(_PanicOnCrash renamed, the DENY jobs removed, the bluerun job added), except that
each LABEL given is kept. No root and no image: the result goes to the phone with
  tools/phonetest.sh --push OUT:/System/Library/xpc/launchd.plist
e.g. tools/launchd-build.py work/test/launchd-wifid.plist com.apple.wifid

--bluetooth (kernel 0257, boot-arg bluebt=5; tools/bt): keeps bluetoothd, BlueTool,
bluetoothuserd and the BTServer jobs; bluetoothd gets
BT_HCI_TRANSPORT=H4BC:POSIX:com.apple.uart.bluetooth,3000000 (the kernel control
0257 makes, not the Skywalk one it uses by default); BlueTool runs
/usr/local/bin/bluetool -R (the stock one only knows Broadcom chips); and
com.blueline.btup runs /usr/local/bin/btup --bridge once per boot as root
(log /private/var/tmp/btup.log). The transport setting and the BlueTool
stand-in follow ios-redfin's tools-claude/bt-launchd.py.
"""
import importlib.util
import os
import plistlib
import sys

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('tweaks', os.path.join(here, 'iosroot-tweaks.py'))
tweaks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tweaks)


BT_LABELS = ('com.apple.bluetoothd', 'com.apple.BlueTool', 'com.apple.bluetoothuserd', 'com.apple.BTServer.le',
             'com.apple.BTServer.avrcp', 'com.apple.BTServer.map', 'com.apple.BTServer.pbap')
BTUP_KEY = '/System/Library/LaunchDaemons/com.blueline.btup.plist'


def bluetooth(jobs):
    for job in jobs.values():
        if job.get('Label') == 'com.apple.bluetoothd':
            job.setdefault('EnvironmentVariables', {})['BT_HCI_TRANSPORT'] = \
                'H4BC:POSIX:com.apple.uart.bluetooth,3000000'
        if job.get('Label') == 'com.apple.BlueTool':
            job['ProgramArguments'] = ['/usr/local/bin/bluetool', '-R']
            job.pop('Program', None)
    jobs[BTUP_KEY] = {
        'Label': 'com.blueline.btup',
        'ProgramArguments': ['/usr/local/bin/btup', '--bridge'],
        'RunAtLoad': True,
        'LaunchOnlyOnce': True,
        'UserName': 'root',
        'StandardOutPath': '/private/var/tmp/btup.log',
        'StandardErrorPath': '/private/var/tmp/btup.log',
    }


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    args = sys.argv[1:]
    bt = '--bluetooth' in args
    args = [a for a in args if a != '--bluetooth']
    if not args:
        sys.exit(__doc__)
    out, keep = args[0], set(args[1:])
    if bt:
        keep |= set(BT_LABELS)
    orig = os.path.join(here, '..', 'work/orig/System/Library/xpc/launchd.plist')
    with open(orig, 'rb') as f:
        plist = plistlib.load(f)
    jobs = plist['LaunchDaemons']
    for job in jobs.values():
        if '_PanicOnCrash' in job:
            job['_PanicOnCrasX'] = job.pop('_PanicOnCrash')
    gone = [k for k, j in jobs.items()
            if j.get('Label') not in keep and tweaks.denied(k, j)]
    for k in gone:
        del jobs[k]
    jobs[tweaks.BLUERUN_KEY] = dict(tweaks.BLUERUN_JOB)
    kept = sorted(j.get('Label') for j in jobs.values() if j.get('Label') in keep)
    missing = keep - set(kept)
    if missing:
        sys.exit('no such job: ' + ', '.join(sorted(missing)))
    if bt:
        bluetooth(jobs)
    with open(out, 'wb') as f:
        plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
    print('%s: %d jobs removed, kept %s' % (out, len(gone), ', '.join(kept) or 'none'))


if __name__ == '__main__':
    main()
