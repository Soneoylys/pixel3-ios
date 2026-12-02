#!/bin/bash
# Install the upstream Blueline userland into the mounted iOS 16 filesystem.
set -euo pipefail

root=$1
donor=$2
assets=$3
work=$4
bin="$assets/binaries"

for library in bluegl bluevk blueeagl blueeagl-gl bluemetal libBKDM1; do
  install -m 0755 "$bin/$library.dylib" "$root/usr/lib/"
done
ditto "$bin/BlueMetal.bundle" "$root/System/Library/Extensions/BlueMetal.bundle"
metal="$root/System/Library/Extensions/BlueMetal.bundle"
audio="$root/System/Library/Audio/Plug-Ins/HAL/RedwoodAudio.driver"
# Artifact download gives every file mode 0644. Restore the bundle entry points.
chown -R 0:0 "$metal" "$audio"
chmod 0755 "$metal/BlueMetal" "$audio/RedwoodAudio"
install -d -m 0755 "$root/usr/local/bin" "$root/usr/local/etc"
printf 'mediaserverd\n' > "$root/usr/local/etc/bluemetal.procs"
for program in fastrpcd sensd sweetfpcd fpcd_start qseeprobe; do
  install -m 0755 "$bin/$program" "$root/usr/local/bin/"
done

install -d -m 0755 "$root/System/Library/MediaCapture"
install -m 0755 "$bin/H13ISP.mediacapture" "$root/System/Library/MediaCapture/"
install -m 0755 tools/camera/bluevt/out/bluevt.dylib "$root/usr/lib/"
python3 tools/camera/camera-plists.py "$root" "$work/camera"
for model in D22 D221; do
  install -m 0644 "$work/camera/com.apple.jetsamproperties.$model.plist" \
    "$root/System/Library/LaunchDaemons/"
  install -m 0644 "$work/camera/AVCaptureSession.$model.plist" \
    "$root/System/Library/PrivateFrameworks/CMCapture.framework/$model/AVCaptureSession.plist"
done

config="$root/private/var/preferences/SystemConfiguration"
install -d -m 0755 "$config"
python3 tools/configd-prefs.py "$config/preferences.plist"
chmod 0644 "$config/preferences.plist"
launchd=System/Library/xpc/launchd.plist
python3 tools/launchd-restore.py "$root" "$donor/$launchd" \
  com.apple.wifid com.apple.locationd com.apple.CommCenter
python3 tools/sensors/launchd-add.py --sensd "$root/$launchd" "$work/launchd.plist"

install -d -m 0755 "$root/usr/local/share/fpc" "$root/private/var/local/fpc"
install -m 0644 "$assets/vendor/fpc/"* "$root/usr/local/share/fpc/"
python3 - "$work/launchd.plist" <<'PY'
from pathlib import Path
import plistlib
import sys

path = Path(sys.argv[1])
data = plistlib.loads(path.read_bytes())
jobs = data["LaunchDaemons"]
for key in list(jobs):
    if jobs[key].get("Label") in {"com.apple.thermalmonitord", "com.blueline.bluerun"}:
        del jobs[key]
for name in ("com.apple.biometrickitd.mesa.plist", "com.blueline.sweetfpcd.plist"):
    job = plistlib.loads((Path("tools/fpc") / name).read_bytes())
    if job["Label"] == "com.blueline.sweetfpcd":
        # Keep the sensor available with enrollment by test credential disabled.
        job["EnvironmentVariables"]["FPCD_CRED"] = "none"
    jobs["/System/Library/LaunchDaemons/" + name] = job
labels = {job.get("Label") for job in jobs.values()}
required = {
    "com.apple.biometrickitd.mesa", "com.blueline.sweetfpcd", "com.blueline.btup",
    "com.apple.bluetoothd", "com.apple.wifid", "com.apple.locationd", "com.apple.CommCenter",
    "org.iosonpixel.fastrpcd", "org.iosonpixel.sensd",
}
if not required.issubset(labels):
    raise SystemExit(f"Missing hardware launchd jobs: {sorted(required - labels)}")
for job in ("com.apple.CommCenter", "com.apple.CommCenter-noncellular",
            "com.apple.CommCenterRootHelper", "com.apple.CommCenterMobileHelper"):
    key = f"/System/Library/LaunchDaemons/{job}.plist"
    if key not in jobs:
        raise SystemExit(f"Missing donor launchd job: {key}")
path.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
PY
install -m 0644 "$work/launchd.plist" "$root/$launchd"

hexagon="$root/private/var/local/hexagon"
sensors="$hexagon/vendor/etc/sensors"
install -d -m 0755 "$sensors" "$hexagon/persist/sensors/registry" "$hexagon/sys/devices/soc0"
ditto "$assets/vendor/sensors" "$sensors"
ditto "$sensors/registry" "$sensors/config"
# Use the Pixel 3 SoC profile recorded by the upstream Android setup (LOG sl1/gps3).
soc="$hexagon/sys/devices/soc0"
printf '321\n' > "$soc/soc_id"
printf '2.1\n' > "$soc/revision"
printf 'OEM\n' > "$soc/hw_platform"
printf '131112\n' > "$soc/platform_version"
printf 'Unknown\n' > "$soc/platform_subtype"
printf '0\n' > "$soc/platform_subtype_id"

hash=$(python3 -c 'import hashlib; print(hashlib.sha384(b"pixel3 boot manifest").hexdigest().upper())')
baseband="usr/local/standalone/firmware/Baseband/Mav17"
ditto "$work/baseband" "$root/private/preboot/$hash/$baseband"

mg="$root/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist"
if [ ! -f "$mg" ]; then
  install -d -m 0755 "$(dirname "$mg")"
  printf '<?xml version="1.0"?><plist version="1.0"><dict/></plist>\n' > "$mg"
fi
python3 tools/mgcache.py "$mg" bluetooth=true still-camera=true video-camera=true touch-id=true HasMesa=true
