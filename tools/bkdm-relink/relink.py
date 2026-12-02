#!/usr/bin/env python3
"""relink.py IN OUT CACHE A2SJSON: turn a DyldExtractor extract of a plain-arm64 dyld-cache image back into a
loadable dylib (rebase + bind opcodes, own GOT for the cache's shared GOT, ObjC copies replaced by binds)."""
import sys, os, struct, json, subprocess, re, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from macho import MachO, dec_adrp, dec_branch, sx

IN, OUT, CACHE, A2S = sys.argv[1:5]
m = MachO(IN)
d = m.d
B = m.seg('__TEXT').vmaddr
PG = 0x4000
# 16K pages are counted from __TEXT (B), not from 0: the cache places images only 4K aligned, and dyld maps each
# segment at load address + (vmaddr - B), so (vmaddr - B) must be 16K aligned.
al_dn = lambda a: B + ((a - B) & ~(PG - 1))
al_up = lambda a: B + ((a - B + PG - 1) & ~(PG - 1))
log = lambda *a: print('relink:', *a)

# ---------- cache address -> symbol (ipsw a2s, cached) ----------
a2s = json.load(open(A2S)) if os.path.exists(A2S) else {}
def resolve(a):
    k = hex(a)
    if k not in a2s:
        r = subprocess.run(['ipsw', 'dyld', 'a2s', '-i', '--no-color', CACHE, k], capture_output=True, text=True)
        t = ' '.join((r.stdout + r.stderr).split())
        mm = re.search(r'IMAGE -+ > (\S*) \((\S*)\) 0x[0-9a-f]+: (.*)$', t)
        a2s[k] = [mm.group(1), mm.group(2), mm.group(3).strip()] if mm else ['', '', '?']
        json.dump(a2s, open(A2S, 'w'), indent=0)
    return a2s[k]

def in_img(a): return m.seg_of(a) is not None
def in_cache(a): return 0x180000000 <= a < 0x240000000 and not in_img(a)
def cstr(a):
    o = m.foff(a); return bytes(d[o:d.index(b'\0', o)])

# ---------- symbols / ordinals ----------
syms = m.symbols()
dylibs = [d[o + 24:o + csz].split(b'\0')[0].decode() for cmd, o, csz in m.cmds if cmd in (0xc, 0x80000018)]
undef = {}
for n, ty, sc, de, va in syms:
    if ty & 0xe == 0 and ty & 1:
        undef[n] = ((de >> 8) & 0xff, bool(de & 0x40))       # ordinal, weak ref
def ordinal_for(name, image=''):
    if name in undef: return undef[name]
    if image in dylibs: return dylibs.index(image) + 1, False
    return -2, False                                       # flat lookup

# ---------- fixups we collect: address -> ('rebase', target) | ('bind', name) ----------
fix = {}
def set_ptr(a, v): struct.pack_into('<Q', d, m.foff(a), v)

# new segment __RLGOT: mirrored cache GOT pages + extra slots + string pool
X = m.seg('__EXTRA_OBJC')
RL = al_up(X.vmaddr + X.vmsize)
rl_pages = {}            # cache 4K page -> RL page address
rl = bytearray()
def rl_page(cp):
    if cp not in rl_pages:
        rl_pages[cp] = RL + len(rl); rl.extend(b'\0' * 0x1000)
    return rl_pages[cp]
def rl_extra(n):         # n bytes, 8 aligned, in a fresh area
    while len(rl) % 8: rl.append(0)
    a = RL + len(rl); rl.extend(b'\0' * n); return a
strpool = {}
def own_string(s):
    """address of NUL-terminated s inside the image (existing copy, else appended to __RLGOT)"""
    pat = s + b'\0'
    for c in m.sects:
        if c.seg == '__TEXT' and c.name in ('__objc_classname', '__objc_methname', '__objc_methtype', '__cstring'):
            o = d.find(pat, c.offset, c.offset + c.size)
            while o >= 0 and o > c.offset and d[o - 1] != 0:
                o = d.find(pat, o + 1, c.offset + c.size)
            if o >= 0: return c.addr + (o - c.offset)
    if s not in strpool:
        a = rl_extra(len(pat)); rl[a - RL:a - RL + len(pat)] = pat; strpool[s] = a
    return strpool[s]

