#!/usr/bin/env python3
"""lockburst.py DIR [N] [GAP_MS] - N screenshots (default 40) of the running phone into DIR, then which ones differ.

For the lock-screen glitches (clock, date or widgets missing or garbled for a frame): the screen should not change
between snaps, so a frame that differs from the others where they agree is a glitch. The picture is cut into tiles of
TILE x TILE pixels; per tile the median of all frames is the reference, and a tile is "off" in a frame when its mean
absolute difference from that median is over LIMIT (out of 255). Tiles that change in more than half the frames
(an animation, the minute turning over) are reported apart, not counted.

  lockburst.py DIR [N] [GAP_MS]   snap and analyse (PNGs stay in DIR: phone screenshots are not committed)
                                  The lock screen sleeps after a few seconds: a power press wakes it first if the
                                  first snap is black, and a tap on empty wallpaper (540,1500) every 4 snaps keeps it
                                  on. Black snaps (screen off) are left out of the analysis.
  lockburst.py --only DIR         analyse the PNGs already in DIR

Prints per frame the number of off tiles and their bounding box, then "glitched frames: G of N".
Needs the phone with bluesh (tools/bluesh.py) and Pillow + numpy on the Mac.
"""
import glob
import os
import subprocess
import sys
import time

import numpy as np
from PIL import Image

TILE = 24
LIMIT = 18.0


def bluesh(*args):
    here = os.path.dirname(os.path.abspath(__file__))
    return subprocess.run([sys.executable, os.path.join(here, 'bluesh.py')] + list(args), capture_output=True, text=True)


def snap(dirname, n, gap_ms):
    here = os.path.dirname(os.path.abspath(__file__))
    probe = os.path.join(dirname, 'wake.png')
    bluesh('snap', probe)
    if os.path.exists(probe) and np.asarray(Image.open(probe).convert('L')).max() < 8:
        bluesh('touch', 'key,power')
        time.sleep(2)
    for i in range(n):
        if i % 4 == 0:
            bluesh('touch', 'tap,540,1500')
        out = os.path.join(dirname, 'burst-%03d.png' % i)
        r = subprocess.run([sys.executable, os.path.join(here, 'bluesh.py'), 'snap', out], capture_output=True, text=True)
        if r.returncode != 0:
            print('snap %d failed: %s' % (i, (r.stdout + r.stderr).strip()[-200:]))
        time.sleep(gap_ms / 1000.0)


def analyse(dirname):
    paths = sorted(glob.glob(os.path.join(dirname, 'burst-*.png')))
    if len(paths) < 3:
        print('need at least 3 snaps, have %d' % len(paths))
        return 1
    frames = [np.asarray(Image.open(p).convert('L'), dtype=np.float32) for p in paths]
    dark = [p for p, f in zip(paths, frames) if f.max() < 8]
    if dark:
        print('left out, screen off: %d' % len(dark))
        frames = [f for f in frames if f.max() >= 8]
        paths = [p for p in paths if p not in dark]
        if len(paths) < 3:
            print('need at least 3 lit snaps')
            return 1
    h, w = frames[0].shape
    th, tw = h // TILE, w // TILE
    full = np.stack([f[:th * TILE, :tw * TILE] for f in frames])
    med = np.median(full, axis=0)
    diff = np.abs(full - med).reshape(len(frames), th, TILE, tw, TILE).mean(axis=(2, 4))
    off = diff > LIMIT
    busy = off.mean(axis=0) > 0.5
    glitched = 0
    for i, p in enumerate(paths):
        o = off[i] & ~busy
        n = int(o.sum())
        if n:
            ys, xs = np.nonzero(o)
            glitched += 1
            print('%s: %3d tiles off, box x %d-%d y %d-%d, worst %.0f' % (
                os.path.basename(p), n, xs.min() * TILE, (xs.max() + 1) * TILE, ys.min() * TILE, (ys.max() + 1) * TILE,
                diff[i][o].max()))
    if busy.any():
        ys, xs = np.nonzero(busy)
        print('changing in most frames (not counted): %d tiles, box x %d-%d y %d-%d' % (
            int(busy.sum()), xs.min() * TILE, (xs.max() + 1) * TILE, ys.min() * TILE, (ys.max() + 1) * TILE))
    print('glitched frames: %d of %d (%dx%d, tiles of %d px, limit %.0f)' % (glitched, len(paths), w, h, TILE, LIMIT))
    return 0


def main(argv):
    if len(argv) >= 2 and argv[0] == '--only':
        return analyse(argv[1])
    if not argv:
        print(__doc__)
        return 2
    os.makedirs(argv[0], exist_ok=True)
    snap(argv[0], int(argv[1]) if len(argv) > 1 else 40, int(argv[2]) if len(argv) > 2 else 200)
    return analyse(argv[0])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
