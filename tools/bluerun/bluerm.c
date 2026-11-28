/*
 * bluerm - remove files or directory trees on the phone (there is no /bin/rm), for bluesh run:
 *
 *   bluerm PATH...
 *
 * Refuses anything outside /private/var/mobile/ and /private/var/tmp/ (userdata only), and any path with "..".
 * Prints one line per path: the number of entries removed, or the error.
 *
 * Copyright (c) 2026 pixel3-ios. MIT licence.
 */
#include <errno.h>
#include <ftw.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int count;

static int rm_one(const char *path, const struct stat *st, int flag, struct FTW *ftw)
{
	if ((flag == FTW_DP ? rmdir(path) : unlink(path)) != 0) {
		printf("bluerm: %s: %s\n", path, strerror(errno));
		return 0;
	}
	count++;
	return 0;
}

int main(int argc, char **argv)
{
	int bad = 0;
	for (int i = 1; i < argc; i++) {
		const char *p = argv[i];
		if ((strncmp(p, "/private/var/mobile/", 20) != 0 && strncmp(p, "/private/var/tmp/", 17) != 0) ||
		    strstr(p, "..")) {
			printf("bluerm: %s: refused (only under /private/var/mobile/ or /private/var/tmp/)\n", p);
			bad = 1;
			continue;
		}
		count = 0;
		struct stat st;
		if (lstat(p, &st) == 0 && !S_ISDIR(st.st_mode)) {
			/* nftw does not take a single file here: unlink it. */
			if (unlink(p) != 0) {
				printf("bluerm: %s: %s\n", p, strerror(errno));
				bad = 1;
			} else {
				printf("bluerm: %s: 1 removed\n", p);
			}
			continue;
		}
		if (nftw(p, rm_one, 16, FTW_DEPTH | FTW_PHYS) != 0) {
			printf("bluerm: %s: %s\n", p, strerror(errno));
			bad = 1;
			continue;
		}
		printf("bluerm: %s: %d removed\n", p, count);
	}
	return bad;
}
