#!/usr/bin/env python3
"""Stage iOS 16 Blueline drivers and their Darwin 24 adaptations."""

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path


XNU = '43a90889846e00bfb5cf1d255cdc0a701a1e05a4'
SWEET = '4c7cc91ea672b3ec539ad1d45f5c96784aa43f25'
HFS = '0d90b5c1924ce74cf865ff3e92f94c0cc98cd1bc'
PRELINK = 'f876e3ee62e18fc06653dd75ed7dafcfb3950ac0'
REPO = Path(__file__).resolve().parents[1]
ARM = 'osfmk/arm64'
BOARD = 'pexpert/pexpert/arm64'
MAKE = 'makedefs/MakeInc.def'
FILES = 'iokit/conf/files.arm64'


def git(tree, *args, **kwargs):
    return subprocess.run(['git', '-C', str(tree), *args], **kwargs)


def require_pin(tree, commit):
    result = git(tree, 'rev-parse', 'HEAD', check=True, capture_output=True, text=True)
    if result.stdout.strip() != commit:
        raise ValueError(f'{tree}: expected commit {commit}')
    if git(tree, 'status', '--porcelain', check=True, capture_output=True).stdout:
        raise ValueError(f'{tree}: expected a clean checkout')


def apply(tree, directory, number, moved=None, exclude=None, only=None):
    patch, = directory.glob(f'{number}-*.patch')
    moved = moved or {}
    saved = {}
    kept = []
    content = patch.read_text(encoding='utf-8', errors='surrogateescape')
    section = r'^diff --git ' if re.search(r'^diff --git ', content, re.MULTILINE) else r'^--- '
    for diff in re.split(f'(?={section})', content, flags=re.MULTILINE)[1:]:
        name, = re.findall(r'^\+\+\+ b/([^\n\t]+)', diff, flags=re.MULTILINE)
        if name == exclude or (only and name != only):
            continue
        if name not in moved:
            kept.append(diff)
            continue
        header, *hunks = re.split(r'(?=^@@ -)', diff, flags=re.MULTILINE)
        selected = moved[name]
        saved[name] = [hunks[index] for index in selected]
        remaining = [hunk for index, hunk in enumerate(hunks) if index not in selected]
        if remaining:
            kept.append(header + ''.join(remaining))
    if saved.keys() != moved.keys():
        raise ValueError(f'{patch.name}: missing moved hunk')
    if only and not kept:
        raise ValueError(f'{patch.name}: no changes for {only}')
    if kept:
        result = git(tree, 'apply', '--whitespace=nowarn', '-',
                     input=''.join(kept).encode('utf-8', errors='surrogateescape'),
                     capture_output=True)
        if result.returncode:
            raise ValueError(f'{patch.name}: {result.stderr.decode()}')
    return saved


def edit(tree, name, before, after):
    path = tree / name
    text = path.read_text(encoding='utf-8', errors='surrogateescape')
    if text.count(before) != 1:
        raise ValueError(f'{name}: missing or ambiguous context near {before.strip().splitlines()[0]}')
    path.write_text(text.replace(before, after), encoding='utf-8', errors='surrogateescape', newline='\n')


def additions(hunk):
    return ''.join(line[1:] + '\n' for line in hunk.splitlines() if line.startswith('+'))


def use_public_arm64_sources(tree, source):
    # As in ios-sweet 0006, use the MacOSX master for the public ARM64 sources.
    # Apple boards keep using their own prebuilt assembly and pmap.
    config = (tree / 'config/MASTER.arm64.MacOSX').read_text()
    base, = (line for line in config.splitlines() if line.startswith('#  KERNEL_BASE ='))
    (tree / 'config/MASTER.arm64.sweet').write_text(
        config.replace(base, base.replace('ARM_EXTRAS_BASE', 'ARM_EXTRAS_BASE nos_arm_asm nos_arm_pmap')),
        newline='\n')
    support = ('        LDFLAGS_KERNEL_ONLY += -rdynamic '
               '-Wl,-force_load,$(KDKROOT)/System/Library/KernelSupport/'
               'lib$(CURRENT_MACHINE_CONFIG).os.$(CURRENT_KERNEL_CONFIG).a\n')
    edit(tree, MAKE, support, 'ifneq ($(CURRENT_MACHINE_CONFIG),SWEET)\n' + support + 'endif\n')
    # Darwin 24 moved the builder's Tightbeam export list to this variable.
    # SWEET has no Tightbeam library, so omit its symbolset input as well.
    anchor = 'TIGHTBEAM_EXPORTS := $(SRCROOT)/config/libTightbeam.exports\n'
    edit(tree, MAKE, anchor, 'ifneq ($(CURRENT_MACHINE_CONFIG),SWEET)\n' + anchor + 'endif\n')

    # ios-sweet 0008 supplies empty units for Apple AMCC; the owner's
    # Darwin 24 reference gates those files on a separate platform option.
    # SDM845 has no Apple Memory Cache Controller.
    config_file = 'config/MASTER'
    anchor = 'options   NOS_ARM_ASM'
    edit(tree, config_file, anchor, 'options   CONFIG_APPLE_AMCC\t\t\t# <apple_amcc>\n\n' + anchor)
    files = 'osfmk/conf/files.arm64'
    for stem in ('ppl', 'ppl_amcc', 'ppl_ctrr3', 'common'):
        filename = f'osfmk/arm64/amcc_rorgn_{stem}.c'
        line, = (line for line in (tree / files).read_text().splitlines()
                 if line.startswith(filename + ' '))
        edit(tree, files, line, line + ' apple_amcc')
    # Darwin 24's CPU helper uses MPIDR constants from the registers header.
    # Match the include dependency used by the iPadOS 18 UniXNU reference.
    edit(tree, f'{BOARD}/apple_arm64_cpu.h', '#include <sys/cdefs.h>\n',
         '#include <sys/cdefs.h>\n#include <pexpert/arm64/apple_arm64_regs.h>\n')

    # Reuse the existing SWEET stand-ins for absent Apple SART, UAT and
    # CPU-specific registers. Blueline uses its own SMMU and clock drivers.
    for path in (f'{ARM}/ppl/sart.h', f'{ARM}/ppl/uat.h', f'{ARM}/tunables/tunables.s'):
        apply(tree, source, '0007', only=path)

    # The upstream non-Apple target has no Apple PMU backend. Match the
    # public config's virtual board, which also omits the Apple counters.
    edit(tree, 'config/MASTER.arm64.sweet',
         '#if SOC_IS_VIRTUALIZED\n#  CPU_COUNTERS_BASE = [ ]\n#else /*!SOC_IS_VIRTUALIZED*/\n'
         '#  CPU_COUNTERS_BASE = [ config_cpu_counters config_pervasive_cpi config_pervasive_energy ]\n'
         '#endif /*SOC_IS_VIRTUALIZED*/',
         '#  CPU_COUNTERS_BASE = [ ]')
    apply(tree, source, '0008', only='osfmk/arm/pmap/pmap_misc.c')
    # UniXNU's non-apple-cache-monitor patch uses the stock ARM cache clean.
    anchor = 'LEXT(CleanPoC_DcacheRegion_internal)\n'
    edit(tree, f'{ARM}/caches_asm.s', anchor, '#if !defined(APPLE_ARM64_ARCH_FAMILY)\n'
         '\t.globl EXT(CleanPoC_DcacheRegion_Force_nopreempt_nohid)\n'
         'LEXT(CleanPoC_DcacheRegion_Force_nopreempt_nohid)\n#endif\n' + anchor)
    pmap = 'osfmk/arm/pmap/pmap.c'
    anchor = '\tint options), ARM_FORCE_FAST_FAULT_INDEX);\n\n'
    edit(tree, pmap, anchor,
         anchor + 'MARK_AS_PMAP_TEXT static void pmap_phys_write_disable(vm_address_t va);\n\n')
    # Match the callers' feature guards, as in UniXNU non-apple-iommu-bootstrap.
    guard = 'PMAP_CS_PPL_MONITOR || PMAP_CS_INCLUDE_CODE_SIGNING'
    anchor = 'MARK_AS_PMAP_TEXT static inline void\npmap_cs_lockdown_pages('
    edit(tree, pmap, anchor, f'#if {guard}\n' + anchor)
    anchor = '\n/**\n * Perform basic validation checks on the destination only'
    edit(tree, pmap, anchor, f'#endif /* {guard} */\n' + anchor)
    # Keep the diagnostics on the public pmap path using the available PTE.
    for reason in ('ppnum 0x%x locked down, cannot be owned', 'attempt to compress ppnum 0x%x owned'):
        anchor = (f'panic("pmap_page_protect: {reason} by iommu %p, pve_p=%p",\n'
                  '\t\t\t\t    ppnum, ptep_get_iommu(pte_p), pve_p);')
        edit(tree, pmap, anchor,
             anchor.replace('iommu %p', 'iommu ptep %p').replace('ptep_get_iommu(pte_p)', 'pte_p'))

    # Replay all of ios-sweet 0009's private Apple-only export removals at
    # their Darwin 24 positions, retaining the original export checker.
    exports = apply(tree, source, '0009', {
        'config/Private.arm64.exports': (0,),
        'config/Private.exports': (0,),
    })
    for path, (hunk,) in exports.items():
        for name in re.findall(r'^-(_[^\n]+)$', hunk, re.MULTILINE):
            edit(tree, path, f'\n{name}\n', '\n')


