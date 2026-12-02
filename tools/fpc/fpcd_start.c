/*
 * fpcd_start: the sweetfpcd launchd job's program on the Pixel 3. What Android's boot does before the FPC HAL and
 * what sweetfpcd (ios-redfin) does not do itself, run with qseeprobe (tools/qsee), in order:
 *   load-lib cmnlib64 (the TA needs it), rpmb-mode 1, km-setversion, km-hmac (keymaster shares the HAT HMAC key
 *   with the FPC TA and the gatekeeper; without it the enrol authorisation fails, LOG fpc38).
 * Then exec sweetfpcd with the remaining arguments. A failed step is logged and the next one still runs
 * (cmnlib64 already loaded after a sweetfpcd restart is expected).
 */
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

#define QSEE "/usr/local/bin/qseeprobe"
#define FPCD "/usr/local/bin/sweetfpcd"
#define FW   "/usr/local/share/fpc"

static void step(const char *a1, const char *a2, const char *a3)
{
	char *argv[] = { (char *)QSEE, (char *)a1, (char *)a2, (char *)a3, NULL };
	pid_t pid;
	int st = 0, e = posix_spawn(&pid, QSEE, NULL, NULL, argv, environ);
	if (e == 0)
		waitpid(pid, &st, 0);
	fprintf(stderr, "fpcd_start: qseeprobe %s%s%s -> %s %d\n", a1, a2 ? " " : "", a2 ? a2 : "",
	    e ? "spawn error" : "exit", e ? e : WEXITSTATUS(st));
}

int main(int argc, char **argv)
{
	step("load-lib", "cmnlib64", FW);
	step("rpmb-mode", "1", NULL);
	step("km-setversion", NULL, NULL);
	step("km-hmac", NULL, NULL);
	argv[0] = (char *)FPCD;
	execv(FPCD, argv);
	perror("fpcd_start: exec " FPCD);
	return 2;
}
