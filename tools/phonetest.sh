#!/bin/bash
# One hardware test, start to finish, with no hands on the phone:
#
#   tools/phonetest.sh [--quick] [--name NAME] [--grep REGEX] [--wait MIN]
#                      [--push LOCAL:DEVPATH[:MODE[:UID:GID]]]... [--rm DEVPATH]...
#                      [--mkdir DEVPATH[:MODE[:UID:GID]]]...
#                      [--run 'DEVPATH[,ARG...]'] [--run-timeout S] [--end recovery|fastboot]
#                      [BOOT-ARGS...]
#
#   --quick   rebuild the kernel first (tools/build-xnu.sh --quick)
#   --name    names the files in work/test/ (default: a timestamp)
#   --grep    lines of the log to print (default 'BLUELINE')
#   --wait    minutes to wait for recovery (default 5; 30 without bluereboot=)
#   --push    put a file (or a directory) into the iOS root before this boot,
#             no image round trip (patch 0152; tools/iosfs-push.sh): written
#             from recovery into userdata's payload area, applied by the kernel
#             with bluepush=1 before launchd starts. Repeatable. --rm removes;
#             --mkdir makes a directory (or sets an existing one's owner).
#   --run     run that program once SpringBoard is up (tools/bluerun, launchd
#             job from tools/bluerun/setup.sh, once) with a timeout (default
#             60 s); its stdout/stderr come out as "BLUERUN: ..." lines in the
#             log, each ending in "@S" (seconds since boot). Pushes
#             tools/bluerun/out/bluerun too, and unless BOOT-ARGS have
#             bluereboot=, reboots to recovery as soon as the program ends
#             (bluerun_end=reboot), or at SpringBoard + timeout + 20 s if it hangs.
#   --end     where the phone is left (default fastboot; recovery with --push,
#             so the next --push test starts there)
#   BOOT-ARGS are added to the usual ones, e.g. bluegpu=3 bluereboot=recovery
#
# A userland test, start to finish (tools/bluerun/build.sh builds hello):
#   tools/phonetest.sh --name hello1 --push tools/bluerun/out/hello:/usr/local/bin/hello \
#     --run /usr/local/bin/hello,one,two --run-timeout 20
#
# With bluesnap=, bluesnap_on_reboot=1 or bluetouchscript= in BOOT-ARGS the
# kernel's screenshots are pulled too, as work/test/NAME-snapN.png (patch
# 0146), e.g. to look at SpringBoard and swipe up from the bottom edge:
#   tools/phonetest.sh --name home1 --grep 'BLUELINE (SNAP|SCRIPT|REBOOT)' \
#     bluesnap=sb+20,sb+40 bluesnap_on_reboot=1 \
#     'bluetouchscript=sb+25:swipe,540,2150,540,900,300' \
#     bluereboot=recovery bluereboot_after=springboard bluereboot_delay=50
#
# Builds the device tree (with the GMU firmware when work/fw has it), the
# payload and a shim, gets the phone into fastboot (from recovery over adb
# if it is there), RAM-boots it, waits for LineageOS recovery (the kernel's
# bluereboot= sends it there; otherwise do it by hand), pulls the log ring,
# prints the matching lines and sends the phone back to fastboot.
#
# Needs: recovery with adb on and no tap (tools/recovery-adb.py, on boot_b
# and boot_a, slot B active), stock/boot.img, work/DeviceTree.d22ap.im4p, a built kernel.
set -euo pipefail
cd "$(dirname "$0")/.."
quick=0 name=$(date +%Y%m%d-%H%M%S) grep=BLUELINE wait=
pushes=() run= run_timeout=60 end_in=
while [ $# -gt 0 ]; do
	case $1 in
	--quick) quick=1; shift ;;
	--name) name=$2; shift 2 ;;
	--grep) grep=$2; shift 2 ;;
	--wait) wait=$2; shift 2 ;;
	--push) pushes+=("$2"); shift 2 ;;
	--rm) pushes+=(--rm "$2"); shift 2 ;;
	--mkdir) pushes+=(--mkdir "$2"); shift 2 ;;
	--run) run=$2; shift 2 ;;
	--run-timeout) run_timeout=$2; shift 2 ;;
	--end) end_in=$2; shift 2 ;;
	-h|--help) sed -n '2,50p' "$0"; exit 0 ;;
	*) break ;;
	esac
