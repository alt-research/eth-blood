/* How many bytes a program without special rights can still write to the disk of this folder. The struct differs between systems, and the
   standard library of Blood has no such call. */
#define _DEFAULT_SOURCE
#include <stdint.h>
#include <sys/statvfs.h>

/* `path` ends with a zero. Gives the largest number if the system doesn't say. */
uint64_t disk_room_left(const uint8_t *path) {
    struct statvfs it;
    if (statvfs((const char *)path, &it) != 0) return UINT64_MAX;
    return (uint64_t)it.f_bavail * (uint64_t)(it.f_frsize ? it.f_frsize : it.f_bsize);
}
