#!/usr/bin/env python3
"""Inspect the iPad 7 Wi-Fi restore inputs or create a Pixel 3 bring-up ADT."""

import argparse
import plistlib
import shutil
import struct
import sys
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

import adt
import mkadt

VERSION = '18.7.12'
BUILD = '22H390'
MODEL = 'iPad7,11'
BOARD = 'J171AP'
COMPONENTS = ('DeviceTree', 'KernelCache', 'OS', 'Cryptex1,SystemOS', 'Cryptex1,AppOS')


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
    return paths


def inspect_ipsw(path):
    with ZipFile(path) as archive:
        return donor_components(archive)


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


def pixel_adt(path, cpus, *, gmu=None, sqe=None, zap=None, wlan=None):
    donor, _ = adt.parse(adt.load(path))
    if donor.get('model') != adt.strs(MODEL) or donor.get('target-sub-type') != adt.strs(BOARD):
        raise ValueError(f'expected the {MODEL} ({BOARD}) donor device tree')
    donor_product = donor.child('product')
    if donor_product is None or donor_product.get('app-macho-architecture') != adt.strs('arm64'):
        raise ValueError('expected a plain arm64 donor product')

    root = mkadt.build(cpus=cpus, ufs=True, gpu_fw=gmu, sqe_fw=sqe, zap_fw=zap, wlan_fw=wlan)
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
    args = parser.parse_args()

    try:
        if args.command == 'inspect':
            print(f'iPadOS {VERSION} ({BUILD}), {MODEL} ({BOARD})')
            for component, path in inspect_ipsw(args.ipsw).items():
                print(f'{component}: {path}')
        elif args.command == 'extract':
            for component, name in extract_ipsw(args.ipsw, args.output).items():
                print(f'{component}: {args.output / name}')
        else:
            gmu = sqe = zap = None
            if args.gpu_fw:
                gmu = mkadt.gmu_firmware(args.gpu_fw)
                sqe, _ = mkadt.sqe_firmware(args.gpu_sqe, args.gpu_fw)
                zap, _ = mkadt.zap_firmware(args.gpu_zap, args.gpu_fw)
            elif args.gpu_sqe != 'auto' or args.gpu_zap != 'auto':
                parser.error('--gpu-sqe and --gpu-zap require --gpu-fw')
            wlan = mkadt.wlan_firmware(args.wlan_fw) if args.wlan_fw else None
            data = adt.serialize(pixel_adt(args.donor_tree, args.cpus, gmu=gmu, sqe=sqe, zap=zap, wlan=wlan))
            with args.output.open('xb') as output:
                output.write(data)
    except (OSError, ValueError, KeyError, BadZipFile, struct.error) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
