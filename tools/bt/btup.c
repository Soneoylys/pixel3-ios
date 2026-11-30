/*
 * btup - bring up the Pixel 3's WCN3990 Bluetooth controller through /dev/bluebt (xnu patches 0255/0256), as Linux
 * btqca.c / hci_qca.c do for WCN3990, for bluesh run:
 *
 *   btup [RAMPATCH NVM [BAUD]]     default /usr/local/share/bt/crbtfw21.tlv /usr/local/share/bt/crnv21.bin 3200000
 *   btup -v                        power pulses and version read only
 *   btup --bridge                  bring-up, then bridge iOS's bluetoothd (kernel 0257, bluebt=5): H4 between
 *                                  /dev/btbridge and the controller; waits up to 90 s for /dev/bluebt
 *   btup --restart                 the same, after stopping the running bridge (its pid file); once bridging,
 *                                  bluetoothd is killed so launchd restarts it on the new bridge. Detaches
 *                                  (bluesh runs one command at a time) and appends to /private/var/tmp/btup.log
 *
 * Steps: power pulses, version read (EDL 0x19), baud change (0xFC48; no Command Complete, a vendor event at the new
 * rate), version read again, rampatch download (243-byte EDL_PATCH TLV segments; the patch header's download mode
 * says which segments are acked), NVM download (every segment acked), HCI Reset, Read BD_ADDR, Read Local Version.
 * Qualcomm in-band sleep bytes (0xFE sleep, 0xFD wake, 0xFC wake ack) are handled between H4 packets. Every event is
 * logged in hex (segment acks only counted).
 *
 * The firmware files are the phone's stock /vendor/firmware ones, pushed at boot; not in git.
 *
 * The bridge's HCI compatibility rules follow ios-redfin's phone/bt/btd.c (MIT, Copyright (c) 2026 dipa-studio):
 * bluetoothd (H4BC) aborts on some answers of a non-Broadcom controller, so 0x0c5b is answered here and offered in
 * Read Local Supported Commands (octet 18 bit 3), 0xfd48 gets status 0x01, Qualcomm's own vendor opcodes
 * (0xFC00/0B/48) are never forwarded (answered with status 0, the sub-opcode and 8 zero bytes), Unknown Command
 * (0x01) becomes success, and Command Disallowed (0x0c) for the LE scan/advertising commands becomes success.
 * Added here: the WCN3990 enforces Bluetooth 5's rule that legacy advertising/scan commands are disallowed once
 * the host used an extended one; bluetoothd sends LE Read Periodic Advertiser List Size (0x204a) and then only
 * legacy ones (mem21: 0x2007/0x200b/0x200c all 0x0c, so no scan). 0x204a is answered here (size 0) and the LE
 * features answer has extended and periodic advertising (bits 12, 13) cleared. bluetoothd then scans with own
 * address type random without setting one (Broadcom keeps its own); the WCN3990 refuses Set Scan Enable with 0x12
 * (mem22), so own address type random/RPA in Set Scan / Advertising Parameters (0x200b, 0x2006) becomes public.
 * IBS bytes never reach the host. bluetool (tools/bt/bluetool.c) answers BlueTool's requests once the pid file
 * below exists.
 *
 * Copyright (c) 2026 pixel3-ios. MIT licence.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <time.h>
#include <unistd.h>

#define BLUEBT_PULSE	_IO('B', 1)
#define BLUEBT_BAUD	_IOW('B', 2, uint32_t)
#define BLUEBT_FLOW	_IOW('B', 3, uint32_t)
#define BLUEBT_TIMEOUT	_IOW('B', 4, uint32_t)

#define SEG 243
#define READY "/private/var/tmp/btd-bridge.pid"	/* bluetool waits for it */

static int fd;
static uint8_t rb[8192];
static size_t rl;
static int asleep, quiet;

static double now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

static void hex(const char *what, const uint8_t *b, size_t n)
{
	printf("btup: %s (%zu):", what, n);
	for (size_t i = 0; i < n && i < 48; i++) printf(" %02x", b[i]);
	printf("%s\n", n > 48 ? " ..." : "");
}