def stage_trust_cache(tree, source):
    path = 'bsd/kern/kern_trustcache.c'
    hunks = apply(tree, source, '0015', {path: (0, 1, 2, 3, 4, 5)})[path]
    init_guard, *api_guards = (additions(hunk).replace('defined(SWEET)', 'defined(ARM64_BOARD_CONFIG_SWEET)')
                              for hunk in hunks)
    # Darwin 24 splits initialization by monitor. SWEET uses the native runtime.
    init_anchor = '#ifdef XNU_PLATFORM_BridgeOS\n\tallow_legacy_caches = true;\n#endif\n\n'
    edit(tree, path, init_anchor, init_anchor + init_guard)
    anchors = (
        '#if CONFIG_SPTM\n\tret = txm_check_trust_cache_runtime_for_uuid(check_uuid);',
        '\t/*\n\t * If we don\'t have an external manifest provided,',
        '#if CONFIG_SPTM\n\tret = txm_load_legacy_trust_cache(module_data, module_size);',
        '#if CONFIG_SPTM\n\tret = txm_query_trust_cache(query_type, cdhash, query_token);',
        '\t/* Ensure static trust caches have been initialized */\n',
    )
    for anchor, guard in zip(anchors, api_guards, strict=True):
        edit(tree, path, anchor, guard + anchor)


def stage_console(tree, source):
    serial = 'pexpert/arm/pe_serial.c'
    protos = 'pexpert/pexpert/arm/protos.h'
    init = 'osfmk/arm/arm_init.c'
    vm = f'{ARM}/arm_vm_init.c'
    start = f'{ARM}/start.s'
    exports = f'{ARM}/Makefile'

    # Keep the existing renderer and let Darwin 24's serial registration
    # select it through the defaults node and the framebuffer phandle.
    hunks = apply(tree, source, '0003', {serial: (0, 1), protos: (0,)})
    render, _ = hunks[serial]
    driver = additions(render)
    anchor = '/**\n * @brief This array maps'
    edit(tree, serial, anchor, '#if defined(SWEET)\n' + driver + '#endif\n\n' + anchor)
    edit(tree, serial, 'fbcon_probe(void)\n{\n\tDTEntry entry;\n',
         'fbcon_probe(const DeviceTreeNode *entry)\n{\n')
    edit(tree, serial,
         '\tif (SecureDTFindEntry("name", "sweet-fbcon", &entry) != kSuccess ||\n'
         '\t    SecureDTGetProperty(entry, "reg", (void const **)&reg, &size) != kSuccess || size < 16) {',
         '\tif (SecureDTGetProperty(entry, "reg", (void const **)&reg, &size) != kSuccess || size < 16) {')
    edit(tree, serial, '} driver_setup_functions[] = {\n',
         '} driver_setup_functions[] = {\n#if defined(SWEET)\n'
         '\t{ .compatible = "sweet,fbcon", .setup = fbcon_probe },\n#endif\n')
    edit(tree, protos, '\tSERIAL_DCC_UART=0x8\n',
         '\tSERIAL_DCC_UART=0x8,\n\tSERIAL_SWEET_FBCON=0x10\n')

    hunks = apply(tree, source, '0010', {init: (6,), start: (0, 1)})
    before_vm, = hunks[init]
    first_band, boot_mapping = hunks[start]
    anchor = '\tarm_vm_init(xmaxmem, args);\n'
    edit(tree, init, anchor, additions(before_vm) + anchor)
    anchor = '\tmov\t\tx20, x0\n\tmov\t\tx21, #0\n\n'
    edit(tree, start, anchor, anchor + additions(first_band))
    anchor = '\t/* Ensure TTEs are visible */'
    edit(tree, start, anchor, additions(boot_mapping) + anchor)

    apply(tree, source, '0011', {vm: (1,)})
    edit(tree, vm, 'real_phys_size + ARM64_PHYSMAP_SLIDE_RANGE) >> ARM_TT_L1_SHIFT',
         'real_phys_size + ARM64_PHYSMAP_SLIDE_RANGE + ARM64_PHYSMAP_ALIGNMENT_PADDING) >> ARM_TT_L1_SHIFT')
    hunks = apply(tree, source, '0012',
                  {vm: (0, 1, 2, 3), init: (0, 1), exports: (0,), serial: (0, 1)})
    helpers, _, _, _ = hunks[vm]
    anchor = 'void\narm_vm_init(uint64_t memory_size, boot_args * args)\n'
    edit(tree, vm, anchor, additions(helpers) + anchor)
    anchor = '\tarm_vm_physmap_init(args);\n'
    edit(tree, vm, anchor, '#if defined(SWEET)\n\tsweet_early_map_final();\n#endif\n' + anchor)
    edit(tree, vm, '\t/* The framebuffer VA=PA mapping belongs to the outgoing TTBR0. */\n'
         '\tsweet_early_disable();\n',
         '#if defined(SWEET)\n\t/* Switch to the final TTBR1 framebuffer alias before dropping TTBR0. */\n'
         '\tsweet_early_relocate(SWEET_EARLY_FB_VA);\n#endif\n')
    # Match the monitor guard in UniXNU's non-apple-cache-monitor patch.
    anchor = '\tml_enable_monitor();\n'
    edit(tree, vm, anchor, '#if XNU_MONITOR\n' + anchor + '#endif\n')
    edit(tree, vm, '\tflush_mmu_tlb();\n\tkva_active = TRUE;',
         '\tflush_mmu_tlb();\n\tsweet_early_mark(10, "TTBR0 off; TLB flushed");\n\tkva_active = TRUE;')
    anchor = '\tinvalid_tte = (tt_entry_t*)(phystokv(invalid_ttep));\n'
    edit(tree, vm, anchor, anchor + '\tsweet_early_mark(11, "physmap table pointers rebound");\n')
    anchor = '\tpmap_bootstrap(dynamic_memory_begin);\n'
    edit(tree, vm, anchor, '\tsweet_early_mark(12, "calling pmap_bootstrap");\n' + anchor +
         '\tsweet_early_mark(13, "pmap_bootstrap done");\n')
    anchor = '\tarm_vm_init(xmaxmem, args);\n'
    edit(tree, init, anchor, anchor + '\tsweet_early_mark(15, "arm_vm_init returned");\n')
    anchor = '\tconst unsigned int serial_exists = serial_init();\n'
    edit(tree, init, anchor, '\tsweet_early_mark(16, "calling serial_init");\n' + anchor +
         '\tsweet_early_mark(19, "serial_init returned");\n')
    anchor = '\tkprintf("kprintf initialized\\n");\n'
    edit(tree, init, anchor, anchor + '\tsweet_early_mark(20, "kprintf startup complete");\n'
         '\tif (serial_exists) {\n\t\tsweet_early_disable();\n\t}\n')
    edit(tree, exports, '\tproc_reg.h \\\n\tasm.h', '\tproc_reg.h \\\n\tsweet_early.h \\\n\tasm.h')
    edit(tree, serial, '#include <arm64/proc_reg.h>\n',
         '#include <arm64/proc_reg.h>\n#include <arm64/sweet_early.h>\n')
    anchor = '\tfbcon_base = (volatile uint32_t *)ml_io_map_wcomb(reg[0], reg[1]);\n'
    edit(tree, serial, anchor, '\tsweet_early_mark(17, "fbcon config read; mapping");\n' + anchor +
         '\tsweet_early_mark(18, "fbcon mapping returned");\n')
    apply(tree, REPO / 'xnu' / 'patches', '0100')

    # Darwin 24 allocates its bootstrap tables dynamically. Use the existing
    # identity-mapped L2 table for the 32 MiB block that contains the panel.
    edit(tree, start,
         '\t * SWEET uses 16K pages and all bring-up RAM is below 4GB, so the first\n'
         '\t * V=P L2 page is bootstrap_pagetables + 2*PGBYTES.\n',
         '\t * Read the L1 descriptor for the existing V=P L2 page.\n')
    edit(tree, start, '\tadd\t\tx13, x25, #(2 * PGBYTES)\n',
         '\tlsr\t\tx13, x10, #ARM_TT_L1_SHIFT\n'
         '\tldr\t\tx13, [x25, x13, lsl #TTE_SHIFT]\n'
         '\tand\t\tx13, x13, #ARM_TTE_TABLE_MASK\n')


