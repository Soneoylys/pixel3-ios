import struct
class Sect: pass
class Seg: pass
class MachO:
    def __init__(s, path):
        s.d = bytearray(open(path,'rb').read()); d = s.d
        magic, cpu, sub, ft, ncmds, sz, fl, _ = struct.unpack_from('<8I', d, 0)
        assert magic == 0xfeedfacf
        s.ncmds, s.sizeofcmds, s.flags = ncmds, sz, fl
        s.segs = []; s.sects = []; s.cmds = []; o = 32
        for i in range(ncmds):
            cmd, csz = struct.unpack_from('<2I', d, o); s.cmds.append((cmd, o, csz))
            if cmd == 0x19:
                g = Seg(); g.off = o
                g.name = d[o+8:o+24].rstrip(b'\0').decode()
                g.vmaddr, g.vmsize, g.fileoff, g.filesize, g.maxprot, g.initprot, g.nsects, g.flags = struct.unpack_from('<4Q4I', d, o+24)
                g.sects = []
                for j in range(g.nsects):
                    p = o + 72 + j*80; c = Sect(); c.off = p
                    c.name = d[p:p+16].rstrip(b'\0').decode(); c.seg = d[p+16:p+32].rstrip(b'\0').decode()
                    c.addr, c.size, c.offset, c.align, c.reloff, c.nreloc, c.flags, c.r1, c.r2, c.r3 = struct.unpack_from('<2Q8I', d, p+32)
                    g.sects.append(c); s.sects.append(c)
                s.segs.append(g)
            elif cmd == 2:
                s.symoff, s.nsyms, s.stroff, s.strsize = struct.unpack_from('<4I', d, o+8)
            elif cmd == 0xb:
                v = struct.unpack_from('<18I', d, o+8); s.indirectsymoff, s.nindirect = v[12], v[13]
            o += csz
    def seg(s, n): return next(g for g in s.segs if g.name == n)
    def sect(s, seg, n): return next((c for c in s.sects if c.seg == seg and c.name == n), None)
    def seg_of(s, a):
        for g in s.segs:
            if g.name != '__LINKEDIT' and g.vmaddr <= a < g.vmaddr + g.vmsize: return g
    def sect_of(s, a):
        for c in s.sects:
            if c.addr <= a < c.addr + c.size: return c
    def foff(s, a):
        g = s.seg_of(a); return g.fileoff + a - g.vmaddr if g and a - g.vmaddr < g.filesize else None
    def u32(s, a): return struct.unpack_from('<I', s.d, s.foff(a))[0]
    def u64(s, a): return struct.unpack_from('<Q', s.d, s.foff(a))[0]
    def symbols(s):
        out = []
        for i in range(s.nsyms):
            sx, ty, sc, de, va = struct.unpack_from('<IBBHQ', s.d, s.symoff + 16*i)
            e = s.d.index(b'\0', s.stroff + sx); out.append((s.d[s.stroff+sx:e].decode('latin1'), ty, sc, de, va))
        return out
    def indirect(s):
        return list(struct.unpack_from('<%dI' % s.nindirect, s.d, s.indirectsymoff))

def sx(v, b): return v - (1 << b) if v & (1 << (b-1)) else v
def dec_branch(ins, pc):
    if ins & 0x7c000000 == 0x14000000: return pc + sx(ins & 0x3ffffff, 26) * 4, bool(ins >> 31)
def dec_adrp(ins, pc):
    if ins & 0x9f000000 == 0x90000000:
        imm = ((ins >> 29) & 3) | (((ins >> 5) & 0x7ffff) << 2)
        return (pc & ~0xfff) + sx(imm, 21) * 4096, ins & 31
