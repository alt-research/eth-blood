#!/usr/bin/env python3
"""What does ethblood do when the disk fails after a block was called valid?

    tools/bad-disk.py ETHBLOOD COUNT [SEED]

One client builds a chain. Then COUNT others get its blocks, each on a disk that fails at some moment: a sync that fails once, or all from
then on, a write that fails once, a disk that is full from then on, a write that takes only half of its bytes, or a write of the client's
note of how far its log goes (the file `last`) that fails once. The last two are no faults: the client writes the rest with a second call,
and it goes on without the note, which it needs for nothing. After the others

1. no answer may be VALID, also not for blocks that were valid before, although the disk may be well again. The client says once why.
2. After a new start (from a kill or an orderly end) it goes on from the last block that it chose, and says so.
3. If the power goes right after that new start, that block is still there. If it goes before any new start, all blocks are there that a sync
   had covered, one of the log and one of the block's own file. Either way the client starts, knows the right state, and goes on with the next blocks.

Linux tells of a sync that failed only once. Then it takes the bytes for written: they are there to read, and the next sync says that all is
well, but they may be gone when the power goes. So here a byte counts as lost after a failed sync, whatever later ones say, until somebody
writes it again. What wasn't on the disk reads as zeros after a power cut.

It needs Linux, Python 3 and a C compiler as `cc`, but neither root nor a disk of its own: a small library is loaded before the C library
(LD_PRELOAD) and stands before its calls. All folders are in TMPDIR. 100 cases take about 40 seconds. The same SEED (1) gives the same
cases. THREADS says how many clients run at once (8), and KEEP=1 keeps the folders of wrong cases. The program ends with 1 if anything was
wrong.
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

KINDS = "one sync", "all syncs", "one write", "full disk", "half a write", "the note"
HARMLESS = "half a write", "the note"
# The calls count once the file BAD_ARM is there. Each one is written down after it, and a sync before it as well.
LIBRARY = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static _Atomic long syncs, writes, notes;
static _Atomic int is_full;
static void note(const char *what, int fd, long at, long many) {
    static int log = -1;
    int before = errno;
    char from[64], file[512], line[800];
    struct timespec t;
    if (log < 0) log = open(getenv("BAD_LOG"), O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
    clock_gettime(CLOCK_REALTIME, &t);
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(from, file, sizeof file - 1);
    file[n < 0 ? 0 : n] = 0;
    n = snprintf(line, sizeof line, "%ld.%06ld %s %ld %ld %s\n", (long)t.tv_sec, t.tv_nsec / 1000, what, at, many, file);
    if (write(log, line, n) < 0) abort();
    errno = before;
}
/* Whether this call is the one, or one after it if they all fail */
static int is_turn(_Atomic long *count, const char *one, const char *other, const char *all) {
    const char *kind = getenv("BAD_KIND");
    if (!kind || access(getenv("BAD_ARM"), F_OK)) return 0;
    long now = atomic_fetch_add(count, 1) + 1, turn = atol(getenv("BAD_AT"));
    return ((!strcmp(kind, one) || !strcmp(kind, other)) && now == turn) || (!strcmp(kind, all) && now >= turn);
}
static int is_note(int fd) {
    char from[64], file[512];
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(from, file, sizeof file);
    return n > 5 && !memcmp(file + n - 5, "/last", 5);
}
#define NEXT(name) static __typeof__(name) *real; if (!real) real = (__typeof__(name) *)dlsym(RTLD_NEXT, #name)
static int synced(int (*real)(int), int fd) {
    int fails = is_turn(&syncs, "one sync", "one sync", "all syncs");
    note("begin", fd, 0, 0);
    int out = fails ? -1 : real(fd);
    if (fails) errno = EIO;
    note(out ? "failed" : "synced", fd, 0, 0);
    return out;
}
int fdatasync(int fd) { NEXT(fdatasync); return synced(real, fd); }
int fsync(int fd) { NEXT(fsync); return synced(real, fd); }
ssize_t pwrite(int fd, const void *b, size_t n, off_t at) {
    NEXT(pwrite);
    const char *kind = getenv("BAD_KIND");
    int before = errno, noted = is_note(fd);
    errno = before;
    int fails = noted ? is_full || is_turn(&notes, "the note", "the note", "") : is_turn(&writes, "one write", "half a write", "full disk");
    int is_half = fails && !strcmp(kind, "half a write");
    if (fails && !strcmp(kind, "full disk")) is_full = 1;
    if (fails && !is_half) {
        note("refused", fd, at, n);
        errno = strcmp(kind, "full disk") ? EIO : ENOSPC;
        return -1;
    }
    ssize_t out = real(fd, b, is_half ? n / 2 : n, at);
    note(is_half ? "half" : "wrote", fd, at, out);
    return out;
}
"""
SAFE, WAITS, LOST = 0, 1, 2
AGAIN = bytes([SAFE, WAITS, WAITS]) + bytes(253)