# ---------- 1. code: ADRP into the cache's shared GOT -> mirrored page in __RLGOT ----------
n_adrp = 0; got_slots = {}
code = [c for c in m.sects if c.seg == '__TEXT' and c.flags & 0x80000400]
for c in code:
    for pc in range(c.addr, c.addr + c.size, 4):
        ins = m.u32(pc)
        b = dec_branch(ins, pc)
        if b and not in_img(b[0]):
            sys.exit('relink: external branch at %#x -> %#x (%s)' % (pc, b[0], resolve(b[0])))
        a = dec_adrp(ins, pc)
        if not a or in_img(a[0]) or in_img(a[0] + 0xfff): continue
        np = rl_page(a[0]); n_adrp += 1
        # follow every use of this ADRP's register until it is redefined (bounded window)
        rd = a[1]
        for q in range(pc + 4, min(pc + 64, c.addr + c.size), 4):
            u = m.u32(q)
            if u & 0xffc00000 == 0xf9400000 and (u >> 5) & 31 == rd:      # ldr xT, [xN, #imm]
                got_slots[a[0] + ((u >> 10) & 0xfff) * 8] = q
                if u & 31 == rd: break
            elif u & 0xff800000 == 0x91000000 and (u >> 5) & 31 == rd:    # add: direct address, not a GOT load
                sys.exit('relink: adrp+add into the cache at %#x' % q)
            elif u & 31 == rd and not (u & 0xffc00000 == 0xf9000000):    # register redefined
                break
        imm = ((np & ~0xfff) - (pc & ~0xfff)) >> 12
        imm &= (1 << 21) - 1
        struct.pack_into('<I', d, m.foff(pc), (ins & 0x9f00001f) | ((imm & 3) << 29) | ((imm >> 2) << 5))
log('code: %d ADRPs into the cache GOT rewritten, %d slots, %d pages' % (n_adrp, len(got_slots), len(rl_pages)))

def cache_u64(a): return cache_raw(a) & 0xffffffffff
def cache_raw(a):
    k = 'raw:' + hex(a)
    if k not in a2s:
        r = subprocess.run(['ipsw', 'dyld', 'dump', '--no-color', CACHE, hex(a), '--size', '8'], capture_output=True, text=True)
        mm = re.search(r'^%016x:\s+((?:[0-9a-f]{2} ){8})' % a, r.stdout, re.M)
        a2s[k] = int.from_bytes(bytes.fromhex(mm.group(1).replace(' ', '')), 'little')
        json.dump(a2s, open(A2S, 'w'), indent=0)
    return a2s[k]
DYLDEX = os.environ.get('DYLDEX', 'dyldex')
def stub_name(img, a):
    k = 'stub:' + hex(a)
    if k not in a2s:
        ex = os.path.join(os.path.dirname(A2S), 'ex', os.path.basename(img))
        if not os.path.exists(ex):
            os.makedirs(os.path.dirname(ex), exist_ok=True)
            subprocess.run([DYLDEX, '-e', img, '-o', ex, CACHE], capture_output=True)
        r = subprocess.run(['otool', '-Iv', ex], capture_output=True, text=True).stdout
        mm = re.search(r'^0x%016x\s+\d+\s+(\S+)' % a, r, re.M)
        a2s[k] = mm.group(1) if mm else '?'
        json.dump(a2s, open(A2S, 'w'), indent=0)
    return a2s[k]
def got_name(slot):
    img, sec, nm = resolve(slot)
    if nm.startswith('_ptr.'): return nm[5:]
    t = cache_u64(slot); img, sec, nm = resolve(t)          # unnamed slot: what it points at
    if sec.endswith('__stubs') and nm == '?':               # another image's stub (interposable export): its name
        nm = stub_name(img, t)
    if nm in ('?', '') or '+' in nm: sys.exit('relink: cache GOT slot %#x -> %#x is %s %s' % (slot, t, sec, nm))
    return nm
for s in sorted(got_slots):
    fix[rl_page(s & ~0xfff) + (s & 0xfff)] = ('bind', got_name(s))

# ---------- 2. __gcc_except_tab: pc-relative refs into the cache GOT ----------
et = m.sect('__TEXT', '__gcc_except_tab'); n_et = 0
if et:
    for a in range(et.addr, et.addr + et.size - 3):
        t = a + sx(struct.unpack_from('<I', d, m.foff(a))[0], 32)
        if 0x20f72f000 <= t < 0x20f760000 and not in_img(t) and t % 8 == 0:
            nm = resolve(t)[2]
            if nm.startswith('_ptr.'):
                ns = rl_page(t & ~0xfff) + (t & 0xfff)
                fix[ns] = ('bind', nm[5:])
                struct.pack_into('<i', d, m.foff(a), ns - a); n_et += 1