def stage_storage(tree, source):
    bsd_files = 'bsd/conf/files'
    bsd_init = 'iokit/bsddev/IOKitBSDInit.cpp'
    driver = 'bsd/dev/sweet_ufs.c'
    board = REPO / 'xnu' / 'patches'
    hunks = apply(tree, source, '0028', {bsd_files: (0,), bsd_init: (0,)})
    register, = hunks[bsd_files]
    select_root, = hunks[bsd_init]
    anchor = 'bsd/dev/mem.c'
    edit(tree, bsd_files, anchor, additions(register) + anchor)
    anchor = '//\n//\tNow check if we are trying to root on a memory device'
    edit(tree, bsd_init, anchor, additions(select_root) + anchor)
    edit(tree, driver, '#include <vm/vm_kern.h>\n',
         '#include <vm/vm_kern_xnu.h>\n')
    # Preserve the reference's checked, opt-in writes and 64-bit DMA.
    apply(tree, source, '0030')
    # The donor builder makes a clean journaled HFS+ image.
    vfs = 'bsd/vfs/vfs_subr.c'
    root, = apply(tree, source, '0031', {vfs: (0,)}, exclude='bsd/sweet_hfs/core/hfs_vfsutils.c')[vfs]
    anchor = '#include <sys/param.h>\n'
    edit(tree, vfs, anchor, anchor + '#include <pexpert/pexpert.h>\n')
    anchor = '\t\tmp = vfs_rootmountalloc_internal(vfsp, "root_device");\n\t\tmp->mnt_devvp = rootvp;\n'
    edit(tree, vfs, anchor, anchor + additions(root))
    apply(tree, source, '0034')

    # The upstream OSM driver runs when UFS root startup completes. Its iOS
    # 16 patch assumes the logger and HID start hooks have been applied first.
    apply(tree, board, '0106', {bsd_files: (0,), driver: (0, 1)})
    edit(tree, bsd_files, 'bsd/dev/sweet_ufs.c',
         'bsd/dev/blueline_cpufreq.c\t\tstandard\nbsd/dev/sweet_ufs.c')
    edit(tree, driver, '#define REG_CAP',
         'extern void blueline_cpufreq_init(void);\n\n#define REG_CAP')
    anchor = '\t    su.writable ? "read-write" : "read-only", su.dma_pa);\n'
    edit(tree, driver, anchor, anchor + '\tblueline_cpufreq_init();\n')

    idle = f'{ARM}/cpu.c'
    patch, = board.glob('0112-*.patch')
    # Darwin 24 renamed the preceding CPU-counter guard; keep the original
    # SDM845 coherent idle change at the platform_cache_idle_enter call.
    text = patch.read_text(encoding='utf-8')
    change = text[text.index('@@ -'):].split('\n-- \n', 1)[0]
    anchor = '#if !defined(APPLE_ARM64_ARCH_FAMILY)\n\t\tplatform_cache_idle_enter();'
    edit(tree, idle, anchor, additions(change) + '\t\tplatform_cache_idle_enter();')


def stage_hfs(tree, source, hfs, target_header):
    require_pin(hfs, HFS)
    master = 'config/MASTER.arm64.sweet'
    files = 'bsd/conf/files'
    template = 'bsd/conf/Makefile.template'
    bsd_init = 'bsd/kern/bsd_init.c'
    hunks = apply(tree, source, '0026',
                  {master: (0,), files: (0,), template: (0,), bsd_init: (0,)},
                  exclude='bsd/miscfs/mockfs/mockfs_vfsops.c')
    edit(tree, master, 'devfs fdesc fifo fs_compression', 'devfs fdesc fifo sweet_hfs fs_compression')
    file_list, = hunks[files]
    anchor = 'bsd/kern/kern_csr.c'
    edit(tree, files, anchor, additions(file_list).replace('hfs-627.100.6', 'hfs-683.120.3') + anchor)
    options, = hunks[template]
    anchor = 'include $(MakeInc_def)\n'
    edit(tree, template, anchor,
         anchor + 'ifeq ($(CURRENT_MACHINE_CONFIG),SWEET)\n' + additions(options) + 'endif\n')
    registration, = hunks[bsd_init]
    anchor = '\tvfsinit();\n'
    edit(tree, bsd_init, anchor, anchor + additions(registration))

    # Use the HFS release paired with Darwin 24. The built-in adapter is the
    # same kext registration path used by ios-sweet's 0026 integration.
    target = tree / 'bsd' / 'sweet_hfs'
    for dirname in ('core', 'hfs_encodings'):
        shutil.copytree(hfs / dirname, target / dirname)
    shutil.copy2(hfs / 'APPLE_LICENSE', target)
    shutil.copy2(target_header, target / 'TargetConditionals.h')
    header = 'bsd/sweet_hfs/core/hfs_iokit.h'
    edit(tree, header, '#include <AppleKeyStore/AppleKeyStoreFSServices.h>\n',
         '#if CONFIG_PROTECT\n#include <AppleKeyStore/AppleKeyStoreFSServices.h>\n#endif\n')
    edit(tree, header, 'int hfs_unwrap_key(', '#if CONFIG_PROTECT\nint hfs_unwrap_key(')
    edit(tree, header, '\n__END_DECLS', '\n#endif /* CONFIG_PROTECT */\n\n__END_DECLS')

    # HFS derives volume UUIDs with MD5. Reuse the iOS 16 metadata digest
    # implementation for builds where the Apple corecrypto kext is absent.
    subprocess.run(['bash', str(source / '0020-stage-bearssl.sh')],
                   cwd=tree, env={**os.environ, 'MACHINE_CONFIG': 'SWEET'}, check=True)
    files = 'libkern/conf/files'
    template = 'libkern/conf/Makefile.template'
    hunks = apply(tree, source, '0027', {files: (0,), template: (0,)})
    file_list, = hunks[files]
    anchor = 'libkern/crypto/corecrypto_md5.c'
    edit(tree, files, anchor, additions(file_list) + anchor)
    options, = hunks[template]
    anchor = 'include $(MakeInc_def)\n'
    edit(tree, template, anchor, anchor + 'ifeq ($(CURRENT_MACHINE_CONFIG),SWEET)\n'
         'SWEET_AES_ROOT = $(SRCROOT)/libkern/crypto/sweet_bearssl\n'
         'SWEET_AES_INC = -I$(SWEET_AES_ROOT)/inc -I$(SWEET_AES_ROOT)/src\n'
         + additions(options) + 'endif\n')


def stage_display_and_input(tree, source):
    catalog = 'iokit/KernelConfigTables.cpp'
    framebuffer = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    board = REPO / 'xnu' / 'patches'
    for number in ('0046', '0058'):
        # Relocate the original built-in service registrations, retaining the
        # upstream IOSurface, display and HID service implementations.
        hunks = apply(tree, source, number, {FILES: (0,), catalog: (0,)})
        anchor = '# tightbeamc generated'
        edit(tree, FILES, anchor, additions(hunks[FILES][0]) + '\n' + anchor)
        anchor = "#endif\n    \"   {\"\n    \"     'IOClass'         = IOPanicPlatform;\""
        edit(tree, catalog, anchor, additions(hunks[catalog][0]) + anchor)
        if number == '0046':
            # Retain the framebuffer counter used by 0056. The remainder of
            # the process-sampler patch is independent of display timing.
            apply(tree, source, '0054', only=framebuffer)
            apply(tree, source, '0056')

    apply(tree, source, '0061')
    apply(tree, board, '0102')
    bsd_files = 'bsd/conf/files'
    driver = 'bsd/dev/sweet_ufs.c'
    for number, device in (('0104', 'keys'), ('0105', 'touch')):
        apply(tree, board, number, {bsd_files: (0,), driver: (0, 1)})
        edit(tree, bsd_files, 'bsd/dev/sweet_ufs.c',
             f'bsd/dev/blueline_{device}.c\t\tstandard\nbsd/dev/sweet_ufs.c')
        edit(tree, driver, '#define REG_CAP',
             f'extern void blueline_{device}_init(void);\n\n#define REG_CAP')
    anchor = '\tblueline_cpufreq_init();\n'
    edit(tree, driver, anchor, anchor + '\tblueline_keys_init();\n\tblueline_touch_init();\n')
    # Keep PMIC volume input, FTM5 initialization, panel fitting, edge
    # gestures and interrupt delivery together as in the iOS 16 port.
    for number in ('0109', '0113', '0114', '0115', '0118', '0121'):
        apply(tree, board, number)


def stage_display_console(tree, source):
    driver = 'bsd/dev/sweet_ufs.c'
    console = 'osfmk/console/serial_console.c'
    hunks = apply(tree, source, '0047', {driver: (0, 1), console: (0,)})
    declarations, log = hunks[driver]
    header, declarations = additions(declarations).split('\n', 1)
    anchor = '#include <libkern/libkern.h>\n'
    edit(tree, driver, anchor, anchor + header + '\n')
    anchor = 'extern void blueline_cpufreq_init(void);\n'
    edit(tree, driver, anchor, declarations + '\n' + anchor)
    start, log = additions(log).split('\n', 1)
    anchor = '\tblueline_cpufreq_init();\n'
    edit(tree, driver, anchor, start + '\n' + anchor)
    anchor = '/* Root device for rd=ufsroot0 (IOFindBSDRoot). */'
    edit(tree, driver, anchor, log + anchor)

    anchor = '_cnputs(char *c, int size, bool poll)\n{\n'
    edit(tree, console, anchor, anchor + '#if defined(ARM64_BOARD_CONFIG_SWEET)\n'
         '\tsweet_log_append(c, size);\n#endif\n\n')
    anchor = 'static inline void\n_cnputs(char *c, int size, bool poll)'
    edit(tree, console, anchor, '#if defined(ARM64_BOARD_CONFIG_SWEET)\n'
         'extern void sweet_log_append(const char *c, int size);\n#endif\n\n' + anchor)

    mute = apply(tree, source, '0067', {console: (0, 1)})
    declaration, check = mute[console]
    anchor = 'extern void sweet_log_append(const char *c, int size);\n'
    edit(tree, console, anchor, anchor + additions(declaration))
    anchor = '\tsweet_log_append(c, size);\n'
    edit(tree, console, anchor, anchor + additions(check))

    # Keep the matched acquire/release paths when IOKit starts without its
    # macOS daemon. The framebuffer publishes the upstream accelerator stub.
    board = REPO / 'xnu' / 'patches'
    service = 'iokit/Kernel/IOService.cpp'
    start_iokit = 'iokit/Kernel/IOStartIOKit.cpp'
    apply(tree, board, '0107', {service: (0,), start_iokit: (0,)})
    anchor = '\tstartDeferredMatches();\n\tgetServiceRoot()->adjustBusy(-1);\n'
    edit(tree, service, anchor, '\tstartDeferredMatches();\n'
         '#if !defined(ARM64_BOARD_CONFIG_SWEET)\n\tgetServiceRoot()->adjustBusy(-1);\n#endif\n')
    anchor = '#if !NO_KEXTD\n\tif (OSKext::iokitDaemonAvailable()) {'
    edit(tree, start_iokit, anchor,
         '#if !NO_KEXTD && !defined(ARM64_BOARD_CONFIG_SWEET)\n'
         '\tif (OSKext::iokitDaemonAvailable()) {')


