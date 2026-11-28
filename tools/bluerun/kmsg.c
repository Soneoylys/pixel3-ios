// kmsg.c - print the kernel message buffer (dmesg; iOS has none): what the kernel logged before the USB live console
// (tools/usb-live.py) started, e.g. the boot's keybag load. Root only.
//
//   kmsg
//
// Copyright (c) 2026 pixel3-ios. MIT licence.
#include <stdio.h>
#include <stdlib.h>
#include <sys/sysctl.h>

int proc_kmsgbuf(void *buffer, unsigned int buffersize);

int main(void)
{
	unsigned int size = 0;
	size_t len = sizeof(size);
	if (sysctlbyname("kern.msgbuf", &size, &len, NULL, 0) != 0 || size == 0) size = 1 << 20;
	char *buf = malloc(size + 1);
	if (!buf) return 1;
	int n = proc_kmsgbuf(buf, size);
	if (n <= 0) { perror("kmsg: proc_kmsgbuf"); return 1; }
	fwrite(buf, 1, (size_t)n, stdout);
	return 0;
}