static int set(unsigned long req, uint32_t v)
{
	int r = ioctl(fd, req, &v);
	if (r) printf("btup: ioctl %#lx %u: %s\n", req, v, strerror(errno));
	return r;
}

static void put(const uint8_t *b, size_t n)
{
	if (write(fd, b, n) != (ssize_t)n) printf("btup: write %zu: %s\n", n, strerror(errno));
}

/* Next event into ev (type byte dropped: ev[0] code, ev[1] len, params), or 0 on timeout. */
static int event(uint8_t *ev, double secs)
{
	double end = now() + secs;
	for (;;) {
		while (rl) {
			uint8_t c = rb[0];
			if (c == 0xfe || c == 0xfd || c == 0xfc) {	/* IBS */
				if (!quiet) printf("btup: IBS %s\n", c == 0xfe ? "sleep" : c == 0xfd ? "wake" : "wake ack");
				asleep = c == 0xfe;
				memmove(rb, rb + 1, --rl);
				if (c == 0xfd) {
					static const uint8_t ack = 0xfc;
					put(&ack, 1);
				}
				continue;
			}
			if (c == 0x04) {
				if (rl < 3 || rl < 3u + rb[2]) break;
				size_t n = 2u + rb[2];
				memcpy(ev, rb + 1, n);
				memmove(rb, rb + 1 + n, rl -= 1 + n);
				return 1;
			}
			if (c == 0x02) {
				if (rl < 5 || rl < 5u + (rb[3] | rb[4] << 8)) break;
				size_t n = 5u + (rb[3] | rb[4] << 8);
				hex("ACL", rb, n);
				memmove(rb, rb + n, rl -= n);
				continue;
			}
			printf("btup: dropping byte %02x\n", c);
			memmove(rb, rb + 1, --rl);
		}
		double left = end - now();
		if (left <= 0) return 0;
		set(BLUEBT_TIMEOUT, (uint32_t)(left * 1000) + 1);
		ssize_t n = read(fd, rb + rl, sizeof(rb) - rl);
		if (n > 0) rl += (size_t)n;
	}
}

static void wake(void)
{
	if (!asleep) return;
	static const uint8_t w = 0xfd;
	put(&w, 1);
	uint8_t ev[260];
	double end = now() + 0.1;
	while (asleep && now() < end) {
		if (event(ev, 0.01)) hex("event while waking", ev, 2u + ev[1]);
	}
	if (asleep) printf("btup: no wake ack\n");
}

/* Send an HCI command; wait for its Command Complete/Status (vendor: a vendor event if vendor_ok). */
static int cmd(uint16_t op, const uint8_t *p, uint8_t n, int vendor_ok, uint8_t *ev, double secs, int show)
{
	uint8_t b[260] = { 0x01, (uint8_t)op, (uint8_t)(op >> 8), n };
	memcpy(b + 4, p, n);
	wake();
	put(b, 4u + n);
	double end = now() + secs;
	while (now() < end) {
		if (!event(ev, end - now())) break;
		int match = (ev[0] == 0x0e && ev[1] >= 3 && (ev[3] | ev[4] << 8) == op) ||
		    (ev[0] == 0x0f && ev[1] >= 4 && (ev[4] | ev[5] << 8) == op) || (vendor_ok && ev[0] == 0xff);
		int cc0 = ev[0] == 0x0e && ev[1] >= 3 && ev[3] == 0 && ev[4] == 0;	/* WCN3990's extra Command Complete, opcode 0 */
		if ((show || !match) && !cc0) hex(match ? "event" : "other event", ev, 2u + ev[1]);
		if (match) return 0;
	}
	printf("btup: command %#06x: no reply in %.0f ms\n", op, secs * 1000);
	return -1;
}

/* --probe [AA:BB:CC:DD:EE:FF ...]: classic BR/EDR check without bluetoothd. Remote Name Request to each address
   (a phone with Bluetooth on answers a page even when not discoverable), then a 10 s general inquiry. */