def stage_adreno(tree):
    board = REPO / 'xnu' / 'patches'
    bsd_files = 'bsd/conf/files'
    ufs = 'bsd/dev/sweet_ufs.c'
    catalog_anchor = '# tightbeamc generated'
    dpu = 'iokit/Kernel/arm/BlueDPU.cpp'
    fb = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    platform = 'iokit/Kernel/IOPlatformExpert.cpp'

    apply(tree, board, '0123')
    apply(tree, board, '0125', {bsd_files: (0,), ufs: (0, 1)})
    edit(tree, bsd_files, 'bsd/dev/sweet_ufs.c',
         'bsd/dev/blueline_gpu.c\t\tstandard\nbsd/dev/sweet_ufs.c')
    anchor = 'extern void blueline_touch_init(void);\n'
    edit(tree, ufs, anchor, anchor + 'extern void blueline_gpu_probe(void);\n')
    anchor = '\tblueline_touch_init();\n'
    edit(tree, ufs, anchor, anchor + '\tblueline_gpu_probe();\n')
    for number in ('0126', '0128', '0136', '0137', '0138'):
        apply(tree, board, number)

    hunks = apply(tree, board, '0140', {FILES: (0,)})
    edit(tree, FILES, catalog_anchor, additions(hunks[FILES][0]) + '\n' + catalog_anchor)
    apply(tree, board, '0144')
    hunks = apply(tree, board, '0145', {platform: (1,)})
    anchor = '#endif // defined(__arm64__)\n}\n\nint\nPEHaltRestartInternal'
    edit(tree, platform, anchor, anchor.replace('\n}', '\n' + additions(hunks[platform][0]) + '}'))
    hunks = apply(tree, board, '0147', {FILES: (0,)})
    edit(tree, FILES, catalog_anchor, additions(hunks[FILES][0]) + '\n' + catalog_anchor)
    apply(tree, board, '0151')
    hunks = apply(tree, board, '0153', {FILES: (0,), bsd_files: (0,)})
    edit(tree, FILES, catalog_anchor, additions(hunks[FILES][0]) + '\n' + catalog_anchor)
    edit(tree, bsd_files, 'bsd/dev/sweet_ufs.c', additions(hunks[bsd_files][0]) + 'bsd/dev/sweet_ufs.c')
    apply(tree, board, '0154')
    # Match the carve-out below the shared device tree's DRAM base.
    apply(tree, board, '0248', only='bsd/dev/blueline_gpu_mem.c')

    # Keep submit/latch synchronization and the IOSurface hold together.
    # The original declaration blocks also list a screenshot helper.
    hunks = apply(tree, board, '0157', {dpu: (0,)})
    anchor = 'extern "C" int blue_dpu_scanout(void);\n'
    edit(tree, dpu, anchor, anchor + additions(hunks[dpu][0]))
    hunks = apply(tree, board, '0158', {dpu: (0,)})
    anchor = 'extern "C" uint32_t blue_dpu_flip_settle(void);\n'
    edit(tree, dpu, anchor, anchor + additions(hunks[dpu][0]))
    hunks = apply(tree, board, '0159', {fb: (5,)})
    anchor = '\tcase kSweetFBSwapWait:\n\tdefault:\n'
    edit(tree, fb, anchor,
         '\tcase kSweetFBSwapWait:\n' + additions(hunks[fb][0]) + '\t\tbreak;\n\tdefault:\n')
    for number in ('0160', '0162', '0169'):
        apply(tree, board, number)
    # Keep the DPU source crop and touch coordinate transforms paired.
    apply(tree, board, '0178', {dpu: (4, 5)}, exclude=ufs)
    for number in ('0184', '0189'):
        apply(tree, board, number)
    # Keep the GPU clock worker and its touch and key wakeups together.
    hid = 'iokit/Kernel/arm/hid/SweetHID.cpp'
    hunks = apply(tree, board, '0198', {hid: (2,)}, exclude='pexpert/gen/bootargs.c')
    anchor = '\tif (gSweetButtons && key >= 0 && key < (int)(sizeof(usages) / sizeof(usages[0]))) {\n'
    edit(tree, hid, anchor, additions(hunks[hid][0]) + anchor)
    # Darwin 24 keeps the in-kernel kmem API in vm_kern_xnu.h.
    for driver in ('blueline_gpu.c', 'blueline_gpu_mem.c'):
        edit(tree, f'bsd/dev/{driver}', '#include <vm/vm_kern.h>\n',
             '#include <vm/vm_kern_xnu.h>\n')


def stage_backlight(tree):
    board = REPO / 'xnu' / 'patches'
    fb = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    apply(tree, board, '0150', only='iokit/Kernel/arm/BlueBacklight.cpp')
    hunks = apply(tree, board, '0150', {fb: (2, 5)}, only=fb)
    anchor = '\tpowerStart();\n'
    edit(tree, fb, anchor, anchor + additions(hunks[fb][0]))
    anchor = '\tdefault:\n\t\tbreak;\n\t}\n\n\tfor (uint32_t i = 0; i < args->scalarOutputCount; i++)'
    edit(tree, fb, anchor,
         anchor.replace('\tdefault:\n', '\tdefault:\n\t\tblue_bl_iomfb(selector, args, out, &outCount);\n'))
    anchor = '# tightbeamc generated'
    edit(tree, FILES, anchor,
         'iokit/Kernel/arm/BlueBacklight.cpp                              optional iokitcpp\n\n' + anchor)
    for number in ('0170', '0179', '0260', '0261', '0262'):
        apply(tree, board, number)


def stage_display_timing(tree):
    board = REPO / 'xnu' / 'patches'
    fb = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    apply(tree, board, '0218')
    hunks = apply(tree, board, '0219', {fb: (1,)})
    anchor = 'AppleCLCD::showSwap(const uint8_t *rec)\n{\n\tif (!fFlip || !swapFlip(rec)) {\n'
    edit(tree, fb, anchor,
         'AppleCLCD::showSwap(const uint8_t *rec)\n{\n'
         '\tbool flipped = fFlip && swapFlip(rec);\n' + additions(hunks[fb][0]) +
         '\tif (!flipped) {\n')
    for number in ('0220', '0221', '0222', '0223'):
        apply(tree, board, number)


def stage_display_layers(tree):
    board = REPO / 'xnu' / 'patches'
    fb = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    dpu = 'iokit/Kernel/arm/BlueDPU.cpp'
    for number in ('0224', '0225'):
        apply(tree, board, number)
    hunks = apply(tree, board, '0226', {fb: (0,)})
    anchor = 'extern "C" int blue_dpu_unflip(const char *why);\n'
    edit(tree, fb, anchor, anchor + additions(hunks[fb][0]))
    # Keep the on-screen guard with layer presentation. The snapshot
    # consumer has a separate UFS capture path.
    apply(tree, board, '0227', only=fb)
    apply(tree, board, '0228')

    # Wait for the specific surfaces replaced by this flip.
    hunks = apply(tree, board, '0229', {dpu: (0, 2)})
    edit(tree, dpu, 'extern "C" uint32_t blue_dpu_flip_settle(void);\n', additions(hunks[dpu][0]))
    anchor = '\tbd_flip_pa = 0;\n'
    edit(tree, dpu, anchor, anchor + additions(hunks[dpu][1]))
    hunks = apply(tree, board, '0230', {fb: (0, 1)})
    anchor = 'extern "C" void blue_dpu_stat(int kind, uint64_t dt);\n'
    edit(tree, fb, anchor, anchor + additions(hunks[fb][0]))
    anchor = "\tblue_trace(flipped ? 'F' : 'K', get32(rec, 0x50), 0);\n"
    edit(tree, fb, anchor, anchor + additions(hunks[fb][1]))
    apply(tree, board, '0234')


