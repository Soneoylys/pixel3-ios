/* bluemkdir DIR [MODE]: mkdir -p (MODE octal, default 755), for bluesh sessions (bluesh put makes no directories). */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

int main(int argc, char **argv)
{
	if (argc < 2) {
		fprintf(stderr, "usage: bluemkdir DIR [MODE]\n");
		return 2;
	}
	mode_t mode = argc > 2 ? (mode_t)strtoul(argv[2], NULL, 8) : 0755;
	char p[1024];
	snprintf(p, sizeof(p), "%s", argv[1]);
	for (char *s = p + 1;; s++) {
		if (*s == '/' || *s == 0) {
			char c = *s;
			*s = 0;
			if (mkdir(p, mode) != 0 && errno != EEXIST) {
				fprintf(stderr, "bluemkdir %s: %s\n", p, strerror(errno));
				return 1;
			}
			*s = c;
			if (!c)
				break;
		}
	}
	printf("%s\n", argv[1]);
	return 0;
}