/*
 * The address from the boot-args (bluebtaddr=XX:XX:XX:XX:XX:XX, put there by p2-shim from ABL's
 * androidboot.btmacaddr), most significant byte first as written; 0 if absent or "none".
 */
static int bootarg_btaddr(uint8_t a[6])
{
	char args[1024] = "";
	size_t len = sizeof(args) - 1;
	if (sysctlbyname("kern.bootargs", args, &len, NULL, 0)) {
		printf("btup: kern.bootargs: %s\n", strerror(errno));
		return 0;
	}
	const char *v = strstr(args, "bluebtaddr=");
	if (!v || (v != args && v[-1] != ' ')) {
		printf("btup: no bluebtaddr= in %zu bytes of boot-args\n", len);
		return 0;
	}
	v += 11;
	unsigned b[6];
	if (sscanf(v, "%2x:%2x:%2x:%2x:%2x:%2x", &b[0], &b[1], &b[2], &b[3], &b[4], &b[5]) != 6) return 0;
	for (int i = 0; i < 6; i++) a[i] = (uint8_t)b[i];
	return 1;
}

static int probe(int n, char **addrs)
{
	uint8_t ev[260];
	static const uint8_t mask[8] = { 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x3f }, mode = 1, scan = 3;
	cmd(0x0c01, mask, 8, 0, ev, 1.0, 0);
	cmd(0x0c45, &mode, 1, 0, ev, 1.0, 0);
	cmd(0x0c1a, &scan, 1, 0, ev, 1.0, 1);
	for (int i = 0; i < n; i++) {
		unsigned a[6];
		if (sscanf(addrs[i], "%x:%x:%x:%x:%x:%x", &a[0], &a[1], &a[2], &a[3], &a[4], &a[5]) != 6) continue;
		uint8_t p[10] = { (uint8_t)a[5], (uint8_t)a[4], (uint8_t)a[3], (uint8_t)a[2], (uint8_t)a[1], (uint8_t)a[0], 0x01, 0, 0, 0 };
		double t0 = now();
		if (cmd(0x0419, p, 10, 0, ev, 1.0, 1)) continue;
		int done = 0;
		while (!done && now() < t0 + 15 && event(ev, t0 + 15 - now())) {
			if (ev[0] == 0x07) {
				char name[249] = "";
				if (ev[1] > 7) { memcpy(name, ev + 9, ev[1] - 7 < 248 ? ev[1] - 7 : 248); name[248] = 0; }
				printf("btup: probe: name request %d: status %#x after %.1f s, name \"%s\"\n", i, ev[2], now() - t0, name);
				done = 1;
			} else hex("event", ev, 2u + ev[1]);
		}
		if (!done) printf("btup: probe: name request %d: no completion in 15 s\n", i);
	}
	static const uint8_t inq[5] = { 0x33, 0x8b, 0x9e, 0x08, 0x00 };
	double t0 = now();
	if (cmd(0x0401, inq, 5, 0, ev, 1.0, 1)) return 1;
	unsigned found = 0;
	while (now() < t0 + 14 && event(ev, t0 + 14 - now())) {
		if (ev[0] == 0x01) { printf("btup: probe: inquiry complete, status %#x, %u results\n", ev[2], found); return 0; }
		if (ev[0] == 0x02 || ev[0] == 0x22 || ev[0] == 0x2f) {
			found++;
			const uint8_t *b = ev + 3;
			int c = ev[0] == 0x02 ? 9 : 8;	/* class of device: after the reserved bytes (2 in event 0x02, 1 otherwise) */
			printf("btup: probe: inquiry result (event %#x) %02x:%02x:%02x:%02x:%02x:%02x class %02x%02x%02x rssi %d\n", ev[0],
			    b[5], b[4], b[3], b[2], b[1], b[0], b[c + 2], b[c + 1], b[c], ev[0] == 0x02 ? 0 : (int8_t)b[13]);
		} else hex("event", ev, 2u + ev[1]);
	}
	printf("btup: probe: no inquiry complete, %u results\n", found);
	return 0;
}

