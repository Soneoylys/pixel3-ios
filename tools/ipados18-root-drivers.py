#!/usr/bin/env python3
"""Install the Blueline userland drivers into a newly assembled 22H390 root."""

import argparse
import plistlib
import shutil
from pathlib import Path


def install_drivers(root, graphics, speaker):
    root = root.resolve(strict=True)
    with (root / 'System/Library/CoreServices/SystemVersion.plist').open('rb') as file:
        if plistlib.load(file).get('ProductBuildVersion') != '22H390':
            raise ValueError('expected the 22H390 donor root')
    dylibs = {
        'usr/lib/bluegl.dylib': graphics / 'mesa-ios/out/bluegl.dylib',
        'usr/lib/bluevk.dylib': graphics / 'mesa-ios/out/bluevk.dylib',
        'usr/lib/bluemetal.dylib': graphics / 'metal/out/bluemetal.dylib',
    }
    bundles = {
        'System/Library/Extensions/BlueMetal.bundle': (graphics / 'metal/out/BlueMetal.bundle', 'BlueMetal'),
        'System/Library/Audio/Plug-Ins/HAL/RedwoodAudio.driver': (speaker, 'RedwoodAudio'),
    }
    opt_in = 'usr/local/etc/bluemetal.procs'
    for relative in (*dylibs, *bundles, opt_in):
        target = root / relative
        if not target.resolve().is_relative_to(root) or target.exists() or target.is_symlink():
            raise ValueError(f'unexpected driver destination: {relative}')
    for source in dylibs.values():
        if not source.is_file() or source.is_symlink():
            raise ValueError(f'missing driver: {source}')
    for source, executable in bundles.values():
        if (not (source / executable).is_file() or not (source / 'Info.plist').is_file()
                or source.is_symlink() or any(path.is_symlink() for path in source.rglob('*'))):
            raise ValueError(f'invalid driver bundle: {source}')

    for relative, source in dylibs.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o755)
    for relative, (source, executable) in bundles.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
        (target / executable).chmod(0o755)
    # QuartzCore on 22H390 uses Metal for its accelerated display server.
    config = root / opt_in
    config.parent.mkdir(parents=True, exist_ok=True)
    with config.open('x', encoding='utf-8') as file:
        file.write('backboardd\n')
    config.chmod(0o644)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('graphics', type=Path)
    parser.add_argument('speaker', type=Path)
    args = parser.parse_args()
    try:
        install_drivers(args.root, args.graphics, args.speaker)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
