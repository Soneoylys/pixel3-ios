/*
 * bgrun SECS OUT PROGRAM [ARG...]: start PROGRAM detached (own session) with stdout and stderr to OUT, kill it
 * after SECS, and return at once. For capturing a stream (oslog -p biometrickitd) while bluesh runs other commands.
 */
#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	if (argc < 4)
		return 2;
	if (fork() != 0)
		return 0;
	setsid();
	int fd = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
	pid_t pid = fork();
	if (pid == 0) {
		dup2(fd, 1);
		dup2(fd, 2);
		open("/dev/null", O_RDONLY);
		execv(argv[3], argv + 3);
		_exit(127);
	}
	sleep(atoi(argv[1]));
	kill(pid, SIGTERM);
	sleep(1);
	kill(pid, SIGKILL);
	return 0;
}