static void drain(double secs)
{
	uint8_t ev[260];
	while (event(ev, secs)) hex("event", ev, 2u + ev[1]);
}

static int version(void)
{
	uint8_t ev[260], sub = 0x19;
	if (cmd(0xfc00, &sub, 1, 1, ev, 0.5, 1)) return -1;
	if (ev[0] == 0xff && ev[1] >= 14) {
		const uint8_t *v = ev + 4;
		printf("btup: product %#x, patch %#x, rom %#x, soc %#x\n", v[0] | v[1] << 8 | v[2] << 16 | (uint32_t)v[3] << 24,
		    v[4] | v[5] << 8, v[6] | v[7] << 8, v[8] | v[9] << 8 | v[10] << 16 | (uint32_t)v[11] << 24);
	}
	drain(0.05);	/* WCN3990 adds a Command Complete with opcode 0 */
	return 0;
}

static uint8_t *load(const char *path, size_t *n)
{
	FILE *f = fopen(path, "rb");
	if (!f) { printf("btup: %s: %s\n", path, strerror(errno)); return NULL; }
	fseek(f, 0, SEEK_END);
	*n = (size_t)ftell(f);
	fseek(f, 0, SEEK_SET);
	uint8_t *b = malloc(*n);
	if (fread(b, 1, *n, f) != *n) { fclose(f); free(b); return NULL; }
	fclose(f);
	return b;
}

/* EDL_PATCH TLV download (btqca.c qca_download_firmware). mode 0: every segment acked; 1/3: only the last. */
static int download(const char *what, const uint8_t *b, size_t n, int mode)
{
	double t0 = now();
	unsigned segs = 0, acks = 0;
	for (size_t off = 0; off < n; off += SEG) {
		uint8_t p[SEG + 2], ev[260];
		uint8_t len = (uint8_t)(n - off < SEG ? n - off : SEG);
		int last = off + len >= n || len < SEG;
		p[0] = 0x1e;
		p[1] = len;
		memcpy(p + 2, b + off, len);
		segs++;
		if (mode != 0 && !last) {
			uint8_t h[4] = { 0x01, 0x00, 0xfc, (uint8_t)(len + 2) };
			uint8_t f[4 + SEG + 2];
			memcpy(f, h, 4);
			memcpy(f + 4, p, len + 2u);
			wake();
			put(f, 4u + len + 2u);
			continue;
		}
		if (cmd(0xfc00, p, (uint8_t)(len + 2), 1, ev, 2.0, 0)) {
			printf("btup: %s: segment %u at %zu: no ack\n", what, segs, off);
			return -1;
		}
		if (ev[0] == 0xff && ev[1] >= 3 && (ev[2] != 0x00 || ev[3] != 0x04 || ev[4] != 0x00)) {
			hex("segment ack", ev, 2u + ev[1]);
			printf("btup: %s: segment %u failed\n", what, segs);
			return -1;
		}
		acks++;
	}
	printf("btup: %s: %zu bytes, %u segments, %u acked, %.0f ms\n", what, n, segs, acks, (now() - t0) * 1000);
	drain(0.05);
	return 0;
}

/* ---- bridge ---- */

static int bfd = -1;
static unsigned long n_host, n_ctrl, n_fixed, n_local, n_ibs, n_stray, n_inq, n_inq_res, n_conn_req;
static uint16_t last_op;
static uint8_t last_sub;
static int logged;