done
extra="$*"
if [ -n "$run" ]; then
	[ -x tools/bluerun/out/bluerun ] || tools/bluerun/build.sh > /dev/null
	pushes+=(tools/bluerun/out/bluerun:/usr/local/bin/bluerun)
	# reboot once the program ends (kern.bluedone, 0175); the fixed delay below stays as the fallback
	extra="$extra bluerun=$run bluerun_timeout=$run_timeout bluerun_end=reboot"
	case " $extra " in *" bluereboot="*) ;; *)
		extra="$extra bluereboot=recovery bluereboot_after=springboard bluereboot_delay=$(( run_timeout + 20 ))" ;;
	esac
	grep="$grep|BLUERUN"
	: "${wait:=$(( (run_timeout + 20) / 60 + 6 ))}"	# boot to SpringBoard, then the test
fi
[ ${#pushes[@]} -gt 0 ] && extra="$extra bluepush=1" && : "${end_in:=recovery}"
: "${end_in:=fastboot}"
base='debug=0xc serial=3 cpus=8 keepsyms=1 -enable_kprintf_spam -noprogress rd=ufsroot0 unentitled_ios_sim_launch=1 ignition_level=1 wdt_test=no_user_checkin ufsrw=1 rootrw=1 launchd_unsecure_cache=1 wdt=-1'
# real time of day: work/rtc-offset = Mac time minus the raw PM8998 RTC count (see rtc*-rtc.txt)
base="$base bluetest=1"	# 0161: bluebatt=1 bluemax=2 bluelmh=1 bluewdt=30 bluewdt_recovery=1 sweetfb_noconsole=1 sweetfb_hz=60
[ -s work/rtc-offset ] && base="$base bluertc=2 bluertc_offset=$(cat work/rtc-offset)"
case " $extra " in *" bluereboot="*) : "${wait:=5}" ;; *) : "${wait:=30}" ;; esac
cmdline="$base $extra"	# XNU's boot-args line holds 607 bytes (mkpayload.py refuses more): fail before building anything
[ ${#cmdline} -le 607 ] || { echo "boot-args are ${#cmdline} bytes, $(( ${#cmdline} - 607 )) over the 607-byte limit: shorten bluesnap=/bluetouchscript=" >&2; exit 1; }
out=work/test; mkdir -p "$out"
t0=$(date +%s)
say() { printf '[%3ds] %s\n' $(( $(date +%s) - t0 )) "$*"; }
# The Mac must stay awake: sleeping cuts USB power, and the phone then runs (and ends in recovery) with no
# host (therm8: lid closed at 22:51, "USB out" in the phone's log, recovery unseen). caffeinate stops idle
# sleep for this run; it cannot stop lid-close sleep, which the wait loop below detects and reports.
caffeinate -ims -w $$ > /dev/null 2>&1 &
mac_slept() {	# seconds the Mac slept since EPOCH (pmset's log), 0 if none
	pmset -g log 2>/dev/null | awk -v since="$(date -r "$1" '+%Y-%m-%d %H:%M:%S')" '
		$4 == "Sleep" && ($1 " " $2) >= since { n++ } END { print n + 0 }'
}
limit() {	# SECONDS CMD...: run CMD, kill it after SECONDS (fastboot can hang on a wedged USB link)
	local secs=$1; shift
	perl -e 'alarm shift; exec @ARGV' "$secs" "$@"
}

# Each run leaves ~120 MB of rebuildable images (payload, shim, ADT, push bundle); keep the newest
# 10 of each kind (PHONETEST_KEEP), never this run's, never logs or snaps.
keep=${PHONETEST_KEEP:-10}
for pat in '*-payload.bin' '*-shim.img' '*.adt' '*-push.bin'; do
	ls -t "$out"/$pat 2>/dev/null | tail -n +$(( keep + 1 )) | while read -r f; do
		case "$(basename "$f")" in "$name-"*|"$name.adt") ;; *) rm -f -- "$f" ;; esac
	done
