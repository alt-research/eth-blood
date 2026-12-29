/* Asks the system to read a part of a file into its memory soon. This doesn't wait, and nothing depends on it. The standard library of
   Blood has no such call. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <unistd.h>

/* `path` ends with a zero. */
void read_ahead_ask(const uint8_t *path, uint64_t first, uint64_t len) {
#ifdef POSIX_FADV_WILLNEED
    int fd = open((const char *)path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return;
    (void)posix_fadvise(fd, (off_t)first, (off_t)len, POSIX_FADV_WILLNEED);
    close(fd);
#else
    (void)path, (void)first, (void)len;
#endif
}
