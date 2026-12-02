# tools/sensors: the SLPI sensors userland (xnu 0294)

From [ios-redfin](https://github.com/DenialOfGravity/ios-redfin) 23019ab (Pixel 5), adapted to the Pixel 3's
devices:

- `fastrpc/`: `fastrpcd`, the SLPI sensor PD's file service (`INIT_ATTACH_SNS`, `apps_std`) over
  `/dev/blueline-fastrpc`. Built from hexagonrpcd: GPL-3.0-or-later, a separate program
  (`fastrpc/LICENSE.hexagonrpc`). Buffers: pieces of the kernel's FastRPC heap (`FRPC_ALLOC`, hyp-assigned to
  SSC_Q6), read and written through `/dev/pmem` (`bluepmem=1`). No SMMU on the SLPI's path: physical addresses,
  session 0.
- `sensd/`: the SEE (QMI service 400) client over `/dev/blueline-qrtr`: `--list`, `--stream`. MIT
  (`LICENSE.ios-redfin`). The motion device (`--orient-inject`) is not ported yet: use `--no-motion`.

Build: `tools/sensors/build.sh` (into `out/`, ad-hoc signed). Host tests: `sh fastrpc/test.sh`, `sh sensd/test.sh`.

Served tree: `tools/sensors/hexagon-put.sh` installs `/private/var/local/hexagon` on the running phone over
bluesh. Its source is the vendor image's `/etc/sensors` (registry JSONs, `sns_reg_config`, `hals.conf`), extracted
into `work/fw/sensors/sensors` (not in git):

```sh
debugfs -R 'rdump /etc/sensors work/fw/sensors' work/fw/ota/vendor.img
```

`persist/sensors/registry` starts empty on userdata: the SLPI writes its parsed registry there, never to the
persist partition. `sys/devices/soc0/*` come from `kern.blue_socinfo` (SMEM item 137).
