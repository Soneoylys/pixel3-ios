# Roadmap (2026-11-27)

The areas not yet working, with the cheapest known route for each. Estimates assume the 1-3 min automated
boot test. These are plans, not results: the tracker and LOG.md record only what was shown.

| Area | Feasibility | Route | Effort |
|---|---|---|---|
| Camera | in progress | `/dev/blueline-camera` (0233) streams 30 fps; sensor frames reach apps (cam35); stock Camera app shows a live preview (cam40, 0247) and saves 4032x3024 HEIC photos (cam41: software HEVC encoder registered, single-frame stills); Photos lists them with a correct key image (highest bank bit 14, cam45); the viewfinder moves (surface seed bumped after GPU writes, am-0010; it looped 8 frames before). live with the real sensor (mem1); Photos' full-size view sharp (mem8) with correct colour to the edges (0994 plane overlap fix, mem11). Next: black Library grid on a new library, focus, video encode | hours |
| Thermals to thermalmonitord | done (default on) | 0235 + 0237 board thermistors + 0245: on by default, thermalmonitord's job kept; therm9/10: nominal pressure at idle; therm11: pressure 30 (critical) under 8-thread load, LMh holds the die at 56-69 C. Left: calibration (critical at 43 C board), pressure falling after load | - |
| Wi-Fi 5 GHz | needs a reference | ruled out: second rail (stock DT has ch0 only), board data, regulatory (firmware allows ch 36), ath10k pdev params (0236). Next: WMI trace from Android/Linux on this phone to diff; radio in the default boot | 1-2 days |
| Cellular control, SMS | deferred (2026-11-27) | 0238-0240 (`bluecell=1`): ABM boots the modem (cell4), CommCenter talks QMI to it (UIM, NAS, WDS, DMS); card status reads "SIM absent". Next: SIM detected, NAS registration, SMS | 2-4 days |
| Mobile data | more work | IPA v3.5.1 + GSI (Linux `drivers/net/ipa` has SDM845) | +4-6 days |
| Bluetooth | in progress | WCN3990 on a GENI UART (FIFO mode), init as Linux `btqca.c` / `hci_qca.c` (GPL: reimplement or keep in userland). Bring-up plan: [bluetooth.md](bluetooth.md) (2026-11-29); controller up (0255/0256, mem19-20): /dev/bluebt plus userland `btup` load the stock rampatch and NVM at 3.2 Mbaud in ~1 s; HCI Reset works, firmware reports 5.0. bluetoothd connected (0257 + `btup --bridge`, mem21-22, ported from ios-redfin): init completes, powered on, LE scan receives advertisements after two WCN3990-specific fixes (legacy-only LE, public own address). Settings > Bluetooth on and discoverable (mem27: MobileGestalt `bluetooth` answered true in the cache, `tools/mgcache.py`); RX through the SE6 interrupt into a ring (0258), no lost bytes under scan load. Classic paging and inquiry work: Settings lists a discoverable Mac (mem30-31, `btup --probe`); pairing with it is stored across a reboot (mem32). Per-phone BD_ADDR set from the boot-args (mem60: shim derives it from the serial, btup sends 0xFC14); 0264 fixed intermittent rampatch write timeouts. On by default since 0265 (mem61). Next: audio. UniXNU/QcaBluetooth (fa52814) is WCN7850 on iPadOS 27 with Linux code in its kernel and a patched bluetoothd; reusable as design (UART.SK pipe, BlueTool XPC stand-in, Type0 capabilities), not as code; iOS 16 bluetoothd transport still to check | 2-4 days |
| Sensors / CoreMotion | heaviest | iOS side known (0135 HID usages); hardware behind the SLPI: boot it (0186 loader), FastRPC sensor registry (never write persist), QMI sensor client | ~1 week |
| Auto-brightness | after sensors | ALS over the same SLPI stream to HID (0xff00/4) | +0.5 day |
| Microphone | hard-ish | SLIMbus NGD + WCD934x + AFE TX port, input stream in the audio HAL | 3-5 days |
| Video decode | works (software) | `tools/camera/vtdec` (mem9): VTDecompressionSession, software decoders, async: H.264 720p 110 fps, 1080p 51 fps; HEVC 1080p 65 fps (sync: 17 / 11 / 35). Left: playback in apps (AVPlayer) | - |
| Video encode | in progress | iOS's own unregistered software encoders (no OpenH264): H.264 (FaceTime's encoder in VideoProcessing) in-process: 640x480 ~70 fps on one core, decodes back; drops the first 19 frames, 720p only ~5 fps (mem18). HEVC works but is CPU-bound at 1.6 fps at 720p. Venus hardware driver: 1-2 weeks | 1-2 days |
| GPS | in progress | 0266 (`bluegnss=1`, modem up with `bluewifi=6 bluewifi_step=4`): kernel QMI LOC client; Register Events, standalone mode, periodic session and time injection all accepted (gps1-2). gps2: one session ran ~4 min and timed out with no satellites and no NMEA/SV indications; the phone has a sky view; the modem now reaches DMS low power and the session restarts there, but in 30 min it tracks no satellites (gps4-9, 0267-0268). Then: a /dev node with the fix, a userland feeder for locationd | 2-4 days |
| Suspend / battery | hard | every subsystem must vote down so the AOP sleeps (floor 200 mA vs 176 mA recovery) | days-week |
| Calls, hotspot | hard | need mic + ADSP voice; data + AP mode | weeks |
| Passcode | works (`bluepasscode=1`) | 0246: set, lock at display off, keypad, unlock (passcode7). 0253 + 0254 (`bluepasscode=2`): saved in keybagd's systembag.kb, restored at boot, phone starts locked, lock-screen unlock works (mem14). Left: default on; Settings' set path (keypad drops scripted taps) | 0.5 day |
| Touch ID (rear fingerprint) | works | TrustZone side works (fpc1-3, 0273 `/dev/pmem` + 0274 GPIOs, `tools/qsee` from ios-redfin): cmnlib64 + the stock FPC TA (`fingerprint`, app 2) load, sensor init answers, finger-detect arms; sensor-init reliable since 0292 (pmem buffers write-combined: cached aliases caused XPU violations that parked cpu0; 50/50); a real finger enrols and matches (fpc38: gatekeeper HAT -> authorize_enrol, 8 touches, identify 2/3). iOS side runs (ti1): SweetMesa persona (0293), the iPhone 8 `libBKDM1` relinked (`tools/bkdm-relink`), biometrickitd opens AppleBiometricServices, catacomb loads, BiometricKit reports Touch ID capable; a finger enrols in Settings and unlocks the lock screen (ti2). Open: lock-screen glitches, keymaster-verified matches | 1-2 days |
| Face ID, Apple Pay, NFC, USB host | not worth it | no Secure Enclave / TrueDepth (Face ID: Touch ID above instead) | - |

