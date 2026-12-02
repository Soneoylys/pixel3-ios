#!/usr/bin/env python3
"""Inspect the iPad 7 Wi-Fi restore inputs or create a Pixel 3 bring-up ADT."""

import argparse
import hashlib
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

import adt
import mkadt
from mkpayload import IPADOS18_TRUST_CACHE_SHA256, PAGE, MachO

VERSION = '18.7.12'
BUILD = '22H390'
MODEL = 'iPad7,11'
BOARD = 'J171AP'
PRELINK_REVISION = 'f876e3ee62e18fc06653dd75ed7dafcfb3950ac0'
KERNELCACHE_SHA256 = '6cbf58bc00841c3e76af9c6731a6435a788088b9497c0cd8d675b37fceb0e028'
ROOT_IMAGES = {
    'OS': 'OS.dmg',
    'Cryptex1,SystemOS': 'SystemOS.dmg',
    'Cryptex1,AppOS': 'AppOS.dmg',
}
TRUST_CACHES = ('StaticTrustCache', 'Cryptex1,SystemTrustCache', 'Cryptex1,AppTrustCache')
COMPONENTS = ('DeviceTree', 'KernelCache', *ROOT_IMAGES, *TRUST_CACHES)


def donor_components(archive):
    manifest = plistlib.loads(archive.read('BuildManifest.plist'))
    if (manifest.get('ProductVersion'), manifest.get('ProductBuildVersion')) != (VERSION, BUILD):
        raise ValueError(f'expected iPadOS {VERSION} ({BUILD})')
    if MODEL not in manifest.get('SupportedProductTypes', ()):
        raise ValueError(f'restore image does not support {MODEL}')

    identities = [
        identity for identity in manifest['BuildIdentities']
        if identity['Info']['DeviceClass'].lower() == BOARD.lower()
        and identity['Info'].get('RestoreBehavior') == 'Erase'
    ]
    if len(identities) != 1:
        raise ValueError(f'expected one {BOARD} erase-install identity')

    components = identities[0]['Manifest']
    paths = {key: components[key]['Info']['Path'] for key in COMPONENTS}
    for name in paths.values():
        if archive.getinfo(name).is_dir():
            raise ValueError(f'expected an IPSW file at {name}')
    for key in TRUST_CACHES:
        expected = components[key]['Digest']
        if hashlib.sha384(archive.read(paths[key])).digest() != expected:
            raise ValueError(f'{key}: IPSW member does not match the build manifest')
    return paths


def inspect_ipsw(path):
    with ZipFile(path) as archive:
        return donor_components(archive)


def boot_trust_cache(archive):
    paths = donor_components(archive)
    # Keep the original static and SystemOS slots, followed by AppOS for the
    # development kernel's engineering slot.
    with tempfile.TemporaryDirectory() as directory:
        member = Path(directory) / 'cache.im4p'
        modules = []
        for key in TRUST_CACHES:
            member.write_bytes(archive.read(paths[key]))
            modules.append(adt.load(member))
    static, system, app = modules
    bundle = struct.pack('<4I', 3, 16, 16 + len(static), 16 + len(static) + len(system)) + static + system + app
    if hashlib.sha256(bundle).hexdigest() != IPADOS18_TRUST_CACHE_SHA256:
        raise ValueError('the donor boot trust-cache bundle differs from the 22H390 pin')
    return bundle


