#!/usr/bin/env python3
"""Stage the iOS 16 SDM845 CPU, interrupt and console paths on Darwin 24."""

import argparse
import re
import subprocess
from pathlib import Path


XNU = '43a90889846e00bfb5cf1d255cdc0a701a1e05a4'
SWEET = '4c7cc91ea672b3ec539ad1d45f5c96784aa43f25'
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


def apply(tree, directory, number, moved=None, exclude=None):
    patch, = directory.glob(f'{number}-*.patch')
    moved = moved or {}
    saved = {}
    kept = []
    content = patch.read_text(encoding='utf-8')
    section = r'^diff --git ' if content.startswith('diff --git ') else r'^--- '
    for diff in re.split(f'(?={section})', content, flags=re.MULTILINE)[1:]:
        name, = re.findall(r'^\+\+\+ b/(.+)$', diff, flags=re.MULTILINE)
        if name == exclude:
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
    if kept:
        result = git(tree, 'apply', '--whitespace=nowarn', '-', input=''.join(kept).encode(),
                     capture_output=True)
        if result.returncode:
            raise ValueError(f'{patch.name}: {result.stderr.decode()}')
    return saved


def edit(tree, name, before, after):
    path = tree / name
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f'{name}: missing or ambiguous context')
    path.write_text(text.replace(before, after), newline='\n')


def additions(hunk):
    return ''.join(line[1:] + '\n' for line in hunk.splitlines() if line.startswith('+'))


def use_public_arm64_sources(tree):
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


def stage(tree, sweet):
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
    # Darwin 24 already declares cpu_signal_handler in sleh.c.

    apply(tree, source, '0016', {FILES: (0,)})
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
    use_public_arm64_sources(tree)
    stage_console(tree, source)
    git(tree, 'diff', '--check', check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('xnu', type=Path)
    parser.add_argument('ios_sweet', type=Path)
    args = parser.parse_args()
    try:
        stage(args.xnu.resolve(), args.ios_sweet.resolve())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