def stage_display_swap_abi(tree):
    fb = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    # 22H390 sends 0x514 bytes to selector 5. The swap ID, surface IDs,
    # both rectangle arrays and the enabled mask moved together by 0x48.
    # Normalize that range before the upstream CPU and DPU paths read it.
    edit(tree, fb,
         '\t\tif (args->structureInputDescriptor != NULL ||\n'
         '\t\t    args->structureInputSize < SWEET_FB_SWAP_REC_SIZE) {\n'
         '\t\t\tret = kIOReturnBadArgument;\n'
         '\t\t\tbreak;\n'
         '\t\t}\n'
         '\t\tmemcpy(rec, args->structureInput, sizeof(rec));\n',
         '\t\tconst uint8_t *input = (const uint8_t *)args->structureInput;\n'
         '\t\tif (args->structureInputDescriptor != NULL || input == NULL) {\n'
         '\t\t\tret = kIOReturnBadArgument;\n'
         '\t\t\tbreak;\n'
         '\t\t}\n'
         '\t\tif (args->structureInputSize == 0x514) {\n'
         '\t\t\tbzero(rec, sizeof(rec));\n'
         '\t\t\tmemcpy(rec + 0x50, input + 0x98, 0x108 - 0x50);\n'
         '\t\t} else if (args->structureInputSize == sizeof(rec)) {\n'
         '\t\t\tmemcpy(rec, input, sizeof(rec));\n'
         '\t\t} else {\n'
         '\t\t\tret = kIOReturnBadArgument;\n'
         '\t\t\tbreak;\n'
         '\t\t}\n')


def stage_surface_abi(tree):
    board = REPO / 'xnu' / 'patches'
    surface = 'iokit/Kernel/arm/SweetSurface.cpp'
    # 22H390 retains traps 0/1 for use counts and sends 4 then 5 on release.
    for number in ('0182', '0252', '0263'):
        apply(tree, board, number)

    # Keep upstream's plane-spacing fix with the row calculation used here.
    hunks = apply(tree, board, '0994', {surface: (0,)})
    anchor = '/* Geometry from the creation properties (IOSurface.h keys). */'
    edit(tree, surface, anchor, additions(hunks[surface][0]) + anchor)
    edit(tree, surface,
         '\t\t\tp->offset = sweet_dict_u32(pd, "IOSurfacePlaneOffset", (uint32_t)next);\n'
         '\t\t\tp->size = sweet_dict_u32(pd, "IOSurfacePlaneSize",\n'
         '\t\t\t    p->bytesPerRow * sweet_div_up(p->height, p->elementHeight));',
         '''\t\t\tuint64_t min_row = (uint64_t)sweet_div_up(p->width, p->elementWidth) * p->bytesPerElement;
\t\t\tuint64_t need = (uint64_t)p->bytesPerRow * sweet_div_up(p->height, p->elementHeight);
\t\t\tif (p->bytesPerRow < min_row || need > SWEET_SURFACE_MAX_ALLOC || next > SWEET_SURFACE_MAX_ALLOC) {
\t\t\t\treturn kIOReturnBadArgument;
\t\t\t}
\t\t\tp->offset = sweet_dict_u32(pd, "IOSurfacePlaneOffset", (uint32_t)next);
\t\t\tp->size = sweet_dict_u32(pd, "IOSurfacePlaneSize", (uint32_t)need);''')
    edit(tree, surface,
         '\t\t\t\tuint64_t need = (uint64_t)p->bytesPerRow * sweet_div_up(p->height, p->elementHeight);\n', '')
    edit(tree, surface, '\t\t\tnext = round_page((uint64_t)p->offset + p->size);',
         '''\t\t\tuint64_t plane_end = (uint64_t)p->offset + p->size;
\t\t\tif (plane_end > SWEET_SURFACE_MAX_ALLOC) {
\t\t\t\treturn kIOReturnBadArgument;
\t\t\t}
\t\t\tnext = round_page(plane_end);''')

    # IOSurfaceClient copies 22H390's lock result to client + 0x70.
    edit(tree, surface, 'IOSurface.framework (iOS 16.7)', 'IOSurface.framework (iPadOS 18.7.12)')
    edit(tree, surface, 'struct out = lock result (0xa68)', 'struct out = lock result (0xc68)')
    edit(tree, surface, '#define SWEET_SURFACE_RESULT_SIZE       0xa68',
         '#define SWEET_SURFACE_RESULT_SIZE       0xc68\n'
         '#define SWEET_SURFACE_PLANE_START       0x88\n'
         '#define SWEET_SURFACE_PLANE_STRIDE      0x98\n'
         'static_assert(SWEET_SURFACE_PLANE_START + SWEET_SURFACE_MAX_PLANES *\n'
         '    SWEET_SURFACE_PLANE_STRIDE == SWEET_SURFACE_RESULT_SIZE, "IOSurface lock result size");')
    path = tree / surface
    text = path.read_text(encoding='utf-8', errors='surrogateescape')
    start = text.index('\tput32(out, 0x1c, s->allocSize);\n')
    stop = text.index('\n}\n\nstatic IOReturn\nsweet_struct_out', start)
    edit(tree, surface, text[start:stop], '''\tput64(out, 0x20, s->allocSize);
\tput64(out, 0x28, s->width);
\tput64(out, 0x30, s->height);
\tput64(out, 0x38, s->bytesPerRow);
\tput64(out, 0x40, s->offset);
\tput32(out, 0x48, s->pixelFormat);
\tput32(out, 0x58, s->planeCount);
\tmemcpy(out + 0x60, &s->bytesPerElement, 2);
\tout[0x62] = s->elementWidth;
\tout[0x63] = s->elementHeight;
\tput32(out, 0x64, s->cacheMode);
\tput32(out, 0x70, s->parentID);
\tput32(out, 0x74, 1);
\tfor (uint32_t i = 0; i < s->planeCount; i++) {
\t\tuint8_t *p = out + SWEET_SURFACE_PLANE_START + i * SWEET_SURFACE_PLANE_STRIDE;
\t\tconst struct sweet_surface_plane *pl = &s->planes[i];
\t\tput64(p, 0x00, pl->width);
\t\tput64(p, 0x08, pl->height);
\t\tput64(p, 0x18, pl->offset);
\t\tput64(p, 0x20, pl->bytesPerRow);
\t\tput64(p, 0x28, pl->size);
\t\tmemcpy(p + 0x30, &pl->bytesPerElement, 2);
\t\tp[0x32] = pl->elementWidth;
\t\tp[0x33] = pl->elementHeight;
\t}''')
    edit(tree, surface, "/* IOSurface.framework's lock result (copied to IOSurfaceClient + 0x68). */",
         "/* 22H390 IOSurface.framework's lock result (copied to IOSurfaceClient + 0x70). */")
    # The client checks the limits version before using this connection.
    edit(tree, surface, 'limits: struct out 0x18, u16 at +0x16', 'limits: struct out 0x28, u16 at +0x22')
    edit(tree, surface, '+8 / +0xc / +0x10 maximum', '+8 / +0x10 / +0x18 maximum')
    edit(tree, surface, '\t\tuint8_t limits[0x18] = { 0 };', '\t\tuint8_t limits[0x28] = { 0 };')
    edit(tree, surface,
         '\t\tput32(limits, 0x8, SWEET_SURFACE_MAX_DIM * 16);\n'
         '\t\tput32(limits, 0xc, SWEET_SURFACE_MAX_DIM);\n'
         '\t\tput32(limits, 0x10, SWEET_SURFACE_MAX_DIM);\n'
         '\t\tlimits[0x16] = 1;',
         '\t\tput64(limits, 0x08, SWEET_SURFACE_MAX_DIM * 16);\n'
         '\t\tput64(limits, 0x10, SWEET_SURFACE_MAX_DIM);\n'
         '\t\tput64(limits, 0x18, SWEET_SURFACE_MAX_DIM);\n'
         '\t\tlimits[0x22] = 1;')


def stage_power_sensors(tree):
    board = REPO / 'xnu' / 'patches'
    catalog = 'iokit/KernelConfigTables.cpp'
    keys = 'bsd/dev/blueline_keys.c'
    platform = 'iokit/Kernel/arm/SweetPlatformExpert.cpp'
    thermal = 'iokit/Kernel/arm/hid/BlueThermal.cpp'
    catalog_anchor = "#endif\n    \"   {\"\n    \"     'IOClass'         = IOPanicPlatform;\""
    files_anchor = '# tightbeamc generated'

    hunks = apply(tree, board, '0119', {catalog: (0,), FILES: (0,)})
    edit(tree, catalog, catalog_anchor, additions(hunks[catalog][0]) + catalog_anchor)
    edit(tree, FILES, files_anchor, additions(hunks[FILES][0]) + '\n' + files_anchor)
    # Carry the PMIC bus, RTC and both fuel-gauge paths together.
    apply(tree, board, '0120')
    apply(tree, board, '0127', only=keys)
    hunks = apply(tree, board, '0129', {platform: (1,)})
    decls, rtc = additions(hunks[platform][0]).split('#endif\n', 1)
    anchor = '\tconst char *excludeList(void) APPLE_KEXT_OVERRIDE;\n'
    edit(tree, platform, anchor, anchor + decls + '#endif\n')
    anchor = 'bool\nSweetPlatformExpert::start(IOService *provider)\n'
    edit(tree, platform, anchor, rtc + anchor)
    for number in ('0130', '0141'):
        apply(tree, board, number)
    for number in ('0197', '0213'):
        apply(tree, board, number, only=keys)
    hunks = apply(tree, board, '0235', {catalog: (0,), FILES: (0,)})
    edit(tree, catalog, catalog_anchor, additions(hunks[catalog][0]) + catalog_anchor)
    edit(tree, FILES, files_anchor, additions(hunks[FILES][0]) + '\n' + files_anchor)
    apply(tree, board, '0237')
    # The shared SPMI observer reads at most four bytes at a time.
    anchor = 'blueline_spmi_read_sid(0, BLUE_ADC + BLUE_ADC_DIG_PARAM, b, 5)'
    edit(tree, thermal, anchor, 'blueline_spmi_read_sid(0, BLUE_ADC + BLUE_ADC_DIG_PARAM, b, 4) ||\n'
         '\t    blueline_spmi_read_sid(0, BLUE_ADC + BLUE_ADC_DIG_PARAM + 4, b + 4, 1)')
    apply(tree, board, '0239', only=thermal)
    apply(tree, board, '0245')


