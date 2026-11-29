#!/usr/bin/env python3
"""Stage the iOS 16 SDM845 CPU and interrupt path on the Darwin 24 source pin."""

import argparse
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


def apply(tree, directory, number, rejects=(), exclude=None):
    patch, = directory.glob(f'{number}-*.patch')
    flags = ['--reject'] if rejects else []
    if exclude:
        flags.append(f'--exclude={exclude}')
    result = git(tree, 'apply', *flags, '--whitespace=nowarn', str(patch),
                 capture_output=True, text=True)
    paths = git(tree, 'ls-files', '--others', '--', '*.rej',
                check=True, capture_output=True, text=True).stdout.splitlines()
    if bool(result.returncode) != bool(rejects) or set(paths) != {x + '.rej' for x in rejects}:
        raise ValueError(f'{patch.name}: unexpected patch result\n{result.stderr}')
    hunks = {}
    for name in rejects:
        path = tree / (name + '.rej')
        hunks[name] = path.read_text().split('\n@@ -')[1:]
        path.unlink()
    return hunks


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


def stage(tree, sweet):
    require_pin(tree, XNU)
    require_pin(sweet, SWEET)
    source = sweet / 'xnu' / 'patches'

    # The original SWEET board support is fetched at build time. Adapt just the
    # moved Darwin 24 contexts here, keeping Apple and ios-sweet source in the build tree.
    apply(tree, source, '0004', (MAKE, f'{ARM}/proc_reg.h', f'{ARM}/sleh.c',
                                 f'{ARM}/start.s', f'{BOARD}/Makefile',
                                 f'{BOARD}/board_config.h'))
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

    apply(tree, source, '0016', (FILES,))
    apply(tree, source, '0017')
    apply(tree, source, '0018', (FILES,))
    edit(tree, FILES, '# tightbeamc generated',
         '# SWEET device-tree and PSCI CPU drivers (empty on other platforms)\n'
         'iokit/Kernel/arm/SweetPlatformExpert.cpp                        optional iokitcpp\n'
         'iokit/Kernel/arm/SweetCPU.cpp                                   optional iokitcpp\n\n'
         '# tightbeamc generated')

    start = f'{ARM}/start.s'
    cpu = f'{ARM}/cpu.c'
    routines = f'{ARM}/machine_routines.c'
    hunks = apply(tree, source, '0065', (start, cpu, routines))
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
