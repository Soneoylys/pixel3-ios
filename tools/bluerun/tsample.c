// tsample.c - sample another process's threads (iOS has no sample/spindump here): every 0.5 s, each thread's run
// state, CPU share and caller chain (frame pointers), as image + offset (and the symbol when dladdr has one).
// Shared-cache addresses are the same in every process, so they resolve locally; others print as raw addresses.
// Threads with an identical chain in a round are printed once with a count. Root, task_for_pid entitlement.
//
//   tsample PID [ROUNDS [DEPTH]]      default 4 rounds, 16 frames
//
// Copyright (c) 2026 pixel3-ios. MIT licence.
#include <dlfcn.h>
#include <mach/mach.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int rd(task_t t, uint64_t addr, uint64_t *out, int n)
{
	vm_size_t got = 0;
	return vm_read_overwrite(t, (vm_address_t)addr, n * 8, (vm_address_t)out, &got) == KERN_SUCCESS && got == (vm_size_t)n * 8;
}

static void where(uint64_t a, char *buf, size_t len)
{
	Dl_info d;
	if (a && dladdr((void *)a, &d) && d.dli_fname) {
		const char *b = strrchr(d.dli_fname, '/');
		snprintf(buf, len, "%s+0x%llx %s", b ? b + 1 : d.dli_fname, a - (uint64_t)d.dli_fbase,
		    d.dli_sname && strcmp(d.dli_sname, "<redacted>") ? d.dli_sname : "");
	} else
		snprintf(buf, len, "0x%llx", a);
}

int main(int argc, char **argv)
{
	if (argc < 2) { fprintf(stderr, "usage: tsample PID [ROUNDS [DEPTH]]\n"); return 2; }
	int pid = atoi(argv[1]), rounds = argc > 2 ? atoi(argv[2]) : 4, depth = argc > 3 ? atoi(argv[3]) : 16;
	task_t task;
	kern_return_t kr = task_for_pid(mach_task_self(), pid, &task);
	if (kr != KERN_SUCCESS) { printf("tsample: task_for_pid(%d): %d %s\n", pid, kr, mach_error_string(kr)); return 1; }
	static char seen[256][2048];
	static int count[256];
	for (int r = 0; r < rounds; r++) {
		if (r) usleep(500000);
		thread_act_array_t th;
		mach_msg_type_number_t n;
		if (task_threads(task, &th, &n) != KERN_SUCCESS) return 1;
		int ns = 0;
		for (mach_msg_type_number_t i = 0; i < n; i++) {
			struct thread_basic_info bi;
			mach_msg_type_number_t bc = THREAD_BASIC_INFO_COUNT;
			thread_info(th[i], THREAD_BASIC_INFO, (thread_info_t)&bi, &bc);
			arm_thread_state64_t st;
			mach_msg_type_number_t sc = ARM_THREAD_STATE64_COUNT;
			char chain[2048] = "", w[256];
			if (thread_get_state(th[i], ARM_THREAD_STATE64, (thread_state_t)&st, &sc) == KERN_SUCCESS) {
				uint64_t pc = arm_thread_state64_get_pc(st) & 0xfffffffffull, fp = arm_thread_state64_get_fp(st);
				where(pc, w, sizeof w);
				snprintf(chain, sizeof chain, "  %s\n", w);
				for (int f = 0; f < depth && fp; f++) {
					uint64_t fr[2];
					if (!rd(task, fp, fr, 2)) break;
					uint64_t ret = fr[1] & 0xfffffffffull;
					if (!ret) break;
					where(ret, w, sizeof w);
					size_t l = strlen(chain);
					snprintf(chain + l, sizeof chain - l, "  %s\n", w);
					if (fr[0] <= fp) break;
					fp = fr[0];
				}
			}
			char key[2100];
			snprintf(key, sizeof key, "state %d%s\n%s", bi.run_state, bi.cpu_usage > 50 ? " busy" : "", chain);
			int k;
			for (k = 0; k < ns && strcmp(seen[k], key); k++);
			if (k == ns && ns < 256) { strncpy(seen[ns], key, sizeof seen[0] - 1); count[ns++] = 0; }
			if (k < 256) count[k]++;
			mach_port_deallocate(mach_task_self(), th[i]);
		}
		vm_deallocate(mach_task_self(), (vm_address_t)th, n * sizeof(*th));
		printf("tsample: round %d, %u threads\n", r, n);
		for (int k = 0; k < ns; k++) printf("x%d %s", count[k], seen[k]);
	}
	return 0;
}
