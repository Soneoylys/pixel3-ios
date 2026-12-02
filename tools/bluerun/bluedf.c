/* bluedf: size, used and free of every mounted file system (getfsstat). */
#include <stdio.h>
#include <stdlib.h>
#include <sys/mount.h>

int main(void)
{
	int n = getfsstat(NULL, 0, MNT_NOWAIT);
	struct statfs *f = calloc(n, sizeof(*f));
	n = getfsstat(f, n * (int)sizeof(*f), MNT_NOWAIT);
	for (int i = 0; i < n; i++) {
		double b = f[i].f_bsize / 1048576.0;
		printf("%-28s %-8s %9.0f MiB total %9.0f used %9.0f avail  %s\n", f[i].f_mntfromname, f[i].f_fstypename,
		    f[i].f_blocks * b, (f[i].f_blocks - f[i].f_bfree) * b, f[i].f_bavail * b, f[i].f_mntonname);
	}
	return 0;
}