def verify_root_trust(root, bundle):
    if hashlib.sha256(bundle).hexdigest() != IPADOS18_TRUST_CACHE_SHA256:
        raise ValueError('expected the complete 22H390 boot trust-cache bundle')

    root = root.resolve(strict=True)
    _, static, system, app = struct.unpack_from('<4I', bundle)
    samples = (
        (static, system, 'Static', None, {
            'sbin/launchd': '262516eeeee58a7445a36776d905090456b2ef7c',
            'usr/lib/dyld': 'fbc1e5f2e123a616d3d8b9ebe3004489364f070f',
            'System/Library/CoreServices/SpringBoard.app/SpringBoard': '6b8d2f8d42584ee81cdda1cae27e9cb990fe47ec',
        }),
        (system, app, 'SystemOS', 'OS', {
            'usr/lib/libmobileassetd.dylib': 'b82a1c30dfe71f075022750b4cdc1c72177a9e71',
        }),
        (app, len(bundle), 'AppOS', 'App', {
            'usr/libexec/webpushd': '04b866ef354910e423bcab89a6810d9b16cedf7e',
            'usr/libexec/AuthenticationServicesAgent': 'f8e2c5f5ccb3eddf75c881ff31307f5161a27943',
        }),
    )
    for start, end, name, cryptex, paths in samples:
        # The pinned v2 module has a 24-byte header and 24-byte entries.
        cdhashes = {bundle[pos:pos + 20].hex() for pos in range(start + 24, end, 24)}
        for path, expected in paths.items():
            binary = root / path
            if binary.resolve(strict=True) != binary or not binary.is_file():
                raise ValueError(f'{path}: expected a regular donor executable in the root')
            if cryptex:
                original = root / 'private/preboot/Cryptexes' / cryptex / path
                if original.resolve(strict=True) != original or not binary.samefile(original):
                    raise ValueError(f'{path}: expected a hard link to the {cryptex} cryptex')
            result = subprocess.run(
                ['codesign', '-d', '--arch', 'arm64', '--verbose=4', str(binary)],
                capture_output=True, text=True,
            )
            match = re.search(r'^CDHash=([0-9a-f]{40})$', result.stderr, re.MULTILINE)
            if result.returncode or not match or match[1] != expected:
                raise ValueError(f'{path}: expected the original 22H390 ARM64 CodeDirectory hash')
            if expected not in cdhashes:
                raise ValueError(f'{path}: CodeDirectory hash missing from {name} trust cache')
            print(f'Verified {name} trust cache membership for /{path}')


def unpack_kernelcache(archive):
    kernel = donor_components(archive)['KernelCache']
    with tempfile.TemporaryDirectory() as directory:
        scratch = Path(directory)
        container = scratch / 'kernel.im4p'
        decoded = scratch / 'kernel.fat'
        arm64 = scratch / 'kernel.arm64'
        container.write_bytes(archive.read(kernel))
        decoded.write_bytes(adt.load(container))
        subprocess.run(['lipo', '-thin', 'arm64', str(decoded), '-output', str(arm64)], check=True)
        data = arm64.read_bytes()
    if hashlib.sha256(data).hexdigest() != KERNELCACHE_SHA256:
        raise ValueError('the decoded ARM64 kernelcache differs from the 22H390 pin')
    return data


