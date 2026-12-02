/*
 * dltest PATH: dlopen PATH with dyld's segment and library logging on (re-execs itself with DYLD_PRINT_SEGMENTS,
 * DYLD_PRINT_LIBRARIES), then prints dlerror or the handle. For checking relinked dylibs (tools/bkdm-relink).
 */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	if (argc < 2)
		return 2;
	if (!getenv("DLTEST_CHILD")) {
		setenv("DLTEST_CHILD", "1", 1);
		setenv("DYLD_PRINT_SEGMENTS", "1", 1);
		setenv("DYLD_PRINT_LIBRARIES", "1", 1);
		execv(argv[0], argv);
		perror("execv");
		return 2;
	}
	setvbuf(stdout, NULL, _IONBF, 0);
	void *h = dlopen(argv[1], RTLD_NOW);
	printf("dltest: %s -> %p %s\n", argv[1], h, h ? "" : dlerror());
	return h ? 0 : 1;
}
