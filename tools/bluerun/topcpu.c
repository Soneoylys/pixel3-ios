// topcpu.c - the processes that used the most CPU over SECS (proc_pid_rusage on every pid), at least MIN seconds
// (default 0.2; 0 lists every process). Root.
//
//   topcpu [SECS [MIN]]
//
// Copyright (c) 2026 pixel3-ios. MIT licence.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/resource.h>
#include <mach/mach_time.h>
int proc_pid_rusage(int, int, rusage_info_t *);
int proc_listallpids(void *, int);
int proc_name(int, void *, uint32_t);

int main(int c,char**v){int secs=c>1?atoi(v[1]):10;static int pids[4096];int n=proc_listallpids(pids,sizeof pids);static double t0[4096];
mach_timebase_info_data_t tb;mach_timebase_info(&tb);double k=(double)tb.numer/tb.denom/1e9;
for(int i=0;i<n;i++){struct rusage_info_v2 r;t0[i]=proc_pid_rusage(pids[i],RUSAGE_INFO_V2,(rusage_info_t*)&r)?-1:(r.ri_user_time+r.ri_system_time)*k;}
sleep(secs);
for(int i=0;i<n;i++){struct rusage_info_v2 r;if(t0[i]<0||proc_pid_rusage(pids[i],RUSAGE_INFO_V2,(rusage_info_t*)&r))continue;double d=(r.ri_user_time+r.ri_system_time)*k-t0[i];
if(d>=(c>2?atof(v[2]):0.2)){char nm[64]="?";proc_name(pids[i],nm,sizeof nm);printf("topcpu: %-24s pid %5d %.2f s (%.2f cores)\n",nm,pids[i],d,d/secs);}}
return 0;}