Also: memory pressure is normal with Camera open since 0248 (XNU 3.3 GiB, was 2.2 GiB; warning before), but
Photos' thumbnail job still does not run; overnight soak (wired memory, BO pool, daemon restarts); battery shows charging after unplug; app
reinstall does not work.

## Order

1. Overnight soak (the L23A test is moot: stock DT has one 3.3 V rail).
2. Camera sensor frames in apps, then Photos.
3. Thermals.
4. 5 GHz, radio in the default boot.
5. Cellular control plane.
6. Bluetooth.
7. Sensors (after QRTR/FastRPC nodes, below).

## Tooling

- QRTR and FastRPC device nodes: run existing Linux userland daemons (hexagonrpcd, libssc, qmi tools) as
  processes and iterate without rebooting; GPL code stays out of the kernel.
- A Linux boot on this phone as reference: regulator/clock summaries, WMI/HCI/QMI traces to diff.
- A boot-arg that logs each process's `IOServiceMatching` dictionaries and missed property reads.
- Shared bases: HID sensor service, firmware loader (ADSP, SLPI, Venus), GENI serial engine.
- One default config and a smoke matrix (boot, Wi-Fi join, tone, app launch, Metal, camera) per push.

## Camera review notes (advisor review of 0233 and bluecam, 2026-11-26)

Done: handlers called without `st.lock`; pool capped (allocation threshold); RAW conversion through tables;
`dev_bad` reset on a clean frame; 0994 dropped (`ml_io_map_unmappable` maps from `kernel_map`); WM0 address
check logs a done the model missed.

Open:
- Keep the cacheable ring read-only to the CPU: a kernel write would need a clean before the buffer is queued.
- Missed buf-done: if the address check fires, pop `round(gap / period)` queue entries (or follow WM0's address).
- One reader only: `dev_given` is global and the node is 0666; a second opener takes frames.
- camdev10/11 checked only header sequence: dump one frame (PGM) with the lens uncovered and a moving object
  to prove the ring and cache path.
- Time the copy alone (camtest sleeping 40 ms between reads); 32 ms a read may be the frame wait.
- Formats: the source has 1008x756 cells; offer 1280x720 / 640x480 rather than 1080p-12 MP, or the CPU
  conversion will not keep 30 fps.
- `ExposureTime` metadata should be `exposure_lines * line_ns`.
- EIO ends the frame thread with `st.running` still set and no fallback.
- If frames stop after the first: next suspects are the preview sink and a 420f to BGRA transfer wanting a
  hardware scaler. CamHello switches for no preview layer, 420f, smallest preset.
- Keep the debayer in userland on the CPU; NEON or an mmap of the ring only if profiling asks for it.