log('gcc_except_tab: %d typeinfo refs moved' % n_et)

# ---------- 3. unwind personality -> own slot bound to ___objc_personality_v0 ----------
uw = m.sect('__TEXT', '__unwind_info')
v = struct.unpack_from('<7I', d, m.foff(uw.addr))
pslot = rl_extra(8); fix[pslot] = ('bind', '___objc_personality_v0')
for i in range(v[6]):
    struct.pack_into('<I', d, m.foff(uw.addr + v[5] + 4 * i), pslot - B)
log('unwind: %d personalities -> ___objc_personality_v0' % v[6])

# ---------- 4. ObjC: class copies in __EXTRA_OBJC, protocols, method list flags ----------
own_classes = set()
cl = m.sect('__DATA_CONST', '__objc_classlist')
for a in range(cl.addr, cl.addr + cl.size, 8):
    c = m.u64(a); own_classes.add(c); own_classes.add(m.u64(c))
def class_copy_name(p):
    ro = m.u64(p + 32) & ~7
    meta = m.u32(ro) & 1
    return ('_OBJC_METACLASS_$_' if meta else '_OBJC_CLASS_$_') + cstr(m.u64(ro + 24)).decode()
in_x = lambda a: X.vmaddr <= a < X.vmaddr + X.vmsize
copy_slots = {}
for sec in (('__DATA', '__objc_classrefs'), ('__DATA', '__objc_superrefs')):
    c = m.sect(*sec)
    for a in range(c.addr, c.addr + c.size, 8):
        if in_x(m.u64(a)): copy_slots[a] = class_copy_name(m.u64(a))
for c in own_classes:
    for off in (0, 8):                                     # isa, superclass
        t = m.u64(c + off)
        if in_x(t): copy_slots[c + off] = class_copy_name(t)
        elif t == 0 and off == 8 and c not in own_classes: pass
    if m.u64(c + 16) == 0: fix[c + 16] = ('bind', '__objc_empty_cache')
log('objc: %d refs to copied classes -> binds (%s)' % (len(copy_slots), ', '.join(sorted(set(copy_slots.values())))[:300]))
for a, n in copy_slots.items(): fix[a] = ('bind', n)

# method lists: drop the cache's uniqued/fixed-up flags (0x8000000f -> 0x8000000c)
ml = m.sect('__TEXT', '__objc_methlist'); a = ml.addr; n_ml = 0
while a < ml.addr + ml.size:
    es, cnt = struct.unpack_from('<2I', d, m.foff(a))
    if es & 0xffff == 0: a += 4; continue
    if es & 3: struct.pack_into('<I', d, m.foff(a), es & ~3); n_ml += 1
    a += 8 + (es & 0xfffc) * cnt
for a in range(X.vmaddr, X.vmaddr + X.filesize, 4):
    if m.u32(a) == 0x8000000f: struct.pack_into('<I', d, m.foff(a), 0x8000000c); n_ml += 1
log('objc: %d method lists unflagged' % n_ml)

# protocols: own protolist and every protocol reached from protocol lists; clear cache flag bits 29-31
seen = set()
def proto(p):
    if p in seen or not in_img(p): return
    seen.add(p)
    fl = m.u32(p + 0x44)
    if fl & 0xe0000000: struct.pack_into('<I', d, m.foff(p + 0x44), fl & 0x1fffffff)
    pl = m.u64(p + 16)
    if pl and in_img(pl): plist(pl)
def plist(pl):
    for i in range(m.u64(pl)): proto(m.u64(pl + 8 + 8 * i))
pr = m.sect('__DATA_CONST', '__objc_protolist')
for a in range(pr.addr, pr.addr + pr.size, 8): proto(m.u64(a))
for c in own_classes:
    ro = m.u64(c + 32) & ~7; bp = m.u64(ro + 40)
    if bp and in_img(bp): plist(bp)
