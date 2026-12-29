#!/usr/bin/env python3
"""What does ethblood do when its disk is full, and when there is room again?

    tools/full-disk.py ETHBLOOD COUNT [SEED]

One client builds a chain. Then COUNT others get its blocks, each on a disk of its own that gets full at some moment: when a file with packed
blocks is written, a new block, the log, a table, a merge, the list of files or the note of how far the log goes, or at any time. As on a real
disk, a write takes what still fits and then fails, a new file may need room too, and what is deleted gives room back. Then

1. no answer may be VALID, although some room may come back. The client says once why, and that the disk is full.
2. In half of the cases it starts while there is hardly any room. It may refuse if it says that the disk is full, or go on as far as it can.
3. Once there is room it starts, goes on from the last block that it chose, says of no block that it is lost, knows the right state, takes all
   the other blocks, and `--examine on` is content.

It needs Linux, Python 3 and a C compiler as `cc`, but neither root nor a disk of its own: a small library is loaded before the C library
(LD_PRELOAD) and counts the pages of the files in the client's folder. It doesn't know what a real file system needs for itself. THREADS
says how many clients run at once (8), and KEEP=1 keeps the folders of wrong cases. The program ends with 1 if anything was wrong, or if one
of the moments never came.
"""
import collections
import importlib.util
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("torn_store", here + "/torn-store.py")
torn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(torn)

# What is written when the disk gets full, as a pattern for the file's path, and how often that is written at least while the chain runs
MOMENTS = {
    "packed blocks": ("*/history/*.tmp", 3), "a new block": ("*.raw", 60), "the log": ("*/wal-*", 60), "a table": ("*.sst*", 4),
    "the list of files": ("*/MANIFEST*", 6), "the note": ("*/last", 60), "any": ("*", 250),
}
# FULL_FOLDER has the files. The file FULL_ROOM says how many bytes they may have; without it there is no limit. With FULL_NAME, the FULL_AT-th
# write to a file with such a path makes this limit: FULL_LEFT bytes more than there are. FULL_LOG gets a line for each write that fails.
LIBRARY = r"""
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <fnmatch.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static long turns;
#define NEXT(name) static __typeof__(name) *real; if (!real) real = (__typeof__(name) *)dlsym(RTLD_NEXT, #name)
#define PAGES(n) (((n) + 4095) / 4096 * 4096)
static long used(const char *folder) {
    long sum = 0;
    DIR *d = opendir(folder);
    if (!d) return 0;
    for (struct dirent *it; (it = readdir(d));) {
        char path[1024];
        struct stat s;
        if (!strcmp(it->d_name, ".") || !strcmp(it->d_name, "..")) continue;
        snprintf(path, sizeof path, "%s/%s", folder, it->d_name);
        if (lstat(path, &s)) continue;
        sum += S_ISDIR(s.st_mode) ? 4096 + used(path) : PAGES(s.st_size);
    }
    closedir(d);
    return sum;
}
/* How much still fits */
static long room(void) {
    char text[32] = {0};
    int fd = open(getenv("FULL_ROOM"), O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 1L << 40;
    if (read(fd, text, sizeof text - 1) < 0) abort();
    close(fd);
    long left = atol(text) - used(getenv("FULL_FOLDER"));
    return left > 0 ? left : 0;
}
static void put(const char *path, int how, const char *text) {
    static __typeof__(write) *real;
    if (!real) real = (__typeof__(write) *)dlsym(RTLD_NEXT, "write");
    int fd = open(path, O_WRONLY | O_CREAT | O_CLOEXEC | how, 0644);
    if (fd < 0 || real(fd, text, strlen(text)) < 0) abort();
    close(fd);
}
static void refused(const char *path) {
    char line[1100];
    snprintf(line, sizeof line, "%s\n", path);
    put(getenv("FULL_LOG"), O_APPEND, line);
}
/* The disk may get full with this write to a file. */
static void look(const char *path) {
    const char *name = getenv("FULL_NAME");
    if (!name || fnmatch(name, path, 0) || ++turns != atol(getenv("FULL_AT"))) return;
    char text[32];
    snprintf(text, sizeof text, "%ld", used(getenv("FULL_FOLDER")) + atol(getenv("FULL_LEFT")));
    put(getenv("FULL_ROOM"), O_TRUNC, text);
}
/* The path of a file in the folder, or nothing for other ones */
static const char *ours(int fd, char *path, size_t size) {
    char from[64];
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(from, path, size - 1);
    path[n < 0 ? 0 : n] = 0;
    const char *folder = getenv("FULL_FOLDER");
    return folder && !strncmp(path, folder, strlen(folder)) ? path : NULL;
}
static ssize_t written(int fd, const void *b, size_t n, off_t at, int is_at) {
    static __typeof__(write) *plain;
    static __typeof__(pwrite) *placed;
    if (!plain) plain = (__typeof__(write) *)dlsym(RTLD_NEXT, "write");
    if (!placed) placed = (__typeof__(pwrite) *)dlsym(RTLD_NEXT, "pwrite");
    char path[1024];
    int before = errno;
    if (!ours(fd, path, sizeof path)) { errno = before; return is_at ? placed(fd, b, n, at) : plain(fd, b, n); }
    pthread_mutex_lock(&lock);
    struct stat s;
    fstat(fd, &s);
    if (!is_at) at = lseek(fd, 0, SEEK_CUR);
    look(path);
    /* Pages that the file has are free to write. */
    long end = PAGES(s.st_size), fits = end + room() / 4096 * 4096 - at;
    ssize_t out = -1;
    errno = before;
    if (n && fits <= 0) { refused(path); errno = ENOSPC; }
    else out = is_at ? placed(fd, b, (long)n > fits ? (size_t)fits : n, at) : plain(fd, b, (long)n > fits ? (size_t)fits : n);
    pthread_mutex_unlock(&lock);
    return out;
}
ssize_t pwrite(int fd, const void *b, size_t n, off_t at) { return written(fd, b, n, at, 1); }
ssize_t write(int fd, const void *b, size_t n) { return written(fd, b, n, 0, 0); }
/* A new file needs a page if FULL_NEW is there, as in some file systems. */
static int no_room(const char *path, int how) {
    const char *folder = getenv("FULL_FOLDER");
    if (!(how & O_CREAT) || !getenv("FULL_NEW") || strncmp(path, folder, strlen(folder)) || !access(path, F_OK) || room() >= 4096) return 0;
    refused(path);
    errno = ENOSPC;
    return 1;
}
int open(const char *path, int how, ...) {
    NEXT(open);
    va_list more;
    va_start(more, how);
    int mode = how & O_CREAT ? va_arg(more, int) : 0;
    va_end(more);
    return path[0] == '/' && no_room(path, how) ? -1 : real(path, how, mode);
}
int statvfs(const char *path, struct statvfs *s) {
    NEXT(statvfs);
    int out = real(path, s);
    s->f_bavail = room() / 4096;
    s->f_frsize = 4096;
    return out;
}
"""


