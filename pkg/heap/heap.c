/* Sets how much memory glibc keeps for itself. Other C libraries have no such settings. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#ifdef __linux__
#include <sched.h>
#endif
#ifdef __GLIBC__
#include <malloc.h>
#if __GLIBC_PREREQ(2, 33)
#define HAS_IDLE
#endif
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

/* How many MB of memory the heaps hold that nobody uses, or -1 if that isn't known. It asks each heap in turn, and whoever needs that one waits. */
int heap_idle(void) {
#ifdef HAS_IDLE
    unsigned long all, resident, shared;
    FILE *f = fopen("/proc/self/statm", "re");
    if (!f) return -1;
    int found = fscanf(f, "%lu %lu %lu", &all, &resident, &shared);
    fclose(f);
    if (found != 3 || resident < shared) return -1;
    struct mallinfo2 now = mallinfo2();
    size_t own = (size_t)(resident - shared) * (size_t)sysconf(_SC_PAGESIZE), used = now.uordblks + now.hblkhd;
    return own > used ? (int)((own - used) >> 20) : 0;
#else
    return -1;
#endif
}

/* Gives the system all whole pages that nobody uses. */
void heap_give_back(void) {
#ifdef __GLIBC__
    malloc_trim(0);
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
