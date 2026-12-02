#!/usr/bin/env python3
"""Build the phone's launchd.plist from the IPSW original, with jobs put back.

  tools/launchd-build.py [--bluetooth] [--job PLIST]... OUT [LABEL...]

What tools/iosroot-tweaks.py makes of work/orig/System/Library/xpc/launchd.plist
(_PanicOnCrash renamed, the DENY jobs removed, the bluerun job added), except that
each LABEL given is kept. No root and no image: the result goes to the phone with
  tools/phonetest.sh --push OUT:/System/Library/xpc/launchd.plist
e.g. tools/launchd-build.py work/test/launchd-wifid.plist com.apple.wifid

The Bluetooth jobs are always set up as iosroot-tweaks.py does (bluetoothd on
the kernel control 0257 makes, BlueTool stand-in, com.blueline.btup);
--bluetooth is accepted and does nothing (it was needed before kernel 0265).
--job PLIST adds that job file as /System/Library/LaunchDaemons/<file name> (e.g. the Touch ID jobs in
tools/fpc: com.apple.biometrickitd.mesa.plist, com.blueline.sweetfpcd.plist).
"""
import importlib.util
import os
import plistlib
import sys

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('tweaks', os.path.join(here, 'iosroot-tweaks.py'))
tweaks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tweaks)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    args = sys.argv[1:]
    args = [a for a in args if a != '--bluetooth']	# the default now
    add = []
    while '--job' in args:
        i = args.index('--job')
        add.append(args[i + 1])
        del args[i:i + 2]
    if not args:
        sys.exit(__doc__)
    out, keep = args[0], set(args[1:])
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
    tweaks.bluetooth_jobs(jobs)
    for p in add:
        with open(p, 'rb') as f:
            jobs['/System/Library/LaunchDaemons/' + os.path.basename(p)] = plistlib.load(f)
    with open(out, 'wb') as f:
        plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
    print('%s: %d jobs removed, kept %s, added %s' % (out, len(gone), ', '.join(kept) or 'none',
                                                     ', '.join(os.path.basename(p) for p in add) or 'none'))


if __name__ == '__main__':
    main()
