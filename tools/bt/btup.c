/*
 * btup - bring up the Pixel 3's WCN3990 Bluetooth controller through /dev/bluebt (xnu patches 0255/0256), as Linux
 * btqca.c / hci_qca.c do for WCN3990, for bluesh run:
 *
 *   btup [RAMPATCH NVM [BAUD]]     default /usr/local/share/bt/crbtfw21.tlv /usr/local/share/bt/crnv21.bin 3200000
 *   btup -v                        power pulses and version read only
 *
 * Steps: power pulses, version read (EDL 0x19), baud change (0xFC48; no Command Complete, a vendor event at the new
 * rate), version read again, rampatch download (243-byte EDL_PATCH TLV segments; the patch header's download mode
 * says which segments are acked), NVM download (every segment acked), HCI Reset, Read BD_ADDR, Read Local Version.
 * Qualcomm in-band sleep bytes (0xFE sleep, 0xFD wake, 0xFC wake ack) are handled between H4 packets. Every event is
 * logged in hex (segment acks only counted).
 *
 * The firmware files are the phone's stock /vendor/firmware ones, pushed at boot; not in git.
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
#include <time.h>
#include <unistd.h>

#define BLUEBT_PULSE	_IO('B', 1)
#define BLUEBT_BAUD	_IOW('B', 2, uint32_t)
#define BLUEBT_FLOW	_IOW('B', 3, uint32_t)
#define BLUEBT_TIMEOUT	_IOW('B', 4, uint32_t)

#define SEG 243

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

int main(int argc, char **argv)
{
	const char *patch = argc > 2 ? argv[1] : "/usr/local/share/bt/crbtfw21.tlv";
	const char *nvm = argc > 2 ? argv[2] : "/usr/local/share/bt/crnv21.bin";
	uint32_t baud = argc > 3 ? (uint32_t)atoi(argv[3]) : 3200000;
	setvbuf(stdout, NULL, _IOLBF, 0);
	fd = open("/dev/bluebt", O_RDWR);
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
	if (!cmd(0x1009, NULL, 0, 0, ev, 1.0, 0) && ev[1] >= 10)
		printf("btup: BD_ADDR %02x:%02x:%02x:%02x:%02x:%02x (status %u)\n", ev[11], ev[10], ev[9], ev[8], ev[7], ev[6], ev[5]);
	if (!cmd(0x1001, NULL, 0, 0, ev, 1.0, 0) && ev[1] >= 12)
		printf("btup: HCI %u rev %#x, LMP %u subversion %#x, manufacturer %#x\n", ev[6], ev[7] | ev[8] << 8, ev[9],
		    ev[12] | ev[13] << 8, ev[10] | ev[11] << 8);
	drain(0.2);
	printf("btup: done\n");
	return 0;
}