def stage_wifi(tree):
    board = REPO / 'xnu' / 'patches'
    bsd_files = 'bsd/conf/files'
    ufs = 'bsd/dev/sweet_ufs.c'
    apply(tree, board, '0134', {bsd_files: (0,), ufs: (0, 1)})
    anchor = 'extern void blueline_gpu_probe(void);\n'
    edit(tree, ufs, anchor, anchor + 'extern void blueline_wifi_probe(void);\n')
    anchor = '\tblueline_gpu_probe();\n'
    edit(tree, ufs, anchor, anchor + '\tblueline_wifi_probe();\n')
    # The SCM transport is shared with LMh. Apply the radio and transport
    # parts here, where the physical modem firmware reads start from UFS.
    apply(tree, board, '0143', {bsd_files: (0,)}, exclude='bsd/dev/blueline_cpufreq.c')
    edit(tree, 'bsd/dev/blueline_scm.c', '#include <vm/vm_kern.h>\n',
         '#include <vm/vm_kern_xnu.h>\n')
    edit(tree, bsd_files, ufs,
         'bsd/dev/blueline_wifi.c\t\tstandard\nbsd/dev/blueline_scm.c\t\tstandard\n' + ufs)
    for number in ('0149', '0165', '0166', '0167', '0168', '0172'):
        apply(tree, board, number)
    # Link the radio, BSD en0 and the original Apple80211 IOService bridge.
    hunks = apply(tree, board, '0173', {bsd_files: (0,), FILES: (0,)})
    edit(tree, bsd_files, ufs, additions(hunks[bsd_files][0]) + ufs)
    anchor = '# tightbeamc generated'
    edit(tree, FILES, anchor, additions(hunks[FILES][0]) + '\n' + anchor)
    apply(tree, board, '0183')
    apply(tree, board, '0248', only='bsd/dev/blueline_wifi.c')
    apple80211 = 'bsd/dev/redwood_apple80211.c'
    edit(tree, apple80211, '/* SCAN_RESULT (11) and CURRENT_NETWORK (103): 1164 bytes */',
         '/* SCAN_RESULT (11) and CURRENT_NETWORK (103): 0x8d8 bytes on 22H390. */')
    edit(tree, apple80211, '\tuint8_t elements[1024];\n',
         '\tuint8_t elements[2048];\n'
         '\tuint8_t reserved[0x8d0 - 0x88c];\n'
         '\tuint64_t timestamp; /* unavailable; age_ms reports the measured age */\n')
    edit(tree, apple80211, 'sizeof(struct apple80211_scan_result) == 1164 &&',
         'sizeof(struct apple80211_scan_result) == 0x8d8 &&\n'
         '    offsetof(struct apple80211_scan_result, timestamp) == 0x8d0 &&')
    edit(tree, apple80211, '"a scan\'s result as iOS 16.5 has it"',
         '"a scan\'s result as iPadOS 18.7.12 has it"')
    edit(tree, apple80211, '\tunsigned room = sizeof(result->elements);',
         '\tbool extended = request->req_len >= sizeof(*result);\n'
         '\tunsigned room = extended ? sizeof(result->elements) : 1024;\n'
         '\tsize_t length = extended ? sizeof(*result) : offsetof(struct apple80211_scan_result, elements) + room;')
    edit(tree, apple80211, 'if (request->req_len >= sizeof(*result) && copyin',
         'if (request->req_len >= length && copyin')
    edit(tree, apple80211, 'error = give(request, result, sizeof(*result));',
         'error = give(request, result, length);')
    wifi = 'bsd/dev/blueline_wifi.c'
    apply(tree, board, '0241')
    decl, new_server, dispatch = apply(tree, board, '0266', {wifi: (0, 1, 3)})[wifi]
    # The GNSS client uses the existing QRTR transport. Place its hooks apart
    # from the iOS 16 baseband and DIAG hooks, which SWEET does not stage here.
    anchor = 'static void qrtr_rx(const uint8_t *d, uint32_t n);\n'
    edit(tree, wifi, anchor, anchor + additions(decl))
    anchor = '\t\tbreak;\n\tcase Q_DEL_SERVER:\n'
    edit(tree, wifi, anchor, additions(new_server) + anchor)
    anchor = '\t\treturn;\n\t}\n\tif (!qmi_parse(d, n, &m) || m.type != QMI_REQUEST) {'
    edit(tree, wifi, anchor, additions(dispatch) + anchor)
    dispatch, poll = apply(tree, board, '0268', {wifi: (5, 6)})[wifi]
    # 0268 closes the LOC branch and borrows its original return for DMS.
    edit(tree, wifi, anchor, additions(dispatch) + anchor)
    anchor = '\t\tif (gl.up) {\n\t\t\tlink_poll();\n'
    edit(tree, wifi, anchor, anchor + additions(poll))
    # Only the DMS endpoint selected by the opt-in can change modem state.
    edit(tree, wifi, '\t\tgnss_dms_data(d, n);\n',
         '\t\tif (gn.dms_seen && h->src_node == gn.dms_node && h->src_port == gn.dms_port) {\n'
         '\t\t\tgnss_dms_data(d, n);\n'
         '\t\t}\n')
    # The earlier WLAN patch already defines this QMI message type.
    anchor = '#define LOC_STOP\t\t0x23u\n'
    edit(tree, wifi, anchor + '#define QMI_INDICATION\t\t4\n', anchor)


def stage_cpu_scaling(tree):
    board = REPO / 'xnu' / 'patches'
    recount = 'osfmk/kern/recount.c'
    hid = 'iokit/Kernel/arm/hid/SweetHID.cpp'
    apply(tree, board, '0139')
    apply(tree, board, '0143', only='bsd/dev/blueline_cpufreq.c')
    hunks = apply(tree, board, '0200', {recount: (0,), hid: (2,)})
    # Darwin 24 has an interrupt-duration accessor after the idle-time code.
    anchor = 'uint64_t\nrecount_current_processor_interrupt_duration_mach(void)\n'
    edit(tree, recount, anchor, additions(hunks[recount][0]) + anchor)
    # Keep the upstream key boost beside the GPU boost on the real HID path.
    anchor = '\tblue_gpu_core_input();\t/* 0198 */\n\tif (gSweetButtons'
    edit(tree, hid, anchor, '\tblue_gpu_core_input();\t/* 0198 */\n' +
         additions(hunks[hid][0]) + '\tif (gSweetButtons')


def stage_smp_fault_recovery(tree):
    board = REPO / 'xnu' / 'patches'
    sleh = f'{ARM}/sleh.c'
    implementation, call = apply(tree, board, '0117', {sleh: (0, 1)})[sleh]
    implementation = additions(implementation).replace('uint32_t esr,', 'uint64_t esr,')
    implementation = implementation.replace('esr %#x fsc', 'esr %#llx fsc')
    implementation = implementation.replace(
        '#if defined(SWEET)\n',
        '#if defined(SWEET) && (DEVELOPMENT || DEBUG)\n'
        'TUNABLE(bool, sweet_fault_loop_enabled, "sdm845-fault-loop", false);\n\n',
    )
    anchor = 'static void\nhandle_user_abort(arm_saved_state_t *state, uint64_t esr,'
    edit(tree, sleh, anchor, implementation + anchor)
    # Only retry the successfully serviced translation/write fault seen upstream.
    call = additions(call).replace('defined(SWEET)', 'defined(SWEET) && (DEVELOPMENT || DEBUG)')
    call = call.replace(
        '\t\tsweet_fault_loop_check(thread, esr, fault_addr, fault_code, result);',
        '\t\tif (sweet_fault_loop_enabled && result == KERN_SUCCESS &&\n'
        '\t\t    (fault_type & VM_PROT_WRITE) && is_translation_fault(fault_code)) {\n'
        '\t\t\tsweet_fault_loop_check(thread, esr, vm_fault_addr, fault_code, result);\n'
        '\t\t}',
    )
    anchor = '\t\tif (result == KERN_SUCCESS || result == KERN_ABORTED) {\n'
    edit(tree, sleh, anchor, call + anchor)


