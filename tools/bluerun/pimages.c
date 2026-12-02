// pimages.c - list the images dyld has loaded in another process (TASK_DYLD_INFO), shared-cache images skipped
// unless -a. Root, task_for_pid entitlement (tsample.ent).
//
//   pimages [-a] PID
//
// Copyright (c) 2026 pixel3-ios. MIT licence.
#include <mach-o/dyld_images.h>
#include <mach/mach.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int rd(task_t t, uint64_t a, void *out, size_t n)
{
	vm_size_t got = 0;
	return vm_read_overwrite(t, (vm_address_t)a, n, (vm_address_t)out, &got) == KERN_SUCCESS && got == n;
}

int main(int argc, char **argv)
{
	int all = argc > 2 && strcmp(argv[1], "-a") == 0;
	if (argc < 2 + all) {
		fprintf(stderr, "usage: pimages [-a] PID\n");
		return 2;
	}
	task_t t;
	if (task_for_pid(mach_task_self(), atoi(argv[1 + all]), &t) != KERN_SUCCESS) {
		perror("task_for_pid");
		return 1;
	}
	struct task_dyld_info di;
	mach_msg_type_number_t n = TASK_DYLD_INFO_COUNT;
	if (task_info(t, TASK_DYLD_INFO, (task_info_t)&di, &n) != KERN_SUCCESS)
		return 1;
	struct dyld_all_image_infos ai;
	if (!rd(t, di.all_image_info_addr, &ai, sizeof(ai)))
		return 1;
	printf("pimages: %u images\n", ai.infoArrayCount);
	for (uint32_t i = 0; i < ai.infoArrayCount; i++) {
		struct dyld_image_info ii;
		char path[512] = "?";
		if (!rd(t, (uint64_t)(uintptr_t)ai.infoArray + i * sizeof(ii), &ii, sizeof(ii)))
			continue;
		for (int k = 0; k < (int)sizeof(path) - 1; k++) {
			if (!rd(t, (uint64_t)(uintptr_t)ii.imageFilePath + k, path + k, 1) || path[k] == 0)
				break;
			path[k + 1] = 0;
		}
		if (all || (uint64_t)(uintptr_t)ii.imageLoadAddress < 0x180000000ULL)
			printf("  %#llx %s\n", (unsigned long long)(uintptr_t)ii.imageLoadAddress, path);
	}
	return 0;
}
