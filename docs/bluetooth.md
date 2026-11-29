# WCN3990 Bluetooth on blueline: bring-up research (2026-11-29)

Sources read: Linux master (fetched 2026-11-29) `drivers/bluetooth/hci_qca.c`, `btqca.c`, `btqca.h`,
`drivers/tty/serial/qcom_geni_serial.c`, `drivers/soc/qcom/qcom-geni-se.c`, `include/linux/soc/qcom/geni-se.h`,
`drivers/power/sequencing/pwrseq-qcom-wcn.c`; local DT copies
`pixel3-ios-usb/linux/sdm845-google-common.dtsi`, `sdm845.dtsi`, `gcc-sdm845.c`; stock vendor.img
(`work/fw/ota/vendor.img`); iOS 16.7 (20H392, D22) `/usr/sbin/bluetoothd` and `BlueTool` strings
(mounted `/Volumes/SydneyUpdate20H392.D22D221OS`); `work/ref/QcaBluetooth` (UniXNU, WCN7850, iPadOS 27).
Nothing was copied from GPL code into the repo; the facts below are protocol/register descriptions.

## 1. Power-on and setup sequence

### DT (mainline, sdm845-google-common.dtsi)
- `wcn3990-pmu` (power sequencer, `pwrseq-qcom-wcn.c`): vddio = `vreg_s4a_1p8` (S4A 1.8 V), vddxo = `vreg_l7a_1p8`
  (1.8 V), vddrf = `vreg_l17a_1p3` (1.304 V), vddch0 = `vreg_l25a_3p3` (3.3-3.312 V in mainline; Google's DT uses
  3.104-3.312 V, LOG 2026-11-26). No vddch1, no clocks, no enable GPIO in this node.
- `&uart6 { pinctrl-0 = <&qup_uart6_4pin>; bluetooth { compatible = "qcom,wcn3990-bt"; ... max-speed = <3200000>; } }`.
- These are the same rails 0168 (`bluewifi=5`) already votes for Wi-Fi (L7a, L17a, L25a, RF_CLK2). S4A is
  always-on on SDM845. So with the Wi-Fi rails up, the BT side needs no new regulator work. XO for the chip is
  RF_CLK2 (already voted).
- Regulator loads in `hci_qca.c` `qca_soc_data_wcn3990`: vddio 15 mA, vddxo 80 mA, vddrf 300 mA, vddch0 450 mA
  (HPM mode, which 0168 already requests).
- pwrseq order (`pwrseq_qcom_wcn3990_unit_data`): vddio, then the other rails (bulk), then clock (none here);
  `pwup_delay_ms = 50` after enable.

### Power pulse and baud (hci_qca.c `qca_regulator_init`, `qca_send_power_pulse`)
WCN3990 has no BT_EN pin. An external circuit on the host TX line decodes single bytes at a specific baud:
1. Rails on (and 50 ms).
2. Host UART to **2400 baud**, flow control off (RTS deasserted), flush TX, send **0xC0** (power-off pulse) and
   wait until it has gone out, then 1-10 ms.
3. Host UART to **115200** (init speed), send **0xFC** (power-on pulse), wait until sent, **100 ms**.
4. Close/reopen the port (Linux does this to resync RTS/CTS), then hardware flow control on.

### HCI setup (hci_qca.c `qca_setup`, btqca.c `qca_uart_setup`)
Transport is H4 (type byte 0x01 cmd, 0x02 ACL, 0x03 SCO, 0x04 event) plus Qualcomm IBS bytes (below).
1. **Version read** (`qca_read_soc_version`), at 115200: `01 00 FC 01 19` (opcode 0xFC00 EDL_PATCH, sub-cmd
   0x19). For WCN3990 the reply is a vendor event: `04 FF <len> 00 02 <product_id:4> <patch_ver:2> <rom_ver:2>
   <soc_id:4>` (little endian; cresp 0x00, rtype 0x02 EDL_APP_VER_RES_EVT; 14 bytes of params). Linux checks
   soc_id and rom_ver nonzero. Expected soc_id `0x4001xxxx`/`0x4003...` (uncertain: not yet read on this phone).