/* packet log: the first 20 LE advertising reports, then up to 2000 other packets */
static void blog(const char *dir, const uint8_t *b, size_t n)
{
	static int adv;
	int is_adv = n > 3 && b[0] == 0x04 && b[1] == 0x3e && (b[3] == 0x02 || b[3] == 0x0d);
	/* always: discovery, connection and pairing events (02-0b, 0c read remote version,
	 * 12 role change, 16-18 PIN/link key, 1b max slots, 22/2f inquiry results, 23 read remote ext features, 31-38 SSP, 3d host features,
	 * LE connection/encryption subevents 01/03/05/0a), link control and link policy host commands (OGF 1, 2),
	 * and their command status/complete; ACL data with L2CAP signalling (cid 1) or SMP (cid 6). */
	int keep = 0;
	if (n > 1 && b[0] == 0x04) {
		uint8_t e = b[1];
		keep = (e >= 0x02 && e <= 0x0c) || e == 0x12 || (e >= 0x16 && e <= 0x18) || e == 0x1b || e == 0x22 ||
		       e == 0x23 || e == 0x2f || (e >= 0x31 && e <= 0x38) || e == 0x3d || e == 0x30;
		if (e == 0x3e && n > 3) keep = b[3] == 0x01 || b[3] == 0x03 || b[3] == 0x05 || b[3] == 0x0a;
		if (e == 0x0f && n > 6) keep = (b[6] >> 2) == 1 || (b[6] >> 2) == 2;
		if (e == 0x0e && n > 5) keep = (b[5] >> 2) == 1 || (b[5] >> 2) == 2;
	} else if (n > 3 && b[0] == 0x01) {
		keep = (b[2] >> 2) == 1 || (b[2] >> 2) == 2;
	} else if (n > 8 && b[0] == 0x02 && (b[2] & 0x30) != 0x10) {
		uint16_t cid = b[7] | b[8] << 8;
		keep = cid == 1 || cid == 6;
	}
	if (keep || (is_adv ? adv++ < 20 : logged++ < 2000))
		hex(dir, b, n);
}

static void to_host(const uint8_t *b, size_t n)
{
	for (int tries = 0; n && tries < 200;) {
		ssize_t w = write(bfd, b, n);
		if (w > 0) { b += w; n -= (size_t)w; continue; }
		if (w < 0 && errno != EAGAIN && errno != EINTR) break;
		tries++;
		usleep(1000);
	}
	if (n) printf("btup: bridge: %zu bytes for the host dropped\n", n);
}

/* a Command Complete made here; compat form (status, sub-opcode, 8 zero bytes) when pad */
static void local_cc(uint16_t op, uint8_t status, int pad)
{
	uint8_t e[16] = { 0x04, 0x0e, 4, 1, (uint8_t)op, (uint8_t)(op >> 8), status };
	size_t n = 7;
	if (pad) {
		e[2] = 13;
		e[7] = last_sub;
		n = 16;
	}
	n_local++;
	blog("bridge local", e, n);
	to_host(e, n);
}

static void bwake(void);

static void host_pkt(uint8_t *b, size_t n)
{
	n_host++;
	blog("host >", b, n);
	if (b[0] == 0x01) {
		uint16_t op = (uint16_t)(b[1] | b[2] << 8);
		last_op = op;
		if (op == 0x0401) n_inq++;
		last_sub = b[3] ? b[4] : 0;
		if (op == 0x0c5b) { local_cc(op, 0x00, 0); return; }
		if (op == 0xfd48) { local_cc(op, 0x01, 0); return; }
		if ((op == 0x200b || op == 0x2006) && n >= 10 && (b[9] == 1 || b[9] == 3)) {
			static int said;
			if (!said++) printf("btup: bridge: own address type %u -> %u in %#06x (no random address set)\n", b[9], b[9] - 1, op);
			b[9]--;	/* random -> public, RPA-or-random -> RPA-or-public */
		}
		if (op == 0x204a) {	/* periodic advertiser list size 0: keeps the controller in legacy mode */
			uint8_t e[8] = { 0x04, 0x0e, 5, 1, 0x4a, 0x20, 0x00, 0x00 };
			n_local++;
			blog("bridge local", e, sizeof(e));
			to_host(e, sizeof(e));
			return;
		}
		if (op == 0xfc00 || op == 0xfc0b || op == 0xfc48) { local_cc(op, 0x00, 1); return; }
	}
	bwake();
	put(b, n);
}

static size_t h4_len(const uint8_t *b, size_t n);