class Client(torn.Quiet):
    def point(self, head):
        return self.engine.full("engine_forkchoiceUpdatedV3", {"headBlockHash": head, "safeBlockHash": torn.ZERO, "finalizedBlockHash": self.final}, None)


def feed(client, chain, first):
    """Gives the blocks from `first` on, until one isn't taken. Gives the last one that was chosen, and that answer, or None."""
    done = first - 1
    for i in range(first, len(chain.blocks)):
        head, built, _, _ = chain.blocks[i]
        client.final = chain.blocks[i - 3][0] if i >= 3 else torn.ZERO
        said = torn.give(client, built)
        if (said.get("result") or {}).get("status") != "VALID":
            return done, said
        said = client.point(head)
        if "error" in said:
            return done, said
        done = i
        time.sleep(client.pause)
    return done, None


def is_told(said):
    return "is full: only" in said


def one_case(program, chain, top, number, moment, dice):
    """Gives what became of it, and whether that is right."""
    folder = "%s/case%d" % (top, number)
    os.makedirs(folder + "/node/data")
    client = Client.__new__(Client)
    client.folder, client.genesis, client.contract = folder + "/node", torn.GENESIS, chain.contract
    client.tables, client.pause = dice.choice((20_000, 20_000, 200_000, 1_000_000)), dice.choice((0, 0.003, 0.02))
    name, often = MOMENTS[moment]
    # Few bytes at most, so that it is really this write, or a bit more, so that something else can come
    left, limit = dice.choice((0, 0, 4096, 20_000, 200_000)), folder + "/room"
    extra = 'FULL_NAME="%s" FULL_AT=%d FULL_LEFT=%d' % (name, dice.randrange(1, often + 1), left)
    base = "LD_PRELOAD=%s/full.so FULL_FOLDER=%s/node/data FULL_ROOM=%s FULL_LOG=%s/refused" % (top, folder, limit, folder)
    base += " FULL_NEW=1" if dice.random() < 0.5 else ""
    for what, more in (("filling", extra), ("full", "")):
        with open(folder + "/" + what, "w") as f:
            f.write('#!/bin/sh\nexec env %s %s %s "$@"\n' % (base, more, program))
        os.chmod(folder + "/" + what, 0o755)
    client.program, wrong, last = folder + "/filling", [], -1
    try:
        try:
            client.start()
            last, answer = feed(client, chain, 0)
            if answer is None:
                if not os.path.exists(folder + "/refused"):
                    return "%s: the disk had room for all" % moment, True
                # Something else than a block had no room, or it had none just at the end.
                time.sleep(0.5)
            where = open(folder + "/refused").read().split("\n")[0].rsplit("/", 1)[-1] if os.path.exists(folder + "/refused") else "nothing"
            is_harmless = answer is None and "has a fault" not in client.said()
            if not is_harmless:
                again = [torn.give(client, chain.blocks[k][1]) for k in (last + 1, last, 0) if 0 <= k < len(chain.blocks)] + ([answer] if answer else [])
                for it in again:
                    if "error" not in it or "the database has a fault" not in it["error"]["message"]:
                        wrong.append("an answer after the fault: %s" % str(it)[:150])
                until = time.time() + 2
                while "the database has a fault" not in client.said() and time.time() < until:
                    time.sleep(0.02)
                if client.said().count("the database has a fault") != 1 or not is_told(client.said()):
                    wrong.append("it doesn't say once that the disk is full: %s" % client.said().split("\n")[1:])
            client.stop(dice.choice((signal.SIGKILL, signal.SIGTERM)))
        except SystemError as why:
            # It was full before the client was there.
            where, is_harmless = "the start", False
            if not is_told(str(why)):
                wrong.append("it doesn't start, and doesn't say that the disk is full: %s" % str(why)[-300:])

        still = "not tried"
        if dice.random() < 0.5 and os.path.exists(limit):
            client.program = folder + "/full"
            try:
                client.start()
                done, answer = feed(client, chain, max(last, 0))
                last, still = max(last, done), "it started, and took %s" % ("all" if answer is None else "no more" if done <= last else "some more")
                time.sleep(0.2)
                if re.search("lost|damaged", client.said()):
                    wrong.append("it says on the full disk that something is lost: %s" % client.said()[-300:])
                client.stop(dice.choice((signal.SIGKILL, signal.SIGTERM)))
            except SystemError as why:
                still = "it didn't start"
                if not is_told(str(why)):
                    wrong.append("on the full disk it doesn't say why it can't start: %s" % str(why)[-300:])

        # Now there is room.
        if os.path.exists(limit):
            os.remove(limit)
        client.program = program
        client.start()
        found = re.search(r"goes on from block (\d+), (0x[0-9a-f]{64})", client.said())
        at = chain.at.get(found[2], -1) if found else -1
        if at < last:
            wrong.append("with room again it says %s, and block %d was chosen" % (client.said().split("\n")[:2], last + 1))
        if re.search("lost|damaged", client.said()):
            wrong.append("with room again it says that something is lost: %s" % client.said()[-300:])
        client.stop(signal.SIGTERM)
        what, first = chain.judge(program, client.folder, len(chain.blocks))
        if what != "all right" or first < last:
            wrong.append("with room again: %s, from %s, and %d was chosen" % (what, first, last))
        where = re.sub(r"^[0-9a-f]{8}-|(?<=-)[0-9a-f]+", "#", where)
        how = "%s: full at %s%s; while it was full: %s" % (moment, where, ", which did no harm" if is_harmless else "", still)
        return ("%s: WRONG: %s" % (how, "; ".join(wrong)) if wrong else how), not wrong
    except OSError as why:
        # Nobody answers. A client may refuse blocks, but never end by itself.
        time.sleep(0.5)
        wrong.append("%r, the client's end is %s, and it said: %s" % (why, client.process.poll(), client.said()[-600:]))
        return "%s: WRONG: %s" % (moment, "; ".join(wrong)), False
    except SystemError as why:
        wrong.append("with room again it doesn't start: %s" % str(why)[-300:])
        return "%s: WRONG: %s" % (moment, "; ".join(wrong)), False
    finally:
        if getattr(client, "process", None):
            client.kill()
        if not (wrong and os.environ.get("KEEP")):
            shutil.rmtree(folder)


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__.strip())
    program, count = os.path.abspath(sys.argv[1]), int(sys.argv[2])
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else random.randrange(10**6)
    print("seed %d" % seed, flush=True)
    torn.HISTORY = torn.history(seed)
    top, counts, bad = tempfile.mkdtemp(prefix="full-disk."), collections.Counter(), 0
    try:
        with open(top + "/full.c", "w") as f:
            f.write(LIBRARY)
        subprocess.run(["cc", "-O2", "-Wall", "-shared", "-fPIC", "-o", top + "/full.so", top + "/full.c", "-ldl", "-lpthread"], check=True)
        builder, dice = torn.Quiet.__new__(torn.Quiet), random.Random(seed)
        os.mkdir(top + "/first")
        builder.program, builder.folder, builder.genesis = program, top + "/first", torn.GENESIS
        builder.start()
        try:
            chain = torn.Chain(builder, 60, dice, lambda i: None)
        finally:
            builder.kill()

        def finish(what, is_right):
            nonlocal bad
            counts[what if is_right else what.split(": WRONG")[0] + ": WRONG"] += 1
            bad += not is_right
            if not is_right and bad <= 10:
                print(what, flush=True)

        kinds = list(MOMENTS)
        jobs = ((one_case, program, chain, top, i, kinds[i % len(kinds)], random.Random(seed * 1000 + i)) for i in range(count))
        torn.in_turns(jobs, finish)
        for what, n in sorted(counts.items()):
            print("%6d  %s" % (n, what))
        missing = [it for it in kinds if count >= 10 * len(kinds) and not any(what.startswith(it + ": full") for what in counts)]
        print("%d wrong%s" % (bad, ", and never full at: %s" % ", ".join(missing) if missing else ""))
        return bad or missing
    finally:
        if not (bad and os.environ.get("KEEP")):
            shutil.rmtree(top)


if __name__ == "__main__":
    sys.exit(bool(main()))
