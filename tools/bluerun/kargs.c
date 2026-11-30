/* kargs: print kern.bootargs (iOS has no sysctl tool). tools/bluesh.py run /usr/local/bin/kargs */
#include <stdio.h>
#include <sys/sysctl.h>

int
main(void)
{
	char args[1024] = "";
	size_t len = sizeof(args) - 1;
	if (sysctlbyname("kern.bootargs", args, &len, NULL, 0)) {
		perror("kern.bootargs");
		return 1;
	}
	printf("%s\n", args);
	return 0;
}