static void ctrl_pkt(uint8_t *b, size_t n)
{
	n_ctrl++;
	if (b[0] == 0x04 && (b[1] == 0x02 || b[1] == 0x22 || b[1] == 0x2f)) n_inq_res++;
	if (b[0] == 0x04 && b[1] == 0x04) n_conn_req++;
	blog("ctrl <", b, n);
	if (b[0] == 0x04 && b[1] == 0x0e && n >= 7) {
		uint16_t op = (uint16_t)(b[4] | b[5] << 8);
		uint8_t st = b[6];
		int le = op == 0x2006 || op == 0x2007 || op == 0x200a || op == 0x200b || op == 0x200c;
		if (st == 0x01) {
			uint8_t e[16] = { 0x04, 0x0e, 13, b[3], b[4], b[5], 0, op == last_op ? last_sub : 0 };
			n_fixed++;
			to_host(e, sizeof(e));
			return;
		}
		if (st == 0x0c && le) {
			b[6] = 0;
			n_fixed++;
		}
		if (op == 0x2003 && st == 0 && n >= 9)
			b[8] &= (uint8_t)~0x30;	/* LE features bits 12, 13: extended, periodic advertising */
		if (op == 0x1002 && st == 0 && n >= 7 + 19)
			b[7 + 18] |= 0x08;	/* Write_Default_Erroneous_Data_Reporting offered */
	}
	to_host(b, n);
}

/* complete H4 packets at the front of b (type byte included): length or 0 */
static size_t h4_len(const uint8_t *b, size_t n)
{
	switch (b[0]) {
	case 0x01: return n >= 4 && n >= 4u + b[3] ? 4u + b[3] : 0;
	case 0x02: return n >= 5 && n >= 5u + (b[3] | b[4] << 8) ? 5u + (b[3] | b[4] << 8) : 0;
	case 0x03: return n >= 4 && n >= 4u + b[3] ? 4u + b[3] : 0;
	case 0x04: return n >= 3 && n >= 3u + b[2] ? 3u + b[2] : 0;
	default: return 1;	/* stray: dropped by the caller */
	}
}

/* controller bytes (read timeout 1 ms) to the host; IBS handled here. 1 if anything came */
static int ctrl_poll(void)
{
	ssize_t n = read(fd, rb + rl, sizeof(rb) - rl);
	if (n > 0) rl += (size_t)n;
	while (rl) {
		uint8_t c = rb[0];
		if (c == 0xfe || c == 0xfd || c == 0xfc) {
			n_ibs++;
			asleep = c == 0xfe;
			if (c == 0xfd) { static const uint8_t ack = 0xfc; put(&ack, 1); }
			memmove(rb, rb + 1, --rl);
			continue;
		}
		/* resync after lost bytes: a controller packet is ACL (at most 1024 bytes), SCO or an event with a
		   known code; anything else is dropped a byte at a time instead of waited on (mem26: one lost byte
		   turned the stream into strays and a bogus ACL length stalled the bridge) */
		int bad = c < 2 || c > 4 || (c == 2 && rl >= 5 && (rb[3] | rb[4] << 8) > 1024) ||
		    (c == 4 && rl >= 2 && (rb[1] == 0 || (rb[1] > 0x58 && rb[1] != 0xff)));
		if (bad) {
			if (++n_stray <= 20) printf("btup: bridge: controller stray byte %02x\n", c);
			memmove(rb, rb + 1, --rl);
			continue;
		}
		size_t k = h4_len(rb, rl);
		if (!k) break;
		ctrl_pkt(rb, k);
		memmove(rb, rb + k, rl -= k);
	}
	return n > 0;
}

/* wake the controller before host data: 0xFD, then forward what comes until the 0xFC (at most 100 ms) */
static void bwake(void)
{
	if (!asleep) return;
	static const uint8_t w = 0xfd;
	put(&w, 1);
	double end = now() + 0.1;
	while (asleep && now() < end) ctrl_poll();
	if (asleep) { printf("btup: bridge: no wake ack\n"); asleep = 0; }
}

static int restart_btd;