done
free_gb=$(df -g "$out" | awk 'NR == 2 { print $4 }')
[ "${free_gb:-99}" -ge 10 ] || say "warning: $free_gb GB free on the disk holding $out"

if [ "$quick" = 1 ]; then
	say "quick kernel build"
	tools/build-xnu.sh --quick work/kbuild > "$out/$name-build.txt" 2>&1 || { tail -20 "$out/$name-build.txt"; exit 1; }
fi
kernel=work/kbuild/out/kernel.development.sweet
fw=(); [ -f work/fw/a630_gmu.bin ] && fw=(--gpu-fw work/fw/a630_gmu.bin)
[ -f work/fw/vendor/cs40l20.wmfw ] && [ -f work/fw/vendor/cs40l20.bin ] && fw+=(--haptic-fw work/fw/vendor)	# 0150
[ -f work/fw/wlan/wlanmdsp.mbn ] && [ -f work/fw/wlan/bdwlan-blueline.bin ] && fw+=(--wlan-fw work/fw/wlan)	# 0167
# 0186, 0190: the ADSP image for bluesnd>=2, which blueui (on by default) includes as bluesnd=4
case " $base $extra " in
*" bluesnd=0"*|*" bluesnd=1"*) ;;
*" bluesnd="*|*) case " $base $extra " in *" blueui=0"*) case " $base $extra " in *" bluesnd="*) adsp=1 ;; *) adsp=0 ;; esac ;; *) adsp=1 ;; esac
	[ "$adsp" = 1 ] && [ -f work/fw/audio/adsp.mdt ] && fw+=(--adsp-fw work/fw/audio) ;;
esac
case " $base $extra " in *" sweetfb_native=1 "*) fw+=(--canvas 1080x2160) ;; esac	# iOS draws the panel's own size
case " $base $extra " in *" bluecell=1 "*) fw+=(--baseband) ;; esac
case " $base $extra " in *" bluesns="[12]*) [ -f work/fw/slpi/slpi.mdt ] && fw+=(--slpi-fw work/fw/slpi) ;; esac	# 0294: the SLPI image
case " $base $extra " in *" sweettouchid="*) fw+=(--mesa) ;; esac	# /arm-io/mesa: Touch ID (0293)	# /baseband: the cellular CommCenter job (0238)
# /blueline-modemfs: the modem's MCFG files for TFTP (0241), from work/fw/modem/ro (a subset of the vendor
# image's /rfs/msm/mpss/readonly/vendor; tools/modem-fs.sh)
case " $base $extra " in *" bluecell=1 "*|*" bluegnss=1 "*) [ -d work/fw/modem/ro ] && fw+=(--modem-fs work/fw/modem/ro) ;; esac
python3 tools/mkadt.py --ufs --cpus 8 --iphone work/DeviceTree.d22ap.im4p "${fw[@]}" "$out/$name.adt" > /dev/null
python3 tools/mkpayload.py "$kernel" "$out/$name.adt" "$out/$name-payload.bin" --cmdline "$base $extra" > /dev/null
PATH=/opt/homebrew/opt/llvm/bin:/opt/homebrew/opt/lld/bin:$PATH p2-shim/build.sh "$out/$name-payload.bin" stock/boot.img > "$out/$name-shim.txt" 2>&1
mv p2-shim/out/shim.img "$out/$name-shim.img"
say "shim $out/$name-shim.img ($(shasum -a 256 "$kernel" | cut -c1-12) kernel), args: $extra"

