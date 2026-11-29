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
the archive members. The OS and SystemOS images are AEA-wrapped in this build.
Keep the original IPSW and extracted Apple files in local, ignored storage.

On macOS, use the DeviceTree member from that report to make an ADT:

```sh
python3 tools/ipados18-donor.py adt work/DeviceTree.j171ap.im4p work/blueline-j171ap.adt
```

The ADT uses the Pixel 3 GIC, CPU, framebuffer and UFS descriptions from
`tools/mkadt.py` with iPad product and display metadata. It defaults to one
core for bring-up. The canvas uses the Pixel's existing 1125×2250 pipeline.
The phone-layout feature flags still need validation in SpringBoard.

## Pack the kernel and test the shim

For a Darwin 24 Blueline kernel, select its `boot_args` layout explicitly:

```sh
python3 tools/mkpayload.py work/kernel-ipados18 work/blueline-j171ap.adt \
    work/payload-ipados18.bin --boot-args ipados18
```

The stock donor kernel serves as an ABI reference. The payload expects an XNU
kernel built for the Pixel 3. The iOS 16 CLI defaults continue to produce
the original payload format. Use the QEMU harness to check both handoffs with
the stand-in kernel.

```sh
p2-shim/test/run-qemu.sh
p2-shim/test/run-qemu.sh 'testkernel ok' ipados18
```

## Bring-up and upstream updates

The donor preflight, ADT generation and shim handoff are the first milestone.
The Darwin 24 Blueline kernel, root image and phone boot are still pending.
Rebase the board code onto the Darwin 24 build in a versioned XNU patch
directory when the first stack is ready. The pinned `ios-sweet` stack and
this repository's iOS 16 stack are the references for the existing boot,
interrupt, SMP, UFS, framebuffer and HID paths. Spot-checking against
pristine Darwin 24 found that several machine-config and early platform
patches need new context before the Pixel 3 hardware stack can build.

Merge `andyleenz/pixel3-ios:develop` into the iPadOS 18 branch as the iOS 16
port advances. Reuse board changes from those merges in the Darwin 24 stack
and verify both shim layouts after edits to the shared loader.
