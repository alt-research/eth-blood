/* Sets how much memory glibc keeps for itself. Other C libraries have no such settings. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <stdlib.h>
#include <unistd.h>
#ifdef __linux__
#include <sched.h>
#endif
#ifdef __GLIBC__
#include <malloc.h>
#endif

/* Gives 1 if all was taken, or if there is nothing to set. */
int heap_keep_less(int arenas, int map_from, int trim_from) {
#ifdef __GLIBC__
    int ok = mallopt(M_ARENA_MAX, arenas);
    ok &= mallopt(M_MMAP_THRESHOLD, map_from);
    ok &= mallopt(M_TRIM_THRESHOLD, trim_from);
    return ok;
#else
    (void)arenas;
    (void)map_from;
    (void)trim_from;
    return 1;
#endif
}

/* How many cores this process may use, or 0 if the system doesn't tell. */
int heap_cores(void) {
#ifdef __linux__
    cpu_set_t all;
    if (sched_getaffinity(0, sizeof all, &all) == 0) return CPU_COUNT(&all);
#endif
    long many = sysconf(_SC_NPROCESSORS_ONLN);
    return many > 0 && many < 1 << 20 ? (int)many : 0;
}