if [ ${#pushes[@]} -gt 0 ]; then
	python3 tools/mkpush.py "$out/$name-push.bin" --name "$name" "${pushes[@]}" > "$out/$name-push.txt" ||
		{ cat "$out/$name-push.txt"; exit 1; }
	if ! adb devices | grep -q 'recovery$'; then
		# slot B's boot is LineageOS recovery: a plain restart lands there (docs/TESTING.md)
		say "getting the phone to recovery for the push"
		limit 10 fastboot devices | grep -q fastboot || { say "phone is neither in recovery nor in fastboot"; exit 1; }
		limit 15 fastboot getvar product > /dev/null 2>&1 ||
			{ say "fastboot sees the phone but it does not answer: replug the USB cable or hold Power + Volume Down"; exit 1; }
		limit 15 fastboot --set-active=b > /dev/null 2>&1 || true
		limit 15 fastboot reboot > /dev/null 2>&1
		for _ in $(seq 1 60); do adb devices | grep -q 'recovery$' && break; sleep 3; done
		adb devices | grep -q 'recovery$' || { say "no recovery after 3 min"; exit 1; }
	fi
	say "pushing $(grep -c '^  ' "$out/$name-push.txt") entries ($(( $(stat -f %z "$out/$name-push.bin") >> 10 )) KiB)"
	tools/iosfs-push.sh --payload "$out/$name-push.bin" >> "$out/$name-push.txt" 2>&1 ||
		{ cat "$out/$name-push.txt"; exit 1; }
fi

if adb devices | grep -q 'recovery$'; then
	say "phone in recovery: rebooting it to fastboot"
	adb reboot bootloader
fi
# ABL counts each RAM boot as a failed slot-B boot and eventually falls back to
# slot A (tap-free adb there too since 2026-11-19); re-marking B active resets its retry count.
for _ in $(seq 1 60); do limit 10 fastboot devices | grep -q fastboot && break; sleep 1; done
if ! limit 10 fastboot devices | grep -q fastboot; then	# fastboot would otherwise wait forever, silently
	say "phone not visible to fastboot after 60 s; if its screen shows fastboot, replug the USB cable (or hold Power + Volume Down)"
	exit 1
fi
limit 15 fastboot --set-active=b > "$out/$name-slot.txt" 2>&1 || say "warning: set-active=b failed (see $out/$name-slot.txt)"
say "RAM boot"
tools/fbboot.sh "$out/$name-shim.img" 3 > "$out/$name-fastboot.txt" 2>&1 || { cat "$out/$name-fastboot.txt"; exit 1; }

say "waiting for recovery (up to $wait min)"
end=$(( $(date +%s) + wait * 60 ))
boot_at=$(date +%s); last=$boot_at
until adb devices | grep -q 'recovery$'; do
	now=$(date +%s)
	if [ $(( now - last )) -gt 60 ]; then	# a 3 s loop that took over a minute: the Mac was asleep
		say "the Mac was asleep for ~$(( now - last )) s (USB unpowered): the phone may be in recovery unseen"
		end=$(( end + now - last ))	# the phone's own reboot timers kept running; give it back the time anyway
	fi
	last=$now
	if [ "$now" -ge "$end" ]; then
		n=$(mac_slept "$boot_at")
		[ "$n" -gt 0 ] && say "the Mac slept $n time(s) during this run (lid closed?): USB lost power, so this is not a phone hang"
		say "no recovery after $wait min (hung, still in iOS, or recovery unseen: check the phone's screen)"
		exit 1
	fi
	sleep 3
done
# raw PM8998 RTC count as recovery's kernel sees it, with the Mac's clock, for bluertc_offset
{ echo "mac $(date +%s)"; adb shell 'cat /sys/class/rtc/rtc0/name /sys/class/rtc/rtc0/since_epoch' 2>&1; } > "$out/$name-rtc.txt" || true
say "pulling the log"
tools/phone.sh log "$out/$name.txt" > /dev/null
grep -a -E "$grep" "$out/$name.txt" || say "no lines match '$grep'"
case " $extra " in
*" bluesnap="*|*" bluesnap_on_reboot="*|*" bluetouchscript="*)
	say "pulling the screenshots"
	tools/phone.sh snaps "$out/$name" || say "no screenshots"
	;;
esac
if [ "$end_in" = recovery ]; then
	say "done: $out/$name.txt; phone left in recovery"
else
	adb reboot bootloader
	say "done: $out/$name.txt; phone back to fastboot"
fi