2. **Baud change** (`qca_set_speed(OPER)` / `qca_set_baudrate`): flow control off, send `01 48 FC 01 <idx>`
   (opcode 0xFC48) with idx from `enum qca_baudrate` (115200=0, 3000000=0x0E, 3200000=0x11), wait until sent,
   1-10 ms, switch host UART to the new rate, flow control on, then wait (100 ms timeout) for a vendor event
   (0xFF) sent at the **new** rate and drop it. There is no Command Complete for this command on WCN3990.
   Proto default oper_speed is 3000000; blueline DT `max-speed` is 3200000 (both work on the GENI clock, see 3).
3. **Rampatch download**: `qca/crbtfw%02x.tlv`, where `rom_ver` byte = ((soc_ver & 0xf00) >> 4) | (soc_ver & 0xf)
   and soc_ver = soc_id << 16 | rom_ver16. Blueline ships only `crbtfw21.tlv`, so expect rom byte 0x21.
   The whole file (TLV header included) is sent in **243-byte segments**:
   `01 00 FC <seg+2> 1E <seg> <seg bytes>` (EDL_PATCH_TLV_REQ_CMD 0x1E). Ack handling depends on the patch
   header's `download_mode`: 0 = every segment acked by VSE `04 FF 03 00 04 <result>` (+ Command Complete);
   crbtfw21.tlv has **download_mode 3 (QCA_SKIP_EVT_VSE_CC)**: no ack per segment, only the last segment (the
   short one, or the last full one) is sent in "wait for VSE" mode. 204012 bytes -> 840 segments.
4. 10 ms delay.
5. **NVM download**: `qca/crnv%02x.bin` (`crnv21.bin`, 4604 bytes, 19 segments), same segment command. NVM
   download mode is 0, so every segment is acked by VSE rtype 0x04. Before sending, Linux edits tags in place
   (`qca_tlv_check_data`): tag 17 (HCI transport) data[0] |= 0x80 (in-band sleep on) and data[2] = baud index;
   tag 27 (deep sleep) data[0] |= 0x01.
6. WCN3990 gets MSFT opcode 0xFD70 (host-side only, no command).
7. **HCI_Reset** (`01 03 0C 00`) -> Command Complete.
8. `qca_check_bdaddr`: HCI Read BD_ADDR (0x1009); if it equals the NVM default, the address must be set:
   EDL_WRITE_BD_ADDR **0xFC14** with the 6-byte address (byte-swapped relative to bdaddr_t, see `qca_set_bdaddr`).
   Pixel source of the real address: uncertain (likely bootloader cmdline / persist; check LineageOS
   `/proc/cmdline` for `androidboot.btmacaddr`).

### IBS (in-band sleep, hci_qca.c)
Single bytes on the wire outside H4 frames: 0xFE SLEEP_IND, 0xFD WAKE_IND, 0xFC WAKE_ACK. Controller sends 0xFD
to wake the host -> host must answer 0xFC. Before host TX when the controller is asleep, host sends 0xFD and
waits for 0xFC. Linux keeps IBS off during patch download and turns it on after setup. crnv21.bin already has
tag 17 data[0] = 0x82 (bit 7 set) and tag 27 = 0x01, so IBS and deep sleep are on by default after NVM.
For a first driver: either implement the three-byte state machine (small) or clear bit 7 of tag 17 data[0] and
tag 27 before sending. Whether clearing disables IBS cleanly is **unverified** (Linux only ever sets it).

### Stock NVM / patch parsing (local, not in git)
- `crbtfw21.tlv` header: type 1, len 204008; total 203752, data 203728, format 1, signature 2,
  download_mode 3, product_id 0x000a, rom_build 0x0201, patch_version 0x0002, entry 0x000209e4.
