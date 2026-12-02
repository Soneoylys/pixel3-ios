/* bluedu DIR [DEPTH]: bytes under each entry of DIR down to DEPTH (default 1), biggest first, one file system. */
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static dev_t dev;
static long long walk(const char *p)
{
	struct stat st;
	if (lstat(p, &st) != 0 || st.st_dev != dev)
		return 0;
	long long n = (long long)st.st_blocks * 512;
	if (!S_ISDIR(st.st_mode))
		return n;
	DIR *d = opendir(p);
	if (!d)
		return n;
	struct dirent *e;
	char b[2048];
	while ((e = readdir(d))) {
		if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, ".."))
			continue;
		snprintf(b, sizeof(b), "%s/%s", p, e->d_name);
		n += walk(b);
	}
	closedir(d);
	return n;
}
struct ent { long long n; char p[1024]; };
static struct ent *v; static int nv, cap;
static void list(const char *p, int depth)
{
	DIR *d = opendir(p);
	if (!d)
		return;
	struct dirent *e;
	while ((e = readdir(d))) {
		if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, ".."))
			continue;
		char b[1024];
		snprintf(b, sizeof(b), "%s/%s", strcmp(p, "/") ? p : "", e->d_name);
		struct stat st;
		if (lstat(b, &st) != 0 || st.st_dev != dev)
			continue;
		if (depth > 1 && S_ISDIR(st.st_mode)) {
			list(b, depth - 1);
			continue;
		}
		if (nv == cap)
			v = realloc(v, (cap = cap ? cap * 2 : 256) * sizeof(*v));
		v[nv].n = walk(b);
		snprintf(v[nv].p, sizeof(v[nv].p), "%s", b);
		nv++;
	}
	closedir(d);
}
static int cmp(const void *a, const void *b)
{
	long long x = ((const struct ent *)a)->n, y = ((const struct ent *)b)->n;
	return x < y ? 1 : x > y ? -1 : 0;
}
int main(int argc, char **argv)
{
	struct stat st;
	if (argc < 2 || stat(argv[1], &st) != 0)
		return 2;
	dev = st.st_dev;
	list(argv[1], argc > 2 ? atoi(argv[2]) : 1);
	qsort(v, nv, sizeof(*v), cmp);
	for (int i = 0; i < nv && i < 25; i++)
		printf("%8lld MiB  %s\n", v[i].n >> 20, v[i].p);
	return 0;
}