def stage_cpu_idle(tree):
    board = REPO / 'xnu' / 'patches'
    ufs = 'bsd/dev/sweet_ufs.c'
    init = 'osfmk/arm/arm_init.c'
    cpu = f'{ARM}/cpu.c'
    hunks = apply(tree, board, '0210', {ufs: (0, 1), init: (0,), cpu: (0,)})
    anchor = 'extern void blueline_cpufreq_init(void);\n'
    edit(tree, ufs, anchor, anchor + additions(hunks[ufs][0]))
    anchor = '\tblueline_cpufreq_init();\n'
    edit(tree, ufs, anchor, anchor + additions(hunks[ufs][1]))
    anchor = '\tfiq_context_init(FALSE);\n\n\tcpu_idle_exit(TRUE);'
    edit(tree, init, anchor, '\tfiq_context_init(FALSE);\n\n' +
         additions(hunks[init][0]) + '\tcpu_idle_exit(TRUE);')
    anchor = '/*\n *\tRoutine:\tcpu_idle\n'
    edit(tree, cpu, anchor, additions(hunks[cpu][0]) + anchor)

    # Stage the panel-to-RPMh vote path before the OS-initiated idle mode.
    files = 'bsd/conf/files'
    framebuffer = 'iokit/Kernel/arm/SweetFramebuffer.cpp'
    hunks = apply(tree, board, '0211', {files: (0,), framebuffer: (0,)})
    edit(tree, files, ufs, additions(hunks[files][0]) + ufs)
    anchor = 'extern "C" int blue_dpu_scanout(void);\n'
    edit(tree, framebuffer, anchor, anchor + additions(hunks[framebuffer][0]))
    hunks = apply(tree, board, '0212', {ufs: (0,)})
    # 0148 introduced the in-flight SCSI counter alongside a watchdog.
    # Carry the same inc/dec wrapper for the sleep gate without the watchdog.
    anchor = 'static int\nufs_scsi(const uint8_t *cdb, unsigned cdb_len, uint32_t len, bool write)\n'
    edit(tree, ufs, '/*\n * One SCSI command in slot 0,',
         'static uint32_t _Atomic ufs_busy;\n\n' + additions(hunks[ufs][0]) +
         'static int ufs_scsi_cmd(const uint8_t *cdb, unsigned cdb_len, uint32_t len, bool write);\n\n' +
         anchor + '{\n' +
         '\tos_atomic_inc(&ufs_busy, seq_cst);\n'
         '\tint error = ufs_scsi_cmd(cdb, cdb_len, len, write);\n'
         '\tos_atomic_dec(&ufs_busy, seq_cst);\n'
         '\treturn error;\n}\n\n'
         '/*\n * One SCSI command in slot 0,')
    edit(tree, ufs, 'static int\nufs_scsi(const uint8_t *cdb, unsigned cdb_len, uint32_t len, bool write)\n'
         '{\n\tstruct utrd', 'static int\nufs_scsi_cmd(const uint8_t *cdb, unsigned cdb_len, uint32_t len, bool write)\n'
         '{\n\tstruct utrd')

    driver = f'{ARM}/blueline_idle.c'
    # Darwin 24 represents the saved kernel state address as a pointer.
    edit(tree, driver,
         '\tif (lo == 0 || th->machine.kstackptr < lo || th->machine.kstackptr >= hi) {\n',
         '\tvm_offset_t saved = (vm_offset_t)th->machine.kstackptr;\n'
         '\tif (lo == 0 || saved < lo || saved > hi - sizeof(struct thread_kernel_state)) {\n')
    # Leave the firmware in platform-coordinated mode when the RSC is unavailable.
    edit(tree, driver,
         '\t\tint64_t rc = f < 0 ? f : psci_call(PSCI_SET_SUSPEND_MODE, 1, 0, 0);\n'
         '\t\tbi.rsc = ml_io_map(RSC_DRV2_PA, 0x4000);\n',
         '\t\tbi.rsc = ml_io_map(RSC_DRV2_PA, 0x4000);\n'
         '\t\tint64_t rc = (f < 0 || bi.rsc == 0) ? -1 : psci_call(PSCI_SET_SUSPEND_MODE, 1, 0, 0);\n')
    edit(tree, driver,
         '\t\tprintf(TAG "OS-initiated mode: SET_SUSPEND_MODE features %lld, set: %lld; %u cores; RSC CONTROL TCS was %#x %#x\\n",\n'
         '\t\t    f, rc, bi.ncpus, *(volatile uint32_t *)(bi.rsc + RSC_CTL_TCS_DATA_HI),\n'
         '\t\t    *(volatile uint32_t *)(bi.rsc + RSC_CTL_TCS_DATA_LO));\n',
         '\t\tprintf(TAG "OS-initiated mode: SET_SUSPEND_MODE features %lld, set: %lld; %u cores\\n",\n'
         '\t\t    f, rc, bi.ncpus);\n'
         '\t\tif (bi.rsc != 0) {\n'
         '\t\t\tprintf(TAG "RSC CONTROL TCS was %#x %#x\\n",\n'
         '\t\t\t    *(volatile uint32_t *)(bi.rsc + RSC_CTL_TCS_DATA_HI),\n'
         '\t\t\t    *(volatile uint32_t *)(bi.rsc + RSC_CTL_TCS_DATA_LO));\n'
         '\t\t}\n')

    # The one-core bring-up profile leaves CPU suspend and its hardware probes off.
    disabled = ('\tif (mode <= 0) {\n'
                '\t\tprintf(TAG "off (bluecpu_idle=1 to power idle cores down)\\n");\n'
                '\t\treturn;\n\t}\n')
    edit(tree, driver, disabled, '')
    anchor = '\tint64_t ver = psci_call(PSCI_VERSION, 0, 0, 0);\n'
    edit(tree, driver, anchor, disabled + '\n' + anchor)


def stage_speaker(tree):
    board = REPO / 'xnu' / 'patches'
    files = 'bsd/conf/files'
    audio = 'bsd/dev/blueline_audio.c'
    touch = 'bsd/dev/blueline_touch.c'
    ufs = 'bsd/dev/sweet_ufs.c'
    hunks = apply(tree, board, '0185', {files: (0,), ufs: (0,)})
    startup = '\tblueline_wifi_probe();\n'
    edit(tree, ufs, startup, additions(hunks[ufs][0]) + startup)
    registration = additions(hunks[files][0])
    apply(tree, board, '0186')
    hunks = apply(tree, board, '0187', {files: (0,), touch: (2,)})
    edit(tree, files, ufs, registration + additions(hunks[files][0]) + ufs)
    # Use the same bus instance for the gauge and the speaker amps.
    comment, bus = hunks[touch][0].split('\n  */\n', 1)
    edit(tree, touch, ' * EINVAL. Thread context; one caller at a time per bus.\n',
         additions(comment))
    edit(tree, touch, '#define BBI2C_MAX_BUSES\t2\n', additions(bus))
    for number in ('0190', '0191'):
        apply(tree, board, number)
    for number in ('0213', '0248'):
        apply(tree, board, number, only=audio)
    edit(tree, audio, '#include <vm/vm_kern.h>\n', '#include <vm/vm_kern_xnu.h>\n')


def stage_haptics(tree):
    board = REPO / 'xnu' / 'patches'
    driver = 'bsd/dev/blueline_haptic.c'
    apply(tree, board, '0150', only=driver)
    edit(tree, 'bsd/conf/files', 'bsd/dev/blueline_audio.c',
         driver + '\t\tstandard\nbsd/dev/blueline_audio.c')
    # The shared I2C bus support is already staged with the speaker driver.
    startup = '\tblueline_touch_init();\n'
    edit(tree, 'bsd/dev/sweet_ufs.c', startup,
         startup + '\t{\n\t\textern void blueline_haptic_start(void);\n'
         '\t\tblueline_haptic_start();\n\t}\n')


def stage_springboard_phone_profile(tree):
    # 22H390's SpringBoardHome uses the OS variant to expose its D22 grid.
    anchor = '\tint err = sysctl_handle_quad(oidp, arg1, arg2, req);\n\n\treset_debug_syscall_rejection_mode();\n'
    edit(tree, 'bsd/kern/kern_sysctl.c', anchor, '''
#if defined(SWEET)
	/* Give only the stock 22H390 SpringBoard its internal layout preference. */
	static const unsigned char springboard_cdhash[CS_CDHASH_LEN] = {
		0x6b, 0x8d, 0x2f, 0x8d, 0x42, 0x58, 0x4e, 0xe8, 0x1c, 0xdd,
		0xa1, 0xca, 0xe2, 0x7e, 0x9c, 0xb9, 0x90, 0xfe, 0x47, 0xec,
	};
	uint64_t springboard_status = osvariant_status;
	unsigned char cdhash[CS_CDHASH_LEN];
	int phone_profile = 0;
	if (req->newptr == 0 && req->p != PROC_NULL &&
	    (springboard_status & OS_VARIANT_STATUS_INITIAL_BITS) == OS_VARIANT_STATUS_INITIAL_BITS &&
	    strcmp(proc_best_name(req->p), "SpringBoard") == 0 &&
	    PE_parse_boot_argn("bluesbphone", &phone_profile, sizeof(phone_profile)) && phone_profile == 1 &&
	    (proc_getcsflags(req->p) & CS_VALID) != 0 &&
	    proc_getcdhash(req->p, cdhash) == 0 && memcmp(cdhash, springboard_cdhash, sizeof(cdhash)) == 0) {
		const unsigned int shift = OS_VARIANT_SFP_INTERNAL_RELEASE_TYPE * OS_VARIANT_STATUS_BIT_WIDTH;
		springboard_status &= ~((uint64_t)OS_VARIANT_STATUS_MASK << shift);
		springboard_status |= (uint64_t)OS_VARIANT_S_YES << shift;
		arg1 = &springboard_status;
	}
#endif
'''.lstrip('\n') + anchor)