- `crnv21.bin`: outer type 4 (4600), set type 2 (3592 bytes): tag 2 (BD_ADDR default `00 07 74 21 90 39`),
  tag 17 `82 01 11 08 04 0a 28 02 15` (data[2] = 0x11 = 3.2 Mbaud already), tag 27 `01`; then a type-3 set
  (1000 bytes, Linux ignores it but sends it, since the whole file is streamed).

## 2. Firmware files
- Stock vendor image `/vendor/firmware/crbtfw21.tlv` (204012 B, sha1 a5745cfe...) and `/vendor/firmware/crnv21.bin`
  (4604 B, sha1 aa3cbbc6...). Only rev 21 is present; other names (20/30/32/32u) appear only as strings in libs.
  Extract with `/opt/homebrew/opt/e2fsprogs/sbin/debugfs -R "dump /firmware/crbtfw21.tlv out" work/fw/ota/vendor.img`.
  Same names exist in linux-firmware (`qca/crbtfw21.tlv`, `qca/crnv21.bin`) under the Qualcomm redistribution
  licence; the Pixel NVM may differ (board calibration), so prefer the vendor copy.
- Format: not documented by Qualcomm. The Linux structs in `btqca.h` (`tlv_type_hdr`, `tlv_type_patch`,
  `tlv_type_nvm`) are the de facto description and are enough: the host never interprets the patch, it only
  streams the file and edits NVM tags.
- Delivery to the kernel: same route as `wlanmdsp.mbn` (ADT blob via `mkadt`) or pushed file read by a user
  helper; blobs stay out of git.

## 3. GENI UART6 on SDM845
- `uart6: serial@898000`, size 0x4000, QUP wrapper 0 (QUPV3_ID_0, wrapper base 0x8c0000) SE6.
  Interrupt GIC SPI 607 (level high). Clock `GCC_QUPV3_WRAP0_S6_CLK`: branch enable vote `0x5200c` bit 16, halt
  reg 0x17750; RCG `gcc_qupv3_wrap0_s6_clk_src` cmd_rcgr **0x17754** (DFS-capable, `gcc_dfs_clocks`). Also the
  wrapper AHB clocks (same votes as touch SE2: 0x5200c bits 6/7) and CX power domain/interconnect votes.
- Pins (`qup_uart6_4pin`): GPIO45 CTS (pull-down), GPIO46 RTS, GPIO47 TX (drive 2 mA, no bias), GPIO48 RX
  (pull-up), all function `qup6`. The TLMM func number for qup6 on these pins needs reading from
  `pinctrl-sdm845.c` (not checked here; likely 1).
- Linux mainline uses FIFO mode for the console data and **SE DMA** for `qcom,geni-uart` (`qcom_geni_uart_data`).
  FIFO is fine at 3 Mbaud with an IRQ; SE DMA (not GPI) is the faster option later. SE2's problem (FIFO
  interface disabled, GPI-only, LOG) must be checked for SE6: read `GENI_IF_DISABLE_RO` (0x064) bit 0 and
  `DMA_IF_EN_RO` (0xe20). Android's Pixel 3 kernel drove BT with `msm_geni_serial` in FIFO/SE-DMA mode, so FIFO
  is probably enabled (uncertain until read).
- SE firmware: `GENI_FW_REVISION_RO` (0x068) bits 15:8 = protocol; 2 = UART. On SDM845 the SE firmware is loaded
  by the boot chain (XBL/TZ QUP config), not by Linux (`geni_load_se_firmware` only runs when protocol reads
  invalid, a newer-SoC path). Expect 2 on SE6; verify with one read. If it reads 0 the boot chain did not load it
  and that is a blocker (uncertain path: ABL/XBL may only configure SEs Android uses, which includes BT).