static void kill_named(const char *name)
{
	int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
	size_t len = 0;
	if (sysctl(mib, 3, NULL, &len, NULL, 0)) return;
	struct kinfo_proc *kp = malloc(len);
	if (!kp || sysctl(mib, 3, kp, &len, NULL, 0)) { free(kp); return; }
	for (size_t i = 0; i < len / sizeof(*kp); i++)
		if (!strcmp(kp[i].kp_proc.p_comm, name))
			printf("btup: kill %s %d: %s\n", name, kp[i].kp_proc.p_pid,
			    kill(kp[i].kp_proc.p_pid, SIGKILL) ? strerror(errno) : "ok");
	free(kp);
}

static int bridge(void)
{
	bfd = open("/dev/btbridge", O_RDWR | O_NONBLOCK);
	if (bfd < 0) { printf("btup: /dev/btbridge: %s (boot with bluebt=5)\n", strerror(errno)); return 1; }
	FILE *f = fopen(READY, "w");
	if (f) { fprintf(f, "%d\n", (int)getpid()); fclose(f); chmod(READY, 0644); }
	printf("btup: bridge: /dev/btbridge <-> WCN3990, %s written\n", READY);
	if (restart_btd) kill_named("bluetoothd");
	set(BLUEBT_TIMEOUT, 1);
	static uint8_t hb[4096];
	size_t hl = 0;
	double t_stat = now() + 30;
	for (;;) {
		int busy = 0;
		ssize_t n = read(bfd, hb + hl, sizeof(hb) - hl);
		if (n < 0 && errno != EAGAIN && errno != EINTR) { printf("btup: bridge read: %s\n", strerror(errno)); break; }
		if (n > 0) { hl += (size_t)n; busy = 1; }
		for (size_t k; hl && (k = h4_len(hb, hl));) {
			if (hb[0] < 1 || hb[0] > 4 || hb[0] == 4) printf("btup: bridge: host stray byte %02x\n", hb[0]);
			else host_pkt(hb, k);
			memmove(hb, hb + k, hl -= k);
		}
		if (ctrl_poll()) busy = 1;
		if (now() > t_stat) {
			t_stat = now() + 60;
			printf("btup: bridge: %lu host packets, %lu controller packets, %lu local answers, %lu fixed, %lu IBS, "
			    "%lu stray bytes, %lu inquiries, %lu inquiry results, %lu connection requests\n", n_host, n_ctrl,
			    n_local, n_fixed, n_ibs, n_stray, n_inq, n_inq_res, n_conn_req);
		}
		if (!busy) usleep(2000);
	}
	unlink(READY);
	return 1;
}

