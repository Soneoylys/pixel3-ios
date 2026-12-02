#!/usr/bin/env python3
"""Stage the baseband files from the already verified 20H392 iPhone X IPSW."""

import io
from pathlib import Path
import plistlib
import shutil
import sys
import zipfile


ipsw, output = map(Path, sys.argv[1:])
with zipfile.ZipFile(ipsw) as archive:
    manifest = plistlib.loads(archive.read("BuildManifest.plist"))
    images = [
        identity["Manifest"]["BasebandFirmware"]["Info"]["Path"]
        for identity in manifest["BuildIdentities"]
        if identity["Info"]["DeviceClass"].lower() == "d22ap"
        and identity["Info"]["RestoreBehavior"] == "Erase"
    ]
    expected = "Firmware/Mav17-9.00.02.Release.bbfw"
    if manifest["ProductBuildVersion"] != "20H392" or images != [expected]:
        raise SystemExit(f"Unexpected D22AP baseband from the donor: {images}")
    firmware = archive.read(expected)
    personalization = archive.read(expected.removesuffix(".bbfw") + ".plist")

output.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(io.BytesIO(firmware)) as archive:
    entries = [entry for entry in archive.infolist() if not entry.is_dir()]
    if not entries:
        raise SystemExit("D22AP baseband archive is empty")
    for entry in entries:
        name = Path(entry.filename)
        if name.is_absolute() or ".." in name.parts:
            raise SystemExit(f"Unexpected path in D22AP baseband archive: {name}")
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(entry) as source, destination.open("wb") as target:
            shutil.copyfileobj(source, target)

(output / "Mav17-9.00.02.Release.plist").write_bytes(personalization)
print(f"D22AP Mav17: staged {len(entries)} firmware files")