### Minimal FIFO-mode programming (order as `qcom_geni_serial_port_setup` + `geni_se_init` + `set_termios`)
Offsets from SE base 0x898000:
1. Clocks on (vote bit 16, wrapper AHB), RCG to a rate (below), `SE_GENI_CGC_CTRL` (0x28) |= 0x7F,
   `SE_DMA_GENERAL_CFG` (0xe30) |= 0xF, `GENI_OUTPUT_CTRL` (0x24) = 0x7F, `GENI_FORCE_DEFAULT_REG` (0x20) = 1.
2. Clear IRQs: `SE_GSI_EVENT_EN` (0xe18)=0, M/S IRQ_CLEAR (0x618/0x648)=~0, DMA TX/RX IRQ_CLR (0xc44/0xd44)=~0;
   `SE_IRQ_EN` (0xe1c) |= GENI_M|GENI_S|DMA_TX|DMA_RX (0xF); `SE_GENI_DMA_MODE_EN` (0x258) bit0 = 0 (FIFO).
3. Packing 8 bits x 4 per word, LSB first: TX/RX_PACKING_CFG0 (0x260/0x284) = **0x4380E**, CFG1 (0x264/0x288) =
   **0xC3E0E**; `SE_GENI_BYTE_GRAN` (0x254) = 0. (Computed from `geni_se_config_packing(8, 4, false)`.)
4. `SE_GENI_RX_WATERMARK_REG` (0x810) = 2 words, `SE_GENI_RX_RFR_WATERMARK_REG` (0x814) = rx_fifo_depth - 2
   (depth from `SE_HW_PARAM_1` 0xe28; Linux helper `geni_se_get_rx_fifo_depth`, typically 16 or 32).
5. `SE_UART_RX_STALE_CNT` (0x294) = 10 * 16 = 160 bit times.
6. Line: `SE_UART_TX_WORD_LEN` (0x268) = 8, `SE_UART_RX_WORD_LEN` (0x28c) = 8, `SE_UART_TX_STOP_BIT_LEN`
   (0x26c) = 0, parity regs 0x25c/0x2a4/0x280/0x2a8 parity bits clear. Flow control: `SE_UART_TX_TRANS_CFG`
   bit 1 (UART_CTS_MASK) = 0 for hardware CTS, 1 to ignore CTS; RTS: `SE_UART_MANUAL_RFR` (0x2ac) = 0 for
   automatic, `BIT31|BIT1` to force "not ready" (this is what "flow control off" means for the power pulses).
   `SE_UART_LOOPBACK_CFG` (0x22c) = 0.
7. Baud: SDM845 QUP is below v2.5, so oversampling 32. Need SE clock = baud * 32 / div.
   `GENI_SER_M_CLK_CFG` (0x48) and `GENI_SER_S_CLK_CFG` (0x4c) = (div << 4) | 1; `SE_GENI_CLK_SEL` (0x7c) =
   DFS level index. GCC table (`ftbl_gcc_qupv3_wrap0_s0_clk_src`) gives exact rates:
   - 2400: 7.3728 MHz / 96 (div fits 12 bits)
   - 115200: 7.3728 MHz / 2
   - 3000000: 96 MHz / 1
   - 3200000: 102.4 MHz / 1
   With DFS the bootloader programs perf levels in the RCG's DFSR registers and CLK_SEL picks one; simplest for
   us is what the touch test did: program the RCG (0x17754 CMD, +4 CFG, M/N/D) directly to one rate and leave
   CLK_SEL 0. Changing between 2400/115200 and 3 Mbaud then means two RCG rates (7.3728 MHz and 96/102.4 MHz),
   or one at 102.4 MHz isn't divisible to 115200 well (889 -> 0.03 % error, acceptable; 2400 needs div 1333,
   too large for the 12-bit field). Plan: 7.3728 MHz for pulses/init, then 96 or 102.4 MHz.