def stage_prelink(tree, prelink):
    require_pin(prelink, PRELINK)
    patches = prelink / 'patches'
    for name in ('xnu-10063.141.1-sparse-index.patch', 'xnu-10063.141.1-security-init.patch'):
        result = git(tree, 'apply', '--whitespace=nowarn', '-',
                     input=(patches / name).read_text(encoding='utf-8').encode('utf-8'),
                     capture_output=True)
        if result.returncode:
            raise ValueError(f'{name}: {result.stderr.decode()}')


def stage(tree, sweet, hfs=None, target_header=None, prelink=None):
    require_pin(tree, XNU)
    require_pin(sweet, SWEET)
    source = sweet / 'xnu' / 'patches'

    # The original SWEET board support is fetched at build time. Adapt just the
    # moved Darwin 24 contexts here, keeping Apple and ios-sweet source in the build tree.
    apply(tree, source, '0004', {MAKE: (0, 1), f'{ARM}/proc_reg.h': (0,),
                                 f'{ARM}/sleh.c': (0,), f'{ARM}/start.s': (0,),
                                 f'{BOARD}/Makefile': (0,), f'{BOARD}/board_config.h': (0,)})
    edit(tree, MAKE, 'T8122 T8132 VMAPPLE\n', 'T8122 T8132 VMAPPLE SWEET\n')
    edit(tree, MAKE, '-march=armv8.5a+sme2\n',
         '-march=armv8.5a+sme2\n'
         'MACHINE_FLAGS_ARM64_SWEET = -DARM64_BOARD_CONFIG_SWEET                -march=armv8.2-a+crypto\n')
    edit(tree, f'{ARM}/proc_reg.h', '#elif defined (VMAPPLE)',
         '#elif defined (SWEET)\n\n/* SDM845 instruction and data cache lines are 64 bytes. */\n'
         '#define MMU_I_CLINE 6\n#define MMU_CLINE   6\n\n#elif defined (VMAPPLE)')
    edit(tree, f'{ARM}/start.s', '#if !VMAPPLE\n\tMOV64\tx1, SCTLR_EL1_DEFAULT',
         '#if !VMAPPLE && !defined(SWEET)\n\tMOV64\tx1, SCTLR_EL1_DEFAULT')
    edit(tree, f'{BOARD}/Makefile', '\tVMAPPLE.h\n', '\tVMAPPLE.h \\\n\tSWEET.h\n')
    edit(tree, f'{BOARD}/board_config.h', '#ifdef ARM64_BOARD_CONFIG_VMAPPLE',
         '#ifdef ARM64_BOARD_CONFIG_SWEET\n#include <pexpert/arm64/SWEET.h>\n\n'
         '#define MAX_L2_CLINE                   6\n#define MAX_CPUS                       8\n'
         '#define MAX_CPU_CLUSTERS               1\n'
         '#define CORE_NCTRS                     8 /* KPC is not enabled for this target. */\n'
         '#endif /* ARM64_BOARD_CONFIG_SWEET */\n\n#ifdef ARM64_BOARD_CONFIG_VMAPPLE')
    # The in-file declaration is guarded by Apple's HAS_IPI. The upstream
    # machine_cpu.h declaration also covers SDM845's GIC IRQ path.
    edit(tree, f'{ARM}/sleh.c', '#include <arm/rtclock.h>\n',
         '#include <arm/rtclock.h>\n#include <arm/machine_cpu.h>\n')

    apply(tree, source, '0016', {FILES: (0,)})
    # Use the stock product and target lookup on the supplied donor tree.
    platform = 'iokit/Kernel/arm/SweetPlatformExpert.cpp'
    for stock, method in (('sweet', 'getTargetName'), ('Redmi Note 10 Pro', 'getProductName')):
        edit(tree, platform, f'\tstrlcpy(name, "{stock}", (size_t)maxLength);\n\treturn true;\n',
             f'\treturn IODTPlatformExpert::{method}(name, maxLength);\n')
    apply(tree, source, '0017')
    apply(tree, source, '0018', {FILES: (0,)})
    edit(tree, FILES, '# tightbeamc generated',
         '# SWEET device-tree and PSCI CPU drivers (empty on other platforms)\n'
         'iokit/Kernel/arm/SweetPlatformExpert.cpp                        optional iokitcpp\n'
         'iokit/Kernel/arm/SweetCPU.cpp                                   optional iokitcpp\n\n'
         '# tightbeamc generated')

    start = f'{ARM}/start.s'
    cpu = f'{ARM}/cpu.c'
    routines = f'{ARM}/machine_routines.c'
    hunks = apply(tree, source, '0065', {start: (0, 1, 2), cpu: (0,), routines: (1,)})
    _, entry, barriers = hunks[start]
    clean, = hunks[cpu]
    edit(tree, start, '#if HAS_CLUSTER\n\tand\t\tx0, x15, #0xFFFF',
         '#if HAS_CLUSTER || defined(SWEET)\n\tand\t\tx0, x15, #0xFFFF')
    anchor = '\t.align 2\n\t.globl EXT(resume_idle_cpu)'
    edit(tree, start, anchor, additions(entry) + anchor)
    anchor = '\t/* If x21 is not 0, then this is either the start_cpu path or'
    edit(tree, start, anchor, additions(barriers) + anchor)
    anchor = '\t\tflush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);\n'
    edit(tree, cpu, anchor, anchor + additions(clean))
    edit(tree, routines, '''
		cpu->die_cluster_id = (int)ml_readprop(child, "die-cluster-id", MPIDR_CLUSTER_ID(cpu->phys_id));
		cluster->die_cluster_id = cpu->die_cluster_id;

		cpu->cluster_core_id = (int)ml_readprop(child, "cluster-core-id", MPIDR_CPU_ID(cpu->phys_id));
''', '''
#if defined(SWEET)
		/* SDM845 uses Aff1 for the core index within our single logical cluster. */
		cpu->die_cluster_id = (int)ml_readprop(child, "die-cluster-id", 0);
		cpu->cluster_core_id = (int)ml_readprop(child, "cluster-core-id", cpu->phys_id >> 8);
#else
		cpu->die_cluster_id = (int)ml_readprop(child, "die-cluster-id", MPIDR_CLUSTER_ID(cpu->phys_id));
		cpu->cluster_core_id = (int)ml_readprop(child, "cluster-core-id", MPIDR_CPU_ID(cpu->phys_id));
#endif
		cluster->die_cluster_id = cpu->die_cluster_id;
''')
    apply(tree, REPO / 'xnu' / 'patches', '0101', exclude=routines)
    edit(tree, routines, 'Opt in to SMP. Never expose the A76s to this A55-only configuration.',
         'Opt in to SMP. The Blueline limit is all eight cores.')
    use_public_arm64_sources(tree, source)
    stage_trust_cache(tree, source)
    stage_console(tree, source)
    stage_storage(tree, source)
    if hfs:
        stage_hfs(tree, source, hfs, target_header)
    stage_display_and_input(tree, source)
    stage_display_console(tree, source)
    stage_adreno(tree)
    stage_backlight(tree)
    for number in ('0180', '0216', '0217'):
        apply(tree, REPO / 'xnu' / 'patches', number)
    # The 22H390 Metal framework still discovers the upstream BlueMetal plugin.
    apply(tree, REPO / 'xnu' / 'patches', '0215')
    stage_display_timing(tree)
    stage_display_layers(tree)
    stage_display_swap_abi(tree)
    stage_surface_abi(tree)
    stage_power_sensors(tree)
    stage_wifi(tree)
    stage_cpu_scaling(tree)
    stage_smp_fault_recovery(tree)
    stage_cpu_idle(tree)
    stage_speaker(tree)
    # Modem metadata uses the shared SMEM mutex from the ADSP transport.
    apply(tree, REPO / 'xnu' / 'patches', '0267')
    # A pre-existing firmware item can be shorter than the requested record.
    edit(tree, 'bsd/dev/blueline_wifi.c', '\t\treturn off;\n\t}\n'
         '\tprintf("BLUELINE WIFI: about to take TCSR mutex 3',
         '\t\treturn got >= size ? off : 0;\n\t}\n'
         '\tprintf("BLUELINE WIFI: about to take TCSR mutex 3')
    stage_haptics(tree)
    stage_springboard_phone_profile(tree)
    if prelink:
        stage_prelink(tree, prelink)
    git(tree, 'diff', '--check', check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('xnu', type=Path)
    parser.add_argument('ios_sweet', type=Path)
    parser.add_argument('--hfs', type=Path)
    parser.add_argument('--target-conditionals', type=Path, help='macOS SDK TargetConditionals.h for HFS')
    parser.add_argument('--prelink', type=Path, help='pinned XnuPrelink component checkout')
    args = parser.parse_args()
    if bool(args.hfs) != bool(args.target_conditionals):
        parser.error('--hfs and --target-conditionals must be supplied together')
    try:
        stage(args.xnu.resolve(), args.ios_sweet.resolve(), args.hfs, args.target_conditionals, args.prelink)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