log('objc: %d protocols checked' % len(seen))
# __objc_imageinfo: OptimizedByDyld (1 << 3) makes libobjc look the image up in the cache's preoptimised header
# tables (map_images_nolock stored into cache text); cleared, with the version word libobjc expects (0)
for c in m.sects:
    if c.name == '__objc_imageinfo':
        v, fl = struct.unpack_from('<II', d, c.offset)
        struct.pack_into('<II', d, c.offset, 0, fl & ~(1 << 3) & ~(1 << 7))
        log('objc: imageinfo version %#x flags %#x -> 0 %#x' % (v, fl, fl & ~(1 << 3) & ~(1 << 7)))

# ---------- 5. data pointers ----------
cnt = collections.Counter()
for g in m.segs:
    if g.name in ('__TEXT', '__LINKEDIT'): continue
    got = m.sect(g.name, '__got')
    for a in range(g.vmaddr, g.vmaddr + g.filesize, 8):
        if a in fix: continue
        if got and got.addr <= a < got.addr + got.size: continue
        v = m.u64(a)
        if v == 0: continue
        if in_img(v):
            fix[a] = ('rebase', v); cnt['rebase'] += 1
        elif in_cache(v):
            img, sec, nm = resolve(v)
            if nm == '?' or nm.startswith('_$s'):
                cnt['not a pointer'] += 1; continue          # method list headers etc.
            if sec.endswith('__objc_classname') or sec.endswith('__objc_methname') or sec.endswith('__cstring'):
                fix[a] = ('rebase', own_string(nm[1:-1].encode()))
                cnt['string'] += 1
            elif in_x(a) and sec.endswith('__objc_const'):
                set_ptr(a, 0); cnt['protocol copy field zeroed'] += 1
            else:
                if nm.startswith('_ptr.'): sys.exit('relink: data pointer %#x to cache GOT %s' % (a, nm))
                fix[a] = ('bind', nm); cnt['bind'] += 1
log('data:', dict(cnt))

