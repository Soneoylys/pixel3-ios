#!/usr/bin/env python3
"""check.py OUT.dylib: decode OUT's bind opcodes and check that every __stubs entry's slot is bound to the symbol
the indirect symbol table names for it (the relinker names slots from the cache's GOT, so a mismatch means a
stub calls the wrong function)."""
import sys, os, struct, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from macho import MachO, dec_adrp

m = MachO(sys.argv[1]); d = m.d
segs = [g for g in m.segs]
def uleb(p):
    v = s = 0
    while True:
        b = d[p]; p += 1; v |= (b & 0x7f) << s; s += 7
        if not b & 0x80: return v, p
def sleb(p):
    v = s = 0
    while True:
        b = d[p]; p += 1; v |= (b & 0x7f) << s; s += 7
        if not b & 0x80:
            if b & 0x40: v -= 1 << s
            return v, p
o = [c for c in m.cmds if c[0] == 0x80000022][0][1]
bind_off, bind_size = struct.unpack_from('<II', d, o + 16)
binds = {}
p, end = bind_off, bind_off + bind_size
seg = off = 0; name = None
while p < end:
    b = d[p]; p += 1; op, imm = b & 0xf0, b & 0x0f
    if op == 0x00: continue
    elif op in (0x10, 0x30): pass
    elif op == 0x20: _, p = uleb(p)
    elif op == 0x40:
        e = d.index(b'\0', p); name = bytes(d[p:e]).decode(); p = e + 1
    elif op == 0x50: pass
    elif op == 0x60: _, p = sleb(p)
    elif op == 0x70: seg = imm; off, p = uleb(p)
    elif op == 0x80: v, p = uleb(p); off += v
    elif op == 0x90: binds[segs[seg].vmaddr + off] = name; off += 8
    elif op == 0xa0: v, p = uleb(p); binds[segs[seg].vmaddr + off] = name; off += 8 + v
    elif op == 0xb0: binds[segs[seg].vmaddr + off] = name; off += 8 + imm * 8
    elif op == 0xc0:
        n, p = uleb(p); sk, p = uleb(p)
        for _ in range(n): binds[segs[seg].vmaddr + off] = name; off += 8 + sk
    else: sys.exit('bad opcode %#x' % b)
out = subprocess.run(['otool', '-Iv', sys.argv[1]], capture_output=True, text=True).stdout
stubs = {}
sec = None
for l in out.splitlines():
    if l.startswith('Indirect symbols for'): sec = l.split('(')[1].split(')')[0]
    f = l.split()
    if sec == '__TEXT,__stubs' and len(f) == 3 and f[0].startswith('0x'): stubs[int(f[0], 16)] = f[2]
bad = 0
for a, want in sorted(stubs.items()):
    fo = m.foff(a); i0 = struct.unpack_from('<I', d, fo)[0]; i1 = struct.unpack_from('<I', d, fo + 4)[0]
    page, rd = dec_adrp(i0, a)
    slot = page + ((i1 >> 10) & 0xfff) * 8
    got = binds.get(slot, '(no bind)')
    if got != want:
        bad += 1; print('%#x %s: slot %#x bound to %s' % (a, want, slot, got))
print('%d stubs, %d binds, %d mismatches' % (len(stubs), len(binds), bad))