8. RX: `SE_GENI_S_CMD0` (0x630) = 1 << 27 (UART_START_READ, params 0), enable S IRQ (0x644) bits 26
   (RX watermark) and 27 (RX last/stale). On IRQ: read `SE_GENI_RX_FIFO_STATUS` (0x804): word count bits 24:0,
   bit 31 = last word partial, bits 30:28 = valid bytes in it; pop words from `SE_GENI_RX_FIFOn` (0x780);
   clear S status (0x648).
9. TX: `SE_UART_TX_TRANS_LEN` (0x270) = n bytes, `SE_GENI_M_CMD0` (0x600) = 1 << 27 (UART_START_TX), write
   ceil(n/4) words to `SE_GENI_TX_FIFOn` (0x700) while `SE_GENI_TX_FIFO_STATUS` (0x800) has room (set
   `SE_GENI_TX_WATERMARK_REG` 0x80c = 2 and use M IRQ bit 30 for refill), wait for M_CMD_DONE (0x610 bit 0),
   clear 0x618. "wait until sent" for the pulses = M_CMD_DONE plus `SE_GENI_STATUS` (0x40) bit 0 clear.
10. Debug: `SE_GENI_IOS` (0x908) bit 1 = CTS in (low = asserted), bit 0 = RX line level.

## 4. iOS 16 side
iOS 16.7 (20H392) bluetoothd strings show two transports:
- **Serial TTY**: tries `/dev/cu.bluetooth` then `/dev/uart.bluetooth` ("No valid serial port found (tried
  cu.bluetooth and uart.bluetooth)"); also `/dev/btwake`, `/dev/uart.log`; BlueTool has `/dev/btpoweroff`,
  `/dev/btreset`, `/dev/btwake`, `-d <device>`, `-b` baud, `-s` sleep mode (0x09 = H5), `BT_UART`,
  `com.apple.uart.bluetooth`.
- **Skywalk**: "Device supports Skywalk Path", kernel control `com.apple.uart.sk.bluetooth`, nexus
  provider/channel ("skywalk channel slotlen/rxslots/txslots"), `IOAOSSKYGETCHANNELUUID`, `BM3UART os_channel_sync`.
  This is what UniXNU/QcaBluetooth implements for iPadOS 27 (`src/qbt_transport.c`, APSL): `ctl_register`
  of `com.apple.uart.sk.bluetooth` (SOCK_STREAM); setopt 0x800c5414 (IOAOSSKYSETCHANNELSPEC, 12 bytes:
  buf size, rx slots, tx slots) creates a kernel nexus; getopt 0x40105412 returns the nexus UUID, 0x400c5413 the
  spec, TIOCGETA/TIOCSETA (0x40487413/0x80487414) carry termios (8N1, CRTSCTS, the operating speed). Payload is
  raw H4 bytes in slots.
- Device tree / registry: bluetoothd reads `transport-encoding`, `transport-speed`, `local-mac-address` from
  IODeviceTree and looks up `AppleBluetoothModule`; `AppleConvergedIPCInterface`/`AppleConvergedTransport.dylib`
  are the PCIe/ACIPC path for newer Apple chips (not ours). QcaBluetooth publishes `/arm-io/bluetooth` with
  transport-encoding 1 (H4, inferred) and transport-speed 3200000 as 4-byte LE, plus a `bluetooth` IOService.
  "BCSP Transport not supported - Setting to USB" suggests encoding values for H4/BCSP/USB; exact enum for iOS 16
  is unverified.
- Chip init: stock bluetoothd/BlueTool expects a Broadcom (BCM4350... strings, vendor HCD download) or Apple
  chip. QcaBluetooth needed (a) the kernel to finish all Qualcomm init before exposing the transport, (b) a
  BlueTool stand-in (`userland/BlueTool.c`, XPC service `com.apple.BlueTool`) because bluetoothd asks BlueTool to
  power/boot the chip, (c) a bluetoothd binary patch forcing "controller type 0" (generic, no Apple vendor
  commands) and (d) a capability library (`Type0.c`, BSD-3) built from HCI Read Supported Commands / LE Features.
  All of that is iPadOS 27 arm64e specific; offsets do not carry to the iOS 16 binary. Design carries over.