def emit_prelinked_kernel(donor, native, prelink, output):
    revision = subprocess.check_output(['git', '-C', str(prelink), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != PRELINK_REVISION:
        raise ValueError(f'expected XnuPrelink revision {PRELINK_REVISION}')
    if subprocess.check_output(['git', '-C', str(prelink), 'status', '--porcelain']):
        raise ValueError('expected a clean XnuPrelink checkout')
    if hashlib.sha256(donor).hexdigest() != KERNELCACHE_SHA256:
        raise ValueError('the prelink input differs from the 22H390 donor kernelcache')
    native_end = max(va + size for _, va, size, _, _ in MachO(native.read_bytes()).segments if size)
    coalesced = {'__PRELINK_TEXT', '__PLK_TEXT_EXEC', '__PLK_DATA_CONST', '__PRELINK_DATA'}
    original_start = min(va for name, va, size, _, _ in MachO(donor).segments if name in coalesced and size)
    # Leave room after the native segments for the emitter's generated prelink index.
    placement = (native_end + 8 * 1024 * 1024 + PAGE - 1) & ~(PAGE - 1)
    amfi = 'com.apple.driver.AppleMobileFileIntegrity'
    with tempfile.TemporaryDirectory() as directory:
        original = Path(directory) / 'donor.arm64'
        original.write_bytes(donor)
        subprocess.run([
            sys.executable, '-B', str(prelink / 'emit_prelink.py'), '--kernel', str(native),
            '--prelinked', str(original), '--root', 'com.apple.security.AppleImage4',
            '--root', amfi, f'--slide={placement - original_start:#x}',
            '--early-security-init', f'{amfi}=0xfffffff005a79dc8',
            '--output', str(output),
        ], check=True)


def extract_ipsw(path, output):
    with ZipFile(path) as archive:
        paths = donor_components(archive)
        filenames = {key: PurePosixPath(name).name for key, name in paths.items()}
        if (len({name.casefold() for name in filenames.values()}) != len(filenames)
                or any(not name or name in ('.', '..') or '\\' in name or ':' in name
                       for name in filenames.values())):
            raise ValueError('ambiguous donor component filenames')

        output.mkdir()
        created = []
        try:
            for key, name in filenames.items():
                with archive.open(paths[key]) as source:
                    with (output / name).open('xb') as target:
                        created.append(output / name)
                        shutil.copyfileobj(source, target, length=1024 * 1024)
        except BaseException:
            for file in created:
                file.unlink()
            output.rmdir()
            raise
        return filenames


def prepare_root_images(path, output, ipsw_tool):
    with ZipFile(path) as archive:
        paths = donor_components(archive)
        output.mkdir()
        created = []
        try:
            for component, name in ROOT_IMAGES.items():
                member = paths[component]
                wrapped = member.endswith('.dmg.aea')
                if not wrapped and not member.endswith('.dmg'):
                    raise ValueError(f'{component}: expected a DMG or AEA-wrapped DMG')
                with tempfile.TemporaryDirectory(dir=output) as directory:
                    scratch = Path(directory)
                    prepared = scratch / name
                    source = prepared.with_suffix('.dmg.aea') if wrapped else prepared
                    with archive.open(member) as incoming, source.open('xb') as target:
                        shutil.copyfileobj(incoming, target, length=1024 * 1024)
                    if wrapped:
                        subprocess.run([ipsw_tool, 'fw', 'aea', str(source), '--output', directory], check=True)
                    if not prepared.stat().st_size:
                        raise ValueError(f'{component}: empty disk image')
                    destination = output / name
                    prepared.rename(destination)
                    created.append(destination)
        except BaseException:
            for image in created:
                image.unlink()
            output.rmdir()
            raise
    return created


def pixel_adt(path, cpus, *, gmu=None, sqe=None, zap=None, wlan=None, adsp=None, haptic=None, modemfs=None):
    donor, _ = adt.parse(adt.load(path))
    if donor.get('model') != adt.strs(MODEL) or donor.get('target-sub-type') != adt.strs(BOARD):
        raise ValueError(f'expected the {MODEL} ({BOARD}) donor device tree')
    donor_product = donor.child('product')
    if donor_product is None or donor_product.get('app-macho-architecture') != adt.strs('arm64'):
        raise ValueError('expected a plain arm64 donor product')

    root = mkadt.build(cpus=cpus, ufs=True, gpu_fw=gmu, sqe_fw=sqe, zap_fw=zap,
                       wlan_fw=wlan, adsp_fw=adsp, haptic_fw=haptic, modemfs=modemfs)
    for key in ('model', 'target-type', 'target-sub-type', 'manufacturer'):
        value = donor.get(key)
        if value is None:
            raise ValueError(f'donor tree is missing {key}')
        root.set(key, value)
    root.set('compatible', adt.strs(BOARD, MODEL) + root.get('compatible'))

    # Keep Pixel hardware nodes and use only donor product metadata. In particular,
    # Apple clock, interrupt and register descriptions do not apply to SDM845.
    product = adt.Node('product')
    for key in ('product-name', 'product-description', 'app-macho-architecture',
                'artwork-device-idiom', 'artwork-scale-factor', 'artwork-display-gamut'):
        value = donor_product.get(key)
        if value is not None:
            product.set(key, value)
    root.children.append(product)

    chosen = root.child('chosen')
    scale = product.get('artwork-scale-factor')
    if scale is not None:
        chosen.set('display-scale', scale)
    # The shared iOS 16 generator supplies its own boot policy. The donor ADT
    # is for hardware bring-up and does not supply an iOS 18 boot policy.
    chosen.children.remove(chosen.child('asmb'))
    fbcon = root.child('sweet-fbcon')
    fbcon.set('compatible', adt.strs('sweet,fbcon'))
    root.child('defaults').set('serial-device', fbcon.get('AAPL,phandle'))
    width, height = mkadt.CANVAS
    root.child('arm-io').children.append(adt.Node('disp0', {
        'device_type': adt.strs('display-subsystem'),
        'compatible': adt.strs('sweet,display'),
        'canvas-width': adt.u32(width),
        'canvas-height': adt.u32(height),
    }))
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    inspect = commands.add_parser('inspect', help='list the selected components of a local IPSW')
    inspect.add_argument('ipsw', type=Path)
    extract = commands.add_parser('extract', help='extract the selected donor files into a new directory')
    extract.add_argument('ipsw', type=Path)
    extract.add_argument('output', type=Path)
    trust = commands.add_parser('trust-bundle', help='pack the pinned Static, SystemOS and AppOS trust caches')
    trust.add_argument('ipsw', type=Path)
    trust.add_argument('output', type=Path)
    verify = commands.add_parser('verify-root-trust', help='check the assembled root against the pinned boot trust caches')
    verify.add_argument('root', type=Path)
    verify.add_argument('bundle', type=Path)
    kernel = commands.add_parser('kernelcache', help='extract the pinned donor ARM64 kernelcache on macOS')
    kernel.add_argument('ipsw', type=Path)
    kernel.add_argument('output', type=Path)
    prelink = commands.add_parser('prelink', help='link the pinned donor providers into a CTF-free native kernel')
    prelink.add_argument('ipsw', type=Path)
    prelink.add_argument('native', type=Path)
    prelink.add_argument('kit', type=Path)
    prelink.add_argument('output', type=Path)
    prepare = commands.add_parser('prepare-root', help='prepare the three donor disk images')
    prepare.add_argument('ipsw', type=Path)
    prepare.add_argument('output', type=Path)
    prepare.add_argument('--ipsw-tool', default='ipsw', help='restore image tool used for AEA members')
    tree = commands.add_parser('adt', help='build a Pixel 3 ADT from the extracted J171AP DeviceTree')
    tree.add_argument('donor_tree', type=Path)
    tree.add_argument('output', type=Path)
    tree.add_argument('--cpus', type=int, choices=range(1, 9), default=1)
    tree.add_argument('--gpu-fw', metavar='A630_GMU.BIN', help='GMU firmware from tools/fetch-gpu-fw.sh')
    tree.add_argument('--gpu-sqe', default='auto', metavar='MODE|PATH',
                      help='SQE firmware as in tools/mkadt.py (default auto)')
    tree.add_argument('--gpu-zap', default='auto', metavar='MODE|PATH',
                      help='ZAP firmware as in tools/mkadt.py (default auto)')
    tree.add_argument('--wlan-fw', metavar='DIR',
                      help='wlanmdsp.mbn and bdwlan-blueline.bin from Pixel vendor firmware')
    tree.add_argument('--adsp-fw', metavar='DIR',
                      help='adsp.mdt and adsp.bNN from Pixel vendor firmware')
    tree.add_argument('--haptic-fw', metavar='DIR',
                      help='cs40l20.wmfw and cs40l20.bin from Pixel vendor firmware')
    tree.add_argument('--modem-fs', metavar='DIR', help='Pixel vendor MCFG files served read-only in GNSS boots')
    args = parser.parse_args()

    try:
        if args.command == 'inspect':
            print(f'iPadOS {VERSION} ({BUILD}), {MODEL} ({BOARD})')
            for component, path in inspect_ipsw(args.ipsw).items():
                print(f'{component}: {path}')
        elif args.command == 'extract':
            for component, name in extract_ipsw(args.ipsw, args.output).items():
                print(f'{component}: {args.output / name}')
        elif args.command == 'trust-bundle':
            with ZipFile(args.ipsw) as archive:
                bundle = boot_trust_cache(archive)
            with args.output.open('xb') as output:
                output.write(bundle)
            print(args.output)
        elif args.command == 'verify-root-trust':
            verify_root_trust(args.root, args.bundle.read_bytes())
        elif args.command == 'kernelcache':
            with ZipFile(args.ipsw) as archive:
                kernel = unpack_kernelcache(archive)
            with args.output.open('xb') as output:
                output.write(kernel)
            print(args.output)
        elif args.command == 'prelink':
            with ZipFile(args.ipsw) as archive:
                emit_prelinked_kernel(unpack_kernelcache(archive), args.native, args.kit, args.output)
        elif args.command == 'prepare-root':
            for image in prepare_root_images(args.ipsw, args.output, args.ipsw_tool):
                print(image)
        else:
            gmu = sqe = zap = None
            if args.gpu_fw:
                gmu = mkadt.gmu_firmware(args.gpu_fw)
                sqe, _ = mkadt.sqe_firmware(args.gpu_sqe, args.gpu_fw)
                zap, _ = mkadt.zap_firmware(args.gpu_zap, args.gpu_fw)
            elif args.gpu_sqe != 'auto' or args.gpu_zap != 'auto':
                parser.error('--gpu-sqe and --gpu-zap require --gpu-fw')
            wlan = mkadt.wlan_firmware(args.wlan_fw) if args.wlan_fw else None
            adsp = mkadt.adsp_firmware(args.adsp_fw) if args.adsp_fw else None
            haptic = mkadt.haptic_firmware(args.haptic_fw) if args.haptic_fw else None
            modemfs = mkadt.modem_fs(args.modem_fs)[0] if args.modem_fs else None
            data = adt.serialize(pixel_adt(args.donor_tree, args.cpus, gmu=gmu, sqe=sqe, zap=zap,
                                           wlan=wlan, adsp=adsp, haptic=haptic, modemfs=modemfs))
            with args.output.open('xb') as output:
                output.write(data)
    except (OSError, ValueError, KeyError, BadZipFile, struct.error, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
