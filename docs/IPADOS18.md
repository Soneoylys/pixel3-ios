# iPadOS 18 bring-up

The [roadmap](../README.md#roadmap) calls for the seventh-generation iPad's
plain arm64 build. The bring-up branch uses the Wi-Fi model `iPad7,11`
(`J171AP`, Apple A10) and iPadOS 18.7.12 (`22H390`). The donor kernel reports
Darwin 24.6.0 and `xnu-11417.140.69.706.66~1/RELEASE_ARM64_T8010`.
The starting point for the kernel port is
[Apple's xnu-11417.140.69](https://github.com/apple-oss-distributions/xnu/tree/xnu-11417.140.69),
the matching public source family from macOS 15.6.

## Check the donor inputs

```sh
python3 tools/ipados18-donor.py inspect path/to/iPad_10.2_18.7.12_22H390_Restore.ipsw
```

The tool checks the build and the J171AP erase-install identity, then prints
the archive members. It checks the three original boot trust-cache members
against the SHA-384 digests in that identity's build manifest. Inspection
and extraction keep the original IMG4 payload containers. The OS and
SystemOS images are AEA-wrapped in this build.
Keep the original IPSW and extracted Apple files in local, ignored storage.

Extract the selected members to a new directory under `work/`. The extractor
keeps the archive contents as shipped, including the AEA wrappers.

```sh
python3 tools/ipados18-donor.py extract path/to/iPad_10.2_18.7.12_22H390_Restore.ipsw \
    work/donor-22H390
```

On macOS, use the DeviceTree member from that report to make an ADT:

```sh
python3 tools/ipados18-donor.py adt work/DeviceTree.j171ap.im4p work/blueline-j171ap.adt
```

The ADT uses the Pixel 3 GIC, CPU, framebuffer and UFS descriptions from
`tools/mkadt.py` with iPad product and display metadata. It defaults to one
core for bring-up. The canvas uses the Pixel's existing 1125×2250 pipeline.
The 22H390 SpringBoard Home Screen layout uses the display bounds and scale,
artwork subtype, home-button type and MobileGestalt's `DeviceClassNumber`.
MobileGestalt derives that class from the `hw.product` prefix.

The 22H390 SpringBoardHome lookup also reads
`SBHomeScreenScreenTypeOverride` through SpringBoardFoundation.
`D22` selects the iPhone X icon grid. SpringBoardHome reads that preference
only when `os_variant_has_internal_content("com.apple.SpringBoard")` is true.
The exported root seeds that preference in mobile's `com.apple.springboard`
domain. The exported boot image sets `bluesbphone=1`. On that boot path,
the kernel returns the internal-content variant to the signed 22H390
SpringBoard process using its original CodeDirectory hash. The donor still
reports the iPad device class. The preference selects the Home Screen grid.
SpringBoard startup, icon layout, and status-bar rendering require phone testing.
[Apple OS variant implementation](https://github.com/apple-oss-distributions/Libc/blob/main/libdarwin/variant.c)

The macOS root-image tool can assemble locally prepared OS, SystemOS and
AppOS disk images into the Blueline HFS+ layout. This mode keeps the donor's
build-specific settings. The donor tool selects the three image members
from the J171AP erase-install identity and uses `ipsw` to prepare the
AEA-wrapped images. The 22H390 OS, SystemOS and AppOS all mount as UDIF
images on macOS. [ipsw AEA guide](https://blacktop.github.io/ipsw/docs/guides/aea/)

```sh
python3 tools/ipados18-donor.py prepare-root path/to/iPad_10.2_18.7.12_22H390_Restore.ipsw work/root-inputs
sudo tools/mkiosroot.sh --ipados18 work/root-inputs/OS.dmg work/root-inputs/SystemOS.dmg \
    work/root-inputs/AppOS.dmg work/ipados18-root.img
```

For a root image with graphics and speaker support, pass
`--drivers GRAPHICS_DIR REDWOOD_BUNDLE` immediately after `--ipados18`.
Use the extracted `blueline-ipados18-graphics` artifact directory and the
`RedwoodAudio.driver` bundle from the speaker HAL build. This installs
the libraries and plugins and adds `backboardd` to the BlueMetal process
list. The full donor workflow builds these inputs at its own revision.

GitHub Actions assembled the 16 GiB HFS+ root from the full 22H390 restore
inputs. The workflow ran `fsck_hfs` and reopened the image to check the build
number, launchd, SpringBoard, ARM64 dyld cache links, five ARM64 driver
binaries and the BlueMetal opt-in for `backboardd`. The raw image remains on
the runner during verification.
[Full donor image build with drivers](https://github.com/Soneoylys/pixel3-ios/actions/runs/46333723311/job/141580355020)

## Build and pack the kernel

GitHub Actions built and uploaded `blueline-darwin24-development` and the
RedwoodAudio HAL from `af82bb5`. Both shim layouts passed. The downloaded
kernel packed with the J171AP device tree and Pixel GPU, WLAN, ADSP and
CS40L20 firmware.
[Kernel, shim and speaker HAL build](https://github.com/Soneoylys/pixel3-ios/actions/runs/46330897456)

CI also builds the production Pixel 3 shim with the iPadOS 18 handoff
fixture. [Production shim build](https://github.com/Soneoylys/pixel3-ios/actions/runs/46332255577/job/141564532997)
The stock-image job uses the real Darwin 24 kernel, J171AP tree, Pixel
vendor firmware and both DTBs from Google's Pixel 3 factory image. It
reopens the Android boot image and checks the embedded payload and stock
load parameters.
[Stock-based boot image build](https://github.com/Soneoylys/pixel3-ios/actions/runs/46503053501/job/142155270480)

Select the Darwin 24 `boot_args` layout when packing the kernel:

```sh
python3 tools/mkpayload.py work/kernel-ipados18 work/blueline-j171ap.adt \
    work/payload-ipados18.bin --boot-args ipados18 \
    --cmdline 'debug=0xc serial=3 cpus=1 keepsyms=1 rd=ufsroot0 ignition_level=1'
```

The stock donor kernel serves as an ABI reference. The payload expects an XNU
kernel built for the Pixel 3. The iOS 16 CLI defaults continue to produce
the original payload format. Use the QEMU harness to check both handoffs with
the stand-in kernel.

The stock-image CI job selects the upstream GPU, DPU and speaker settings
for a root image assembled with `--drivers`. It keeps one CPU enabled for
bring-up.

```text
bluegpu=8 bluegpu_mhz=710 bluegpu_dcvs=1 bluedpu_flip=1 sweetfb_noconsole=1 sweetfb_hz=60 bluesnd=4
```

The staged UFS and HFS+ root defaults to read-only. CI uses that mode for
the baseline diagnostic image. The provider-linked startup image passes
`ufsrw=1 rootrw=1` for the prepared Pixel `userdata` volume.
`ufsrw` enables partition-bounded block writes and `rootrw` mounts the
journaled HFS+ volume writable for `/private/var`. The donor job checks
the `/var` and `/tmp` links and the original mobile preference ownership
after reopening the root image.

## Export a matching flash image pair

Push an `ipados18-export-<short-commit>` tag to run both workflows on the
same commit. CI checks both stock DTBs and verifies that the sparse userdata
image expands to the assembled HFS+ volume. Download `boot.img` and
`userdata.img` directly from the GitHub Actions artifacts.
The complete userdata image replaces existing userdata when flashed.

Once the matching 22H390 userdata is installed, use
`ipados18-boot-<short-commit>` for kernel-only iterations.
That tag builds the kernel and packs and verifies the stock-DTB `boot.img`. Use the
existing userdata when the donor build, root layout and installed graphics
and audio interfaces are compatible with the kernel. A RAM boot with
`fastboot boot boot.img` leaves the installed boot image and userdata in
place. Build a new pair for a donor change or an incompatible root or
userspace driver change.

```sh
p2-shim/test/run-qemu.sh
p2-shim/test/run-qemu.sh 'testkernel ok' ipados18
```

## Bring-up and upstream updates

The Darwin 24 control target (`VMAPPLE`) built in GitHub Actions. The
workflow now builds the Blueline target (`SWEET`), staging the existing
machine configuration, device-tree platform expert, GICv3, timer, eight-core
PSCI startup, framebuffer console, UFS root transport and built-in HFS
registration. The source is the pinned `ios-sweet` stack and this project's
0100, 0101, 0106 and 0112 patches, adapted to the public Darwin 24 assembly and
pmap. SDM845 retains the iOS 16 OSM clock requests and coherent idle path.
The `ios-sweet` 0015 patch lets startup describe the trust-cache service as
unavailable when the standalone kernel has no AppleImage4 or AMFI provider.
Cache loads return unsupported and lookups return no match. Signed userland
startup remains a separate validation step. In the original donor files,
the CodeDirectory hashes for launchd, dyld and SpringBoard match entries in
the static Apple trust cache. The standalone kernel still needs a provider
to consume those caches. The kernel workflow stages the generic sparse-index
and early-initializer interfaces from the pinned XnuPrelink kit and checks
for both markers in the built binary.

`tools/ipados18-donor.py trust-bundle IPSW OUTPUT` packs the original
22H390 static, SystemOS and AppOS caches. AppOS carries the donor's Safari
and authentication helpers and occupies the third boot slot for the
Darwin 24 development kernel. The payload tool accepts the bundle with
`--boot-args ipados18 --trust-cache OUTPUT` and also accepts the earlier
two-cache bundle. CI checks the module extents and that the ADT points
to the original bytes below the lowest kernel segment. The donor root job also
checks ARM64 CodeDirectory hash membership for launchd, dyld, SpringBoard,
libmobileassetd, webpushd and AuthenticationServicesAgent after assembly.
It verifies that the sampled cryptex files are hard-linked into the root.

On macOS, `tools/ipados18-donor.py kernelcache IPSW OUTPUT` extracts the
hash-pinned 22H390 ARM64 kernel cache. The `prelink` command uses that
donor with the CTF-free native kernel and pinned XnuPrelink checkout.
The candidate selects AppleImage4, AMFI and their declared dependencies
with the donor's original executable bytes. CI builds a second stock-based
boot image with the boot trust caches, checks the embedded payload and both
stock DTBs, and records both boot-image hashes. Both expanded shim images
must fit the ABL image window observed in [the upstream boot log](LOG.md).
The shim restores the zero-filled tails of the original prelink segments
at their full mapped size.
Signed userland startup still needs device validation.
The staging script also carries upstream's load-based CPU governor,
including per-cluster idle accounting, touch and key boost and the optional
LMh thermal guard.
Upstream patch 0117 covers the repeated write-translation stall observed
in eight-core boots. `sdm845-fault-loop=1` enables it in development and
debug kernels. After 10,000 repeated successful faults at the same address,
the handler logs the hardware translation and invalidates that address from
the TLBs across cores. The one-core boot profile leaves the option disabled.
Upstream patch 0210 adds optional PSCI CPU suspend and the broadcast timer
that wakes a core for its next deadline. `bluecpu_idle=1` selects core
suspend and `bluecpu_idle=2` also permits platform-coordinated cluster
suspend. Patches 0211 and 0212 carry the panel sleep/wake votes and
`bluecpu_idle=3` OS-initiated cluster mode. The optional
`bluecpu_idle_ss` sleep votes arm only while the panel sleeps, and
cluster entry skips an active UFS command while the votes are armed.
`bluetimers=1` enables the upstream timer census. The stock boot profile
leaves these power experiments off pending device validation.
[Kernel build with basic CPU suspend](https://github.com/Soneoylys/pixel3-ios/actions/runs/46334960860/job/141573054810)

The staging script also carries the iOS 16 IOSurface and framebuffer
services, throttled CPU presentation, and the fitted panel path from patches
0046, 0056, 0061 and 0115. The included power and volume keys and FTM5 touch
path run through the upstream HID event services, including board polling
fallback, edge gestures and the TLMM interrupt. GitHub CI compiled these
drivers. The iPadOS 18 runtime ABI still needs validation.

The power sensor path uses the upstream PM8998 RTC, PMI8998 and MAX1720x
fuel-gauge readings, and the TSENS and PM8998 board thermal HID services.
The exported boot uses the upstream live fuel-gauge and LMh flags from
patch 0161 (`bluebatt=1 bluemax=2 bluelmh=1`).
The platform expert reads the product and target names from the donor tree.

The Wi-Fi path reuses the upstream modem firmware boot, GLINK/QRTR, RMTFS,
WLFW, radio and en0/Apple80211 services. Supply the Pixel vendor firmware
with `--wlan-fw DIR` when generating the donor ADT. The exported boot uses
the upstream `bluewifi=6 bluewifi_step=4 bluewifi_watch=0` flags. The firmware
path and iPadOS 18 Settings integration are pending device verification.
The fresh root uses upstream's `configd-prefs.py` to seed the `en0` Wi-Fi
service with IPv4 DHCP and automatic IPv6. The seed preserves an existing
preferences file and leaves host naming to iPadOS.
The 22H390 IO80211 framework uses the original get/set ioctl numbers and
requests a `0x8d8`-byte scan or current-network reply. The kernel emits that
layout with the existing fields at their original offsets and a larger
information-element area. It retains the `0x48c`-byte reply for older callers.
The hardware path reports the scan age in milliseconds and leaves the new
timestamp field zero until its clock convention is verified.

For a GNSS diagnostic boot, use `bluegnss=1` with `bluewifi=6 bluewifi_step=4`
and pass `--modem-fs DIR` with the Pixel vendor MCFG files prepared by
upstream's `tools/modem-fs.sh`. Patch 0241 serves those files read-only.
Patches 0266–0268 start a QMI LOC session and restart it after the modem
reaches the requested low-power mode. The upstream test kept the session
running without a satellite fix. The standard export leaves the GNSS
diagnostic off and sets `bluemodemsmem=0` to retain its Wi-Fi boot behavior.

Speaker playback uses the upstream RedwoodAudio HAL and
`/dev/redwood-audio`. The kernel stages the ADSP firmware, GLINK/APR transport,
QUAT TDM and both CS35L36 amps. It retains the upstream idle wakeup reduction
and the relocated DSP audio buffer. To prepare this path for device validation,
pass the Pixel vendor firmware directory with `--adsp-fw DIR` to the donor ADT
tool, install the CI-built `RedwoodAudio.driver` into
`/System/Library/Audio/Plug-Ins/HAL` on the root image, and use `bluesnd=4`.
The upstream CS40L20 driver exposes `/dev/bluehaptic` with
`bluehaptic=2` and the Pixel vendor firmware passed as `--haptic-fw DIR`.

The Adreno staging path carries the iOS 16 GMU, RPMh, SMMU, GPU memory
and submission code through the DPU display path. It includes SwapWait
completion tracking, the upstream fence-driven flip thread, IOSurface
holds for scanout, and lazy CPU cache maintenance. The framebuffer and
touch driver use the upstream 1125×2250 canvas, with IOSurface backing
allocations padded to four-row groups for direct Adreno rendering.
Non-BGRA surfaces keep their requested row stride. With local firmware
prepared by `tools/fetch-gpu-fw.sh`, pass `--gpu-fw` to the donor
ADT command to use the same GMU, SQE and ZAP checks as the iOS 16 tools.
The GPU pool uses the upstream carve-out below the kernel's DRAM range.
The driver reuses the write-combined overflow buffer pool and carries
IOSurface fences for user-pointer imports.
The `bluegpu_dcvs=1` boot argument enables the upstream GPU clock worker
and touch and key boost. The display stack also carries the upstream
brightness service and cached CPU composition for overlapping layers.
Upstream patches 0260–0262 publish the panel brightness in millinits and
the slider curve and calibration read by CoreBrightness. The donor's
CoreBrightness uses the two calibration properties. Slider behavior with
thermal management still needs device validation.
The 60 Hz vsync worker follows the panel's TE signal, and IOMobileFramebuffer
reports presentation timestamps using the upstream FrameInfo interface.
The 22H390 framebuffer client sends a 0x514-byte swap record to selector 5.
The kernel translates its swap ID, surface IDs, rectangles and layer mask
into the record consumed by the upstream CPU and DPU paths. The
0x46c-byte format remains accepted.
The 22H390 IOSurface client checks a `0x28`-byte limits reply when opening
the connection. It expects a `0xc68`-byte allocation and lookup result
with 64-bit geometry and `0x98`-byte plane records. The staged kernel
writes both layouts and keeps upstream's plane spacing,
single-release behavior and use counts. BlueMetal holds each submitted
surface through command buffer completion, allowing pools to avoid reusing
buffers while the GPU still references them.
The DPU's detached app layer uses its own drawable pool and only waits for
the previous buffers being replaced. The GPU clock floor follows active
swaps. The 22H390 display server's accelerated renderer creates a Metal
context. Its Metal framework still uses the plugin discovery properties
that the upstream BlueMetal path publishes. The iOS 16 EAGL window-server
hooks apply to that release's QuartzCore. The iPadOS 18 graphics workflow builds
the same Mesa and BlueMetal sources against the Blueline GPU ABI. The
pinned upstream AdrenoMetal frontend already implements the
`setResponsibleTaskIDs:count:` selector sent by QuartzCore on 22H390.
The display runtime still needs validation.
[Mesa, Turnip and BlueMetal build](https://github.com/Soneoylys/pixel3-ios/actions/runs/46328785042)

The plugin uses the existing installation paths
`/System/Library/Extensions/BlueMetal.bundle`, `/usr/lib/bluemetal.dylib`
and `/usr/lib/bluevk.dylib`. The upstream per-process opt-in controls which
processes get the Adreno-backed Metal device.

Merge `andyleenz/pixel3-ios:develop` into the iPadOS 18 branch as the iOS 16
port advances. With `upstream` pointing to `andyleenz/pixel3-ios`, preview
the merge from the iPadOS 18 branch before updating it:

```sh
git fetch upstream develop
git merge-tree --write-tree HEAD upstream/develop
```

Update `tools/stage-xnu18.py` for board changes that need Darwin 24 staging.
Keep the board fixes in the upstream patches. Verify both shim layouts after
changes to the shared loader.

The upstream merge through `1ec3077` includes the iOS 16 GNSS and Touch ID
work. The Darwin 24 build stages GNSS patches 0241 and 0266–0268. The later
GNSS and Touch ID patches remain in the shared iOS 16 patch stack. Bluetooth
discovery and pairing, the camera capture chain, and CommCenter integration
still need their Darwin 24 and 22H390 userland adaptations.

The owner's separate UniXNU Blueline port uses the same Darwin branch with
iPadOS 18.7.11. Its run logs can cross-check Pixel hardware and iPadOS ABI
details, especially GIC redistributor and framebuffer behavior. This branch
carries forward the iOS 16 code and optimizations through its existing shim,
drivers and patch stack.

Phone checks are deferred. After GitHub CI produces a Blueline kernel and
the donor root image is ready, check the first boot log, eight-core startup
and IPIs, writable storage and SpringBoard. Then compare touch, display and
GPU behavior against the iOS 16 port.