- Other public work: none found that runs iOS bluetoothd on a non-Apple controller besides UniXNU. Old iPhone
  wiki notes BlueTool opening `/dev/cu.bluetooth` at 115200 (iPhone OS era). Web search found nothing on iOS 16.
- Which path iOS 16 bluetoothd picks (TTY vs Skywalk) for a D22 device tree: undecided from strings alone. The
  TTY path (`/dev/cu.bluetooth`, a plain character device or IOSerialFamily BSD node) is less kernel work than a
  Skywalk nexus; disassembling the selector around "Device supports Skywalk Path" is the next step.

## Result: first milestone (0255, `bluebt=1`, mem19, 2026-11-29)
Worked on the first boot. RCG 0x17754 had DFS off (DFSR 0x8020) and CFG 0x100000; programmed directly to 7.3728 MHz
(CFG 0x2601), branch on. GPIO 45-48 were GPIO function before (cfg 0x1/0x1/0x3/0x1). SE6: firmware 0x20a (protocol
2, UART), IF_DISABLE 0 (FIFO usable), HW_PARAM 0x20202864/0x20204900 (RX FIFO 32 words), QUP 0x10010000 (v1.1,
oversampling 32). After the pulses, CTS clear to send, and:
- version read -> `04 FF 0E 00 02 0A000000 0100 0102 14020140`: product 0x0a, patch 0x0001, ROM 0x0201, SoC
  0x40010214 (firmware crbtfw21.tlv / crnv21.bin), then a Command Complete with opcode 0x0000 (as Linux expects
  for WCN3990).
- HCI Reset -> `04 0E 04 01 03 0C 00`.
- Read Local Version -> `04 0E 0C 01 01 10 00 08 0000 08 1D00 ...`: HCI 0x08 (4.2), LMP 0x08, Qualcomm (0x001D).
The probe's reads stop at a byte count, so replies spill into the next read; the next step needs an H4 parser.

## Result: controller up (0256 `/dev/bluebt` + `tools/bt/btup`, mem20)
3.2 Mbaud change answered by vendor event `ff 02 92 01`; rampatch 840 segments in 926 ms (mode 3, last acked); NVM
19 segments, stock file unedited; HCI Reset OK; Read Local Version after patch: HCI/LMP 9, subversion 0x2be. BD_ADDR
reads the NVM default 39:90:21:74:07:00. After setup the controller sends IBS sleep (0xFE).

## Result: bluetoothd connected (0257 + `btup --bridge`, mem21-22)
Ported from ios-redfin: kernel control com.apple.uart.bluetooth and /dev/cu.bluetooth piped to /dev/btbridge,
"bluetooth"/"marconi-bt" nubs with the D22AP node's properties, an AppleOLYHAL stand-in, the Skywalk pipe
privileges; BlueTool replaced by `tools/bt/bluetool` (answers boot/init with result 0); bluetoothd gets
`BT_HCI_TRANSPORT=H4BC:POSIX:com.apple.uart.bluetooth,3000000` (`tools/launchd-build.py --bluetooth`).
- bluetoothd's init: 76 commands (Reset, reads, event masks, name, EIR, Broadcom vendor commands answered or
  fixed by the bridge), then "Power state changed: PoweredOn" and an LE scan request.
- WCN3990 enforces the Bluetooth 5 legacy/extended split: after LE Read Periodic Advertiser List Size (0x204a),
  0x2007/0x200b/0x200c returned Command Disallowed. Fix: LE features bits 12-13 cleared, 0x204a answered locally.
- Set Scan Enable then returned 0x12: own address type random with no random address set. Fix: random -> public
  in 0x200b/0x2006.