class Client(torn.Quiet):
    def news(self, it):
        return torn.give(self, it)

    def point(self, head):
        return self.engine.full("engine_forkchoiceUpdatedV3", {"headBlockHash": head, "safeBlockHash": torn.ZERO, "finalizedBlockHash": torn.ZERO}, None)


def calls_in(log):
    for line in open(log):
        now, what, at, many, file = line.rstrip("\n").split(" ", 4)
        yield float(now), what, int(at), int(many), file


def left_by(log, end=None):
    """What became of each byte that was written, by its file, and the moment before which all is safe: the last sync of a log that went well
    hadn't begun yet, and nothing was in the files of blocks that isn't on the disk"""
    files, begun, sure, open_since = collections.defaultdict(bytearray), {}, 0, {}
    # When the bytes came that are in these files and not on the disk, and how many of them were there when a sync began
    waiting, covered = collections.defaultdict(list), {}
    for now, what, at, many, file in calls_in(log):
        if end is not None and now > end:
            break
        all_of = files[file]
        if what in ("wrote", "half"):
            if len(all_of) < at:
                all_of += bytes(at - len(all_of))
            old = all_of[at : at + many].translate(AGAIN)
            all_of[at : at + many] = old + bytes([WAITS]) * (many - len(old))
            if "/history/" in file:
                waiting[file].append(now)
        elif what == "begin":
            # What gets written from now on isn't covered.
            begun[file], open_since[file], covered[file] = len(all_of), now, len(waiting[file])
        elif what in ("synced", "failed"):
            size = begun.pop(file, 0)
            all_of[:size] = all_of[:size].replace(bytes([WAITS]), bytes([SAFE if what == "synced" else LOST]))
            if what == "synced":
                del waiting[file][: covered.pop(file, 0)]
                if "/wal-" in file:
                    sure = open_since[file]
    return files, min([sure, *(it[0] for it in waiting.values() if it)])


def cut_power(client, log, to):
    """A copy of the client's folder without what the disk never got"""
    files, sure = left_by(log)
    shutil.copytree(client.folder, to, ignore=lambda _, names: [n for n in names if n == "LOCK"])
    gone = 0
    for file, how in files.items():
        path = to + file.removeprefix(client.folder)
        # A folder can be synced too, and a file can be gone.
        if not os.path.isfile(path):
            continue
        data = bytearray(open(path, "rb").read())
        for it in re.finditer(rb"[\x01\x02]+", bytes(how[: len(data)])):
            # Nobody syncs the note.
            gone += 0 if file.endswith("/last") else it.end() - it.start()
            data[it.start() : it.end()] = bytes(it.end() - it.start())
        with open(path, "wb") as f:
            f.write(data)
    return gone, sure


