/* Sets how much memory glibc keeps for itself. Other C libraries have no such settings. */
#include <stdlib.h>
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