int main(int argc, char **argv)
{
	if (argc > 1 && !strcmp(argv[1], "--addr")) {	/* check the boot-args address only */
		uint8_t a[6];
		int ok = bootarg_btaddr(a);
		printf("btup: boot-args address %s\n", ok ? "found" : "missing");
		return !ok;
	}
	int restart = argc > 1 && !strcmp(argv[1], "--restart");
	int br = restart || (argc > 1 && !strcmp(argv[1], "--bridge"));
	int probe_n = -1;
	char **probe_a = NULL;
	if (argc > 1 && !strcmp(argv[1], "--probe")) { probe_n = argc - 2; probe_a = argv + 2; argc = 1; }
	if (br) { argc--; argv++; }
	if (restart) {
		FILE *pf = fopen(READY, "r");
		int pid = 0;
		if (pf) { if (fscanf(pf, "%d", &pid) != 1) pid = 0; fclose(pf); }
		if (pid > 1 && pid != getpid()) {
			printf("btup: stopping bridge pid %d: %s\n", pid, kill(pid, SIGKILL) ? strerror(errno) : "ok");
			usleep(500000);
		}
		unlink(READY);
		restart_btd = 1;
		pid = fork();
		if (pid) { printf("btup: bridge restarting as pid %d, log /private/var/tmp/btup.log\n", pid); return pid < 0; }
		setsid();
		int lf = open("/private/var/tmp/btup.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
		if (lf >= 0) { dup2(lf, 1); dup2(lf, 2); close(lf); }
		/* drop the caller's other descriptors (bluesh's pipes), or its run waits for this daemon */
		int nf = open("/dev/null", O_RDONLY);
		if (nf >= 0) { dup2(nf, 0); if (nf > 2) close(nf); }
		for (int i = 3; i < 256; i++) close(i);
	}
	const char *patch = argc > 2 ? argv[1] : "/usr/local/share/bt/crbtfw21.tlv";
	const char *nvm = argc > 2 ? argv[2] : "/usr/local/share/bt/crnv21.bin";
	uint32_t baud = argc > 3 ? (uint32_t)atoi(argv[3]) : 3200000;
	setvbuf(stdout, NULL, _IOLBF, 0);
	fd = open("/dev/bluebt", O_RDWR);
	for (int i = 0; br && fd < 0 && (errno == ENOENT || errno == EBUSY) && i < 90; i++) {	/* made 20 s into the
		boot; busy while a stopped bridge exits */
		sleep(1);
		fd = open("/dev/bluebt", O_RDWR);
	}
	if (fd < 0) { printf("btup: /dev/bluebt: %s\n", strerror(errno)); return 1; }
	if (set(BLUEBT_PULSE, 0)) return 1;
	if (version()) return 1;
	if (argc > 1 && !strcmp(argv[1], "-v")) return 0;

	/* baud change (qca_set_speed): flow off, command, new rate, flow on, a vendor event at the new rate */
	uint8_t idx = baud == 3000000 ? 0x0e : baud == 3200000 ? 0x11 : 0;
	if (idx) {
		uint8_t b[5] = { 0x01, 0x48, 0xfc, 0x01, idx }, ev[260];
		set(BLUEBT_FLOW, 0);
		put(b, 5);
		usleep(10000);
		if (set(BLUEBT_BAUD, baud)) return 1;
		set(BLUEBT_FLOW, 1);
		if (event(ev, 0.3)) hex("after baud change", ev, 2u + ev[1]);
		else printf("btup: no event after baud change\n");
		drain(0.05);
		if (version()) { printf("btup: no answer at %u\n", baud); return 1; }
	}

	size_t pn = 0, nn = 0;
	uint8_t *pb = load(patch, &pn), *nb = load(nvm, &nn);
	if (!pb || !nb) return 1;
	int mode = pn > 14 ? pb[14] : 0;
	printf("btup: rampatch %s: %zu bytes, type %u, download mode %d; nvm %s: %zu bytes\n", patch, pn, pb[0], mode, nvm, nn);
	quiet = 1;
	if (download("rampatch", pb, pn, mode)) return 1;
	usleep(10000);
	if (download("nvm", nb, nn, 0)) return 1;
	quiet = 0;

	uint8_t ev[260];
	if (cmd(0x0c03, NULL, 0, 0, ev, 2.0, 1)) return 1;
	uint8_t addr[6];
	if (bootarg_btaddr(addr)) {	/* EDL_WRITE_BD_ADDR (qca_set_bdaddr): MSB first, answered by a vendor event */
		if (cmd(0xfc14, addr, 6, 1, ev, 1.0, 0)) printf("btup: set BD_ADDR failed\n");
		else printf("btup: BD_ADDR set from boot-args\n");
	} else {
		printf("btup: no bluebtaddr= in boot-args, NVM default address\n");
	}
	if (!cmd(0x1009, NULL, 0, 0, ev, 1.0, 0) && ev[1] >= 10)
		printf("btup: BD_ADDR %02x:%02x:%02x:%02x:%02x:%02x (status %u)\n", ev[11], ev[10], ev[9], ev[8], ev[7], ev[6], ev[5]);
	if (!cmd(0x1001, NULL, 0, 0, ev, 1.0, 0) && ev[1] >= 12)
		printf("btup: HCI %u rev %#x, LMP %u subversion %#x, manufacturer %#x\n", ev[6], ev[7] | ev[8] << 8, ev[9],
		    ev[12] | ev[13] << 8, ev[10] | ev[11] << 8);
	drain(0.2);
	printf("btup: done\n");
	if (probe_n >= 0) return probe(probe_n, probe_a);
	return br ? bridge() : 0;
}