# __got: indirect symbols
ind = m.indirect()
for c in m.sects:
    if c.flags & 0xff == 6:                                # S_NON_LAZY_SYMBOL_POINTERS
        for i in range(c.size // 8):
            fix[c.addr + 8 * i] = ('bind', syms[ind[c.r1 + i]][0])

# ---------- 5b. relative method lists -> pointer method lists in __RLGOT ----------
# The cache's relative method lists name their selectors through a selector-reference pool dyldex built in
# __EXTRA_OBJC. That pool is not an __objc_selrefs section, so libobjc never registers it: the names are plain
# string pointers, lookups by SEL fail (-[BiometricKitXPCServerMesa init] was never called; the superclass's ran).
# Each relative list becomes a classic list (entsize 24: SEL as a string pointer, types, IMP) in writable
# __RLGOT, which libobjc uniques and sorts like any non-cache image's, and every pointer to the old list
# (class ro, category, protocol) is moved to the new one.
mlmap = {}; n_m = 0
a = ml.addr
while a < ml.addr + ml.size:
    es, cnt_ = struct.unpack_from('<2I', d, m.foff(a))
    if es & 0xffff == 0: a += 4; continue
    size = es & 0xfffc
    if es & 0x80000000 and size == 12:
        nl = rl_extra(8 + 24 * cnt_)
        struct.pack_into('<2I', rl, nl - RL, 24, cnt_)
        for i in range(cnt_):
            e = a + 8 + 12 * i
            sref = e + sx(m.u32(e), 32)
            sel = m.u64(sref)
            if not in_img(sel):
                sys.exit('relink: method list %#x entry %d: selector %#x outside the image' % (a, i, sel))
            types = e + 4 + sx(m.u32(e + 4), 32)
            imp = e + 8 + sx(m.u32(e + 8), 32)
            for k, t in enumerate((sel, types, imp)):
                fix[nl + 8 + 24 * i + 8 * k] = ('rebase', t)
            n_m += 1
        mlmap[a] = nl
    a += 8 + size * cnt_
n_re = 0
for p, (k, t) in list(fix.items()):
    if k == 'rebase' and t in mlmap and not (RL <= p < RL + len(rl)):
        fix[p] = ('rebase', mlmap[t]); n_re += 1
log('objc: %d relative method lists (%d methods) -> pointer lists in __RLGOT, %d references moved'
    % (len(mlmap), n_m, n_re))

# ---------- 6. new layout ----------
segs = [g for g in m.segs if g.name != '__LINKEDIT']
lay = []                 # (name, oldvm, newvm, vmsize, fileoff, data bytes, prot, sects)
fo = 0
for g in segs:
    lo = al_dn(g.vmaddr)
    hi = g.vmaddr + g.vmsize
    end_file = g.vmaddr + g.filesize
    if lay and lo < lay[-1]['lo'] + lay[-1]['vmsize']:
        # shares a 16K page with the segment before it (dyldex's __EXTRA_OBJC right after __DATA_DIRTY):
        # becomes part of that segment, so a segment without sections only
        p = lay[-1]
        assert not g.sects and p['seg'].initprot == g.initprot, (g.name, p['name'])
        p['blob'].extend(b'\0' * (end_file - p['lo'] - len(p['blob'])))
        p['blob'][g.vmaddr - p['lo']:] = d[g.fileoff:g.fileoff + g.filesize]
        p['vmsize'] = al_up(max(hi, p['lo'] + p['vmsize'])) - p['lo']
        fo = p['fileoff'] + len(p['blob'])
        log('layout: %s merged into %s (shared 16K page)' % (g.name, p['name']))
        continue
    blob = bytearray(end_file - lo)
    blob[g.vmaddr - lo:] = d[g.fileoff:g.fileoff + g.filesize]
    fo = lo - B             # flat: fileoff == vmaddr (see below)
    lay.append(dict(name=g.name, lo=lo, vmsize=al_up(hi) - lo, fileoff=fo, blob=blob, seg=g))
    fo += len(blob)
# __RLGOT
fo = RL - B
lay.append(dict(name='__RLGOT', lo=RL, vmsize=(len(rl) + PG - 1) & ~(PG - 1), fileoff=fo, blob=rl, seg=None))
fo += len(rl)
def lay_of(a):
    for i, s in enumerate(lay):
        if s['lo'] <= a < s['lo'] + s['vmsize']: return i, s
# apply fixups into the blobs
binds = []; rebases = []
for a, (k, t) in sorted(fix.items()):
    i, s = lay_of(a); off = a - s['lo']
    if k == 'rebase':
        struct.pack_into('<Q', s['blob'], off, t - B); rebases.append((i, off))
    else:
        struct.pack_into('<Q', s['blob'], off, 0); binds.append((i, off, t))
json.dump(sorted(set(b[2] for b in binds)), open(OUT + '.binds.json', 'w'), indent=0)
log('fixups: %d rebases, %d binds (%d distinct symbols)' % (len(rebases), len(binds), len(set(b[2] for b in binds))))

def uleb(v):
    o = bytearray()
    while True:
        b = v & 0x7f; v >>= 7
        o.append(b | (0x80 if v else 0))
        if not v: return o
rb = bytearray([0x11])                                       # SET_TYPE_IMM pointer
for i, off in rebases: rb += bytes([0x20 | i]) + uleb(off) + bytes([0x51])   # SET_SEG_AND_OFFSET, DO_REBASE_IMM_TIMES 1
rb.append(0)
bd = bytearray([0x51])                                       # SET_TYPE_IMM pointer
for i, off, n in sorted(binds, key=lambda b: (b[2], b[0], b[1])):
    o, weak = ordinal_for(n, '')
    if o < 0: bd.append(0x30 | (o & 0xf))
    elif o < 16: bd.append(0x10 | o)
    else: bd += bytes([0x20]) + uleb(o)
    bd += bytes([0x40 | (1 if weak else 0)]) + n.encode() + b'\0'
    bd += bytes([0x70 | i]) + uleb(off) + bytes([0x90])
bd.append(0)
weak_dylibs = [n for n, (o, w) in undef.items() if w]

# ---------- 7. linkedit ----------
cmds = {cmd: (o, csz) for cmd, o, csz in m.cmds}
def lc_data(cmd):
    o, _ = cmds[cmd]; off, size = struct.unpack_from('<2I', d, o + 8); return bytes(d[off:off + size])
exports = lc_data(0x80000033)
fstarts = lc_data(0x26); dic = lc_data(0x29)
nl = bytearray()
for n, ty, sc, de, va in syms:
    pass
nl = bytearray(d[m.symoff:m.symoff + 16 * m.nsyms])
for i in range(m.nsyms):
    sxo, ty, sc, de, va = struct.unpack_from('<IBBHQ', nl, 16 * i)
    if sc: struct.pack_into('<Q', nl, 16 * i + 8, va - B)
indb = bytes(d[m.indirectsymoff:m.indirectsymoff + 4 * m.nindirect])
strs = bytes(d[m.stroff:m.stroff + m.strsize])
le = bytearray(); leo = {}
def put(k, b):
    while len(le) % 8: le.append(0)
    leo[k] = len(le); le.extend(b)
for k, b in (('rebase', rb), ('bind', bd), ('export', exports), ('fstarts', fstarts), ('dic', dic),
             ('sym', nl), ('ind', indb), ('str', strs)):
    put(k, b)
le_vm = al_up(lay[-1]['lo'] + lay[-1]['vmsize'])
# Flat file: every segment's fileoff equals its vmaddr, as ld64 lays out. dyld (iOS 16) checks the image before
# mapping it, on the file mapped as is, and finds sections there by vmaddr (MachOAnalyzer::hasSwiftOrObjC reads
# __objc_imageinfo at header + sectAddr from neverUnload); with the cache's VM gaps kept that would point past
# the file's end. The gaps become zeros in the file (about 137 MB for libBKDM1).
le_fo = le_vm - B
abs_ = lambda k: le_fo + leo[k]

# ---------- 8. load commands ----------
lc = bytearray(); ncmds = 0
def add(b):
    global lc, ncmds
    lc += b; ncmds += 1
def seg_cmd(s, sects, maxp, initp):
    h = struct.pack('<II16s4Q4I', 0x19, 72 + 80 * len(sects), s['name'].encode(), s['lo'] - B, s['vmsize'],
                    s['fileoff'] if s['name'] != '__TEXT' else 0, len(s['blob']), maxp, initp, len(sects), 0)
    for c in sects:
        off = 0 if c.flags & 0xff in (1, 0xc) else s['fileoff'] + c.addr - s['lo']
        h += struct.pack('<16s16s2Q8I', c.name.encode(), c.seg.encode(), c.addr - B, c.size, off, c.align, 0, 0,
                         c.flags, c.r1, c.r2, c.r3)
    return h
for s in lay:
    g = s['seg']
    add(seg_cmd(s, g.sects if g else [], 5 if s['name'] == '__TEXT' else 3, 5 if s['name'] == '__TEXT' else 3))
add(struct.pack('<II16s4Q4I', 0x19, 72, b'__LINKEDIT', le_vm - B, (len(le) + PG - 1) & ~(PG - 1), le_fo, len(le), 1, 1, 0, 0))
keep = (0xd, 0xc, 0x80000018, 0x1b, 0x32, 0x2a)              # ID_DYLIB, LOAD_DYLIB, LOAD_WEAK, UUID, BUILD_VERSION, SOURCE_VERSION
for cmd, o, csz in m.cmds:
    if cmd in keep:
        b = bytearray(d[o:o + csz])
        if cmd == 0x1b: b[8:24] = os.urandom(16)
        add(bytes(b))
add(struct.pack('<12I', 0x80000022, 48, abs_('rebase'), len(rb), abs_('bind'), len(bd), 0, 0, 0, 0,
                abs_('export'), len(exports)))
add(struct.pack('<4I', 0x26, 16, abs_('fstarts'), len(fstarts)))
add(struct.pack('<4I', 0x29, 16, abs_('dic'), len(dic)))
add(struct.pack('<6I', 2, 24, abs_('sym'), m.nsyms, abs_('str'), len(strs)))
o, _ = cmds[0xb]; ds = list(struct.unpack_from('<18I', d, o + 8))
ds[12] = abs_('ind'); ds[0:0] = []
for i in (6, 8, 10, 14, 16): ds[i] = ds[i + 1] = 0
add(struct.pack('<2I18I', 0xb, 80, *ds))
mh = struct.pack('<8I', 0xfeedfacf, 0x0100000c, 0, 6, ncmds, len(lc), (m.flags & ~0x80000001) | 0, 0)
text = lay[0]
first = min(c.offset for c in m.seg('__TEXT').sects)
if 32 + len(lc) + 64 > first: sys.exit('relink: load commands do not fit (%d > %d)' % (32 + len(lc), first))
text['blob'][0:32 + len(lc)] = mh + lc
text['blob'][32 + len(lc):first] = b'\0' * (first - 32 - len(lc))

out = bytearray(le_fo + len(le))
for s in lay: out[s['fileoff']:s['fileoff'] + len(s['blob'])] = s['blob']
out[le_fo:] = le
open(OUT, 'wb').write(out)
log('wrote %s: %d bytes, vm span %#x, %d load commands' % (OUT, len(out), le_vm - B + len(le), ncmds))