- Result: scan enable succeeds, advertising reports flow (8454 controller packets in ~50 min). bluetoothd 3% and
  btup 0.8% of a core while scanning.

## 5. Recommended first milestone
**"Version read + HCI Reset + Read Local Version over UART6 from a kernel test, at 115200, no firmware."**
Most of WCN3990's ROM answers HCI without the patch (Linux sends the 0xFC00/0x19 version read before any
download), so this proves rails, pulse, GENI, pins and H4 framing in isolation.

Steps (one patch, `bluebt=1`, polled first like `bluetouch=1`):
1. Reuse 0168's RPMh votes (L7a, L17a, L25a, RF_CLK2); add an S4A check only if it is not always-on.
2. TLMM: GPIO45-48 to function qup6 with the DT bias/drive.
3. GCC: vote 0x5200c bit 16 (+ wrapper bits 6/7 if not already), RCG 0x17754 to 7.3728 MHz. Read and log
   `GENI_FW_REVISION_RO` (expect proto 2), `GENI_IF_DISABLE_RO`, `QUPV3_HW_VER_REG` (wrapper 0x8c0000 + 4),
   `SE_HW_PARAM_0/1`. Stop if proto is not 2 or FIFO is disabled.
4. SE init in FIFO mode as in section 3 (packing, watermarks, 8N1, CTS ignored, RTS forced not-ready).
5. Divider for 2400 (div 96), send 0xC0, wait CMD_DONE, 10 ms. Divider for 115200 (div 2), send 0xFC, 100 ms.
   Release RTS (MANUAL_RFR = 0), enable CTS (TX_TRANS_CFG bit 1 = 0). Log `SE_GENI_IOS` CTS before/after
   (CTS asserting after the pulse is the first sign of life).
6. Start RX (S_CMD0), poll RX FIFO. Send `01 00 FC 01 19`; expect `04 FF 0F 00 02 ...` (log product, patch,
   rom, soc_id). Send `01 03 0C 00` (expect `04 0E 04 01 03 0C 00`), then `01 01 10 00` Read Local Version
   (expect manufacturer 0x001D Qualcomm).
7. Next milestones: baud change to 3.0/3.2 Mbaud (0xFC48 + RCG to 96/102.4 MHz); rampatch + NVM download
   (840 + 19 segments; ~1 s at 3 Mbaud), IBS handling, BD_ADDR 0xFC14, then HCI Reset; move to IRQ (SPI 607);
   then the iOS transport (decide TTY vs UART.SK by disassembling iOS 16 bluetoothd) and a BlueTool stand-in.

Open questions: SE6 protocol/FIFO state as left by the bootloader; TLMM function number for qup6; whether
Wi-Fi's WLFW/modem side interferes with BT power (shared chip; rails are shared, BT core is independent per
Linux); real BD_ADDR source on Pixel 3; iOS 16 transport choice and `transport-encoding` values.

## URLs
- https://github.com/torvalds/linux/blob/master/drivers/bluetooth/hci_qca.c
- https://github.com/torvalds/linux/blob/master/drivers/bluetooth/btqca.c (and btqca.h)
- https://github.com/torvalds/linux/blob/master/drivers/tty/serial/qcom_geni_serial.c
- https://github.com/torvalds/linux/blob/master/drivers/soc/qcom/qcom-geni-se.c
- https://github.com/torvalds/linux/blob/master/include/linux/soc/qcom/geni-se.h
- https://github.com/torvalds/linux/blob/master/drivers/power/sequencing/pwrseq-qcom-wcn.c
- https://github.com/torvalds/linux/blob/master/arch/arm64/boot/dts/qcom/sdm845-google-common.dtsi
- https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/tree/qca (crbtfw21.tlv, crnv21.bin)
- https://theapplewiki.com/wiki/Bluetooth (old BlueTool /dev/cu.bluetooth note)
- Local: work/ref/QcaBluetooth (README.md, native-ios27.md, src/qbt_transport.c)