def one_case(program, chain, top, number, kind, turn, dice):
    """Gives what became of it, and whether that is right."""
    folder = "%s/case%d" % (top, number)
    os.mkdir(folder)
    client = Client.__new__(Client)
    client.folder, client.genesis, client.contract = folder + "/node", torn.GENESIS, chain.contract
    client.tables = dice.choice((20_000, 200_000, 1_000_000))
    os.mkdir(client.folder)
    log, arm = folder + "/calls", folder + "/armed"
    for name, extra in (("bad", 'BAD_KIND="%s" BAD_AT=%d BAD_ARM=%s' % (kind, turn, arm)), ("well", "")):
        with open("%s/%s" % (folder, name), "w") as f:
            f.write('#!/bin/sh\nexec env LD_PRELOAD=%s/bad.so BAD_LOG=%s %s %s "$@"\n' % (top, log, extra, program))
        os.chmod("%s/%s" % (folder, name), 0o755)
    client.program, wrong, chosen, asked = folder + "/bad", [], [], []
    try:
        client.start()
        client.first()
        for i, (head, built, _, _) in enumerate(chain.blocks):
            if i == 3:
                open(arm, "w").close()
            began = time.time()
            said = client.news(built)
            asked.append((began, said))
            if (said.get("result") or {}).get("status") != "VALID":
                break
            began = time.time()
            said = client.point(head)
            asked.append((began, said))
            if "error" in said:
                break
            chosen.append((time.time(), i))
            time.sleep(dice.choice((0, 0.005, 0.03)))
        failed = next((now for now, what, _, _, _ in calls_in(log) if what in ("failed", "refused", "half")), None)
        if failed is None:
            return "the fault came too late", True
        is_fine = kind in HARMLESS and len(chosen) == len(chain.blocks)
        if not is_fine:
            # The disk is well again, but nobody can know that.
            answers = [client.news(chain.blocks[k][1]) for k in (i, max(i - 1, 0), 0, i + 1) if k < len(chain.blocks)]
            answers += [client.point(chain.blocks[k][0]) for k in (i, max(i - 1, 0))]
            for it in answers + [asked[-1][1]]:
                if "error" not in it or "the database has a fault" not in it["error"]["message"]:
                    wrong.append("an answer after the fault: %s" % str(it)[:150])
            # The call that failed is over a moment before it's written down, and the client needs another one to take notice. If the machine
            # is busy, that can take 14 ms.
            late = [now - failed for now, said in asked if now > failed + 0.1 and "error" not in said]
            if late:
                wrong.append("%d answers were fine up to %.0f ms after the fault" % (len(late), 1000 * max(late)))
            until = time.time() + 2
            while "the database has a fault" not in client.said() and time.time() < until:
                time.sleep(0.02)
        if client.said().count("the database has a fault") != (0 if is_fine else 1):
            wrong.append("it doesn't say once why: %s" % client.said().split("\n")[1:])
        client.stop(dice.choice((signal.SIGKILL, signal.SIGTERM)))
        last = chosen[-1][1] if chosen else -1

        # The power goes before a new start.
        cut = folder + "/cut"
        gone, sure = cut_power(client, log, cut)
        least = max([k for told, k in chosen if told < sure], default=-1)
        what, first = chain.judge(program, cut, 6)
        if what != "all right" or first < least:
            wrong.append("after a power cut before a new start: %s, from %s, and %d had been synced" % (what, first, least))

        # A new start, and the power goes right then.
        client.program = folder + "/well"
        client.start()
        found = re.search(r"goes on from block (\d+), (0x[0-9a-f]{64})", client.said())
        at = chain.at.get(found[2], -1) if found else None
        if at is None or at < last:
            wrong.append("a new start says %s, and block %d was chosen" % (client.said().split("\n")[:2], last + 1))
        if is_fine and re.search("lost|damaged", client.said()):
            wrong.append("a new start says that something is lost: %s" % client.said()[-300:])
        client.stop(signal.SIGKILL)
        cut = folder + "/cut2"
        gone_later, _ = cut_power(client, log, cut)
        what, first = chain.judge(program, cut, 6)
        if what != "all right" or first < (at or 0):
            wrong.append("after a power cut after a new start at block %d: %s, from %s, %d bytes gone" % ((at or 0) + 1, what, first, gone_later))
        kind += ", and all blocks came through" if is_fine else ""
        how = "%s: %s" % (kind, "right, and the disk lacked bytes before the new start" if gone else "right")
        return ("%s: WRONG: %s" % (kind, "; ".join(wrong)) if wrong else how), not wrong
    except SystemError as why:
        wrong.append("it doesn't start: %s" % str(why)[-300:])
        return "%s: WRONG: %s" % (kind, wrong[-1]), False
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
    top, counts, bad = tempfile.mkdtemp(prefix="bad-disk."), collections.Counter(), 0
    try:
        with open(top + "/bad.c", "w") as f:
            f.write(LIBRARY)
        subprocess.run(["cc", "-O2", "-Wall", "-shared", "-fPIC", "-o", top + "/bad.so", top + "/bad.c", "-ldl"], check=True)
        builder, dice = torn.Quiet.__new__(torn.Quiet), random.Random(seed)
        os.mkdir(top + "/first")
        builder.program, builder.folder, builder.genesis = program, top + "/first", torn.GENESIS
        builder.start()
        try:
            chain = torn.Chain(builder, 40, dice, lambda i: None)
        finally:
            builder.kill()

        def finish(what, is_right):
            nonlocal bad
            counts[what if is_right else what.split(": WRONG")[0] + ": WRONG"] += 1
            bad += not is_right
            if not is_right and bad <= 10:
                print(what, flush=True)

        jobs = ((one_case, program, chain, top, i, KINDS[i % len(KINDS)], dice.randrange(1, 40), random.Random(seed * 1000 + i)) for i in range(count))
        torn.in_turns(jobs, finish)
    finally:
        if bad and os.environ.get("KEEP"):
            print("kept in " + top)
        else:
            shutil.rmtree(top, ignore_errors=True)
    for what, many in sorted(counts.items()):
        print("%6d  %s" % (many, what))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
