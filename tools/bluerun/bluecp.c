/*
 * bluecp: copy a file on the phone (iOS has no cp). tools/bluesh.py run /usr/local/bin/bluecp SRC DST
 * bluesh splits arguments on spaces and its get/put stop at one, so %20 in SRC or DST stands for a space:
 * copy out of "Application Support" into /var/mobile/Media, then bluesh get from there.
 */
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

static void
unescape(char *p)
{
	for (char *s = p, *o = p;; s++, o++) {
		if (s[0] == '%' && s[1] == '2' && s[2] == '0') {
			*o = ' ';
			s += 2;
		} else if ((*o = *s) == '\0') {
			break;
		}
	}
}

int
main(int argc, char **argv)
{
	if (argc != 3) {
		fprintf(stderr, "usage: bluecp SRC DST\n");
		return 2;
	}
	unescape(argv[1]);
	unescape(argv[2]);
	int in = open(argv[1], O_RDONLY), out = in < 0 ? -1 : open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (in < 0 || out < 0) {
		perror(in < 0 ? argv[1] : argv[2]);
		return 1;
	}
	char buf[65536];
	long total = 0;
	for (ssize_t n; (n = read(in, buf, sizeof(buf))) > 0; total += n) {
		if (write(out, buf, n) != n) {
			perror(argv[2]);
			return 1;
		}
	}
	printf("%ld bytes\n", total);
	return close(out) == 0 ? 0 : 1;
}
