#!/usr/bin/env python3
"""What does ethblood do when the disk fails after a block was called valid?

    tools/bad-disk.py ETHBLOOD COUNT [SEED]

One client builds a chain. Then COUNT others get its blocks, each on a disk that fails at some moment: a sync that fails once, or all from
then on, a write that fails once, a disk that is full from then on, a write that takes only half of its bytes, or a write of the client's
note of how far its log goes (the file `last`) that fails once, or a write of a choice of the head that isn't in the log yet (`choices`).
The last three are no faults: the client writes the rest with a second call, it goes on without the note, which it needs for nothing, and
it waits with the choice until that is in the log. After the others

1. no answer may be VALID, also not for blocks that were valid before, although the disk may be well again. The client says once why.
2. After a new start (from a kill or an orderly end) it goes on from the last block that it chose, and says so.
3. If the power goes right after that new start, that block is still there. If it goes before any new start, all blocks are there that a sync
   had covered, one of the log and one of the block's own file. Either way the client starts, knows the right state, and goes on with the next blocks.

Linux tells of a sync that failed only once. Then it takes the bytes for written: they are there to read, and the next sync says that all is
well, but they may be gone when the power goes. So here a byte counts as lost after a failed sync, whatever later ones say, until somebody
writes it again. What wasn't on the disk reads as zeros after a power cut.

Then COUNT / 7 more cases have a disk that doesn't answer: from some sync on, none ends. The client goes on until too many blocks wait for the
disk. Nothing may be told as a fault, but SIGTERM has to end the client, and then 2. and 3. are looked at as for the others. In every case
SIGTERM has to end it within MOST_SECONDS, with one line about that, also if nobody reads what the client says (one case of its own).

It needs Linux, Python 3 and a C compiler as `cc`, but neither root nor a disk of its own: a small library is loaded before the C library
(LD_PRELOAD) and stands before its calls. All folders are in TMPDIR. 100 cases take about 40 seconds. The same SEED (1) gives the same
cases. THREADS says how many clients run at once (8), and KEEP=1 keeps the folders of wrong cases. The program ends with 1 if anything was
wrong.
"""
import collections
import http.client
import importlib.util
import itertools
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("torn_store", here + "/torn-store.py")
torn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(torn)

KINDS = "one sync", "all syncs", "one write", "full disk", "half a write", "the note", "the choice"
HARMLESS = "half a write", "the note", "the choice"
STUCK = "a sync that never ends"
# The client promises one second. The rest is for a machine with much else to do.
MOST_SECONDS = 2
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
static _Atomic long syncs, writes, notes, choices, stuck;
static _Atomic int is_full;
static void note(const char *what, int fd, long at, long many) {
    static int log = -1;
    int before = errno;
    char from[64], file[512], line[800];
    struct timespec t;
    if (log < 0) {
        log = open(getenv("BAD_LOG"), O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
        /* A kill may have cut the last line of the program before. */
        if (write(log, "\n", 1) < 0) abort();
    }
    clock_gettime(CLOCK_REALTIME, &t);
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(from, file, sizeof file - 1);
    file[n < 0 ? 0 : n] = 0;
    n = snprintf(line, sizeof line, "%ld.%06ld %s %ld %ld %s\n", (long)t.tv_sec, t.tv_nsec / 1000, what, at, many, file);
    if (write(log, line, n) < 0) abort();
    errno = before;
}
/* What gets into a log of the database, so that somebody can see when a choice of the head got there */
static void note_bytes(int fd, long at, const unsigned char *b, long n) {
    static int log = -1;
    int before = errno;
    char from[64], file[512], name[600];
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t k = readlink(from, file, sizeof file - 1);
    file[k < 0 ? 0 : k] = 0;
    if (strstr(file, "/wal-")) {
        snprintf(name, sizeof name, "%s.bytes", getenv("BAD_LOG"));
        if (log < 0) {
            log = open(name, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
            /* A kill may have cut the last line of the program before. */
            if (write(log, "\n", 1) < 0) abort();
        }
        char *line = malloc(2 * n + sizeof file + 64), *to = line;
        struct timespec t;
        clock_gettime(CLOCK_REALTIME, &t);
        to += sprintf(to, "%ld.%06ld %ld ", (long)t.tv_sec, t.tv_nsec / 1000, at);
        for (long i = 0; i < n; i++) { *to++ = "0123456789abcdef"[b[i] >> 4]; *to++ = "0123456789abcdef"[b[i] & 15]; }
        to += sprintf(to, " %s\n", file);
        if (write(log, line, to - line) < 0) abort();
        free(line);
    }
    errno = before;
}
/* Whether this call is the one, or one after it if they all fail */
static int is_turn(_Atomic long *count, const char *one, const char *other, const char *all) {
    const char *kind = getenv("BAD_KIND");
    if (!kind || access(getenv("BAD_ARM"), F_OK)) return 0;
    long now = atomic_fetch_add(count, 1) + 1, turn = atol(getenv("BAD_AT"));
    return ((!strcmp(kind, one) || !strcmp(kind, other)) && now == turn) || (!strcmp(kind, all) && now >= turn);
}
/* 1 for the client's note, and 2 for the choices that aren't in the log */
static int is_note(int fd) {
    char from[64], file[512];
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(from, file, sizeof file);
    if (n > 8 && !memcmp(file + n - 8, "/choices", 8)) return 2;
    return n > 5 && !memcmp(file + n - 5, "/last", 5);
}
#define NEXT(name) static __typeof__(name) *real; if (!real) real = (__typeof__(name) *)dlsym(RTLD_NEXT, #name)
static int synced(int (*real)(int), int fd) {
    int fails = is_turn(&syncs, "one sync", "one sync", "all syncs");
    note("begin", fd, 0, 0);
    if (is_turn(&stuck, "", "", "a sync that never ends")) {
        note("stuck", fd, 0, 0);
        for (;;) pause();
    }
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
    int fails = noted == 2 ? is_full || is_turn(&choices, "the choice", "the choice", "") : noted ? is_full || is_turn(&notes, "the note", "the note", "") : is_turn(&writes, "one write", "half a write", "full disk");
    int is_half = fails && !strcmp(kind, "half a write");
    if (fails && !strcmp(kind, "full disk")) is_full = 1;
    if (fails && !is_half) {
        note("refused", fd, at, n);
        errno = strcmp(kind, "full disk") ? EIO : ENOSPC;
        return -1;
    }
    note_bytes(fd, at, b, is_half ? n / 2 : n);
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
        parts = line.split(" ", 4)
        # A kill can cut a line, even a short one, where a page of the file ends. That's the same as a kill right before it.
        if len(parts) == 5 and line.endswith("\n"):
            now, what, at, many, file = parts
            yield float(now), what, int(at), int(many), file.rstrip("\n")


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


def came_to_log(log, choices):
    """When each choice of the head got into a log, or never. Its answer can come before that, when it's only in the file `choices`, which
    nobody syncs. So a sync covers a choice only if it began after this. A client that never writes them there must not get away with it, so
    the caller looks at that."""
    files, out = collections.defaultdict(bytearray), [float("inf")] * len(choices)
    for line in open(log + ".bytes") if os.path.exists(log + ".bytes") else ():
        parts = line.split(" ", 3)
        # A kill can cut a line. Then the write that it speaks of never began.
        if len(parts) < 4 or not line.endswith("\n"):
            continue
        now, at, data, file = parts[0], parts[1], parts[2], parts[3].rstrip("\n")
        it, at, data = files[file], int(at), bytes.fromhex(data)
        it += bytes(max(0, at - len(it)))
        it[at : at + len(data)] = data
        # Each sector of the log but the first begins with a byte of its own.
        plain = bytes(it[:512]) + b"".join(it[i + 1 : i + 512] for i in range(512, len(it), 512))
        for k, choice in enumerate(choices):
            if out[k] == float("inf") and choice in plain:
                out[k] = float(now)
    return out


def cut_power(client, log, to):
    """A copy of the client's folder without what the disk never got"""
    files, sure = left_by(log)
    shutil.copytree(client.folder, to, ignore=lambda _, names: [n for n in names if n in ("LOCK", "public.sock")])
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


def end(client, how, wrong):
    """Ends the client. SIGTERM has to do that soon, whatever the disk does, and the client says so."""
    if how == signal.SIGTERM:
        began = time.time()
        os.kill(client.process.pid, how)
        try:
            answer = client.process.wait(30)
        except subprocess.TimeoutExpired:
            wrong.append("SIGTERM doesn't end it in 30 s")
            client.process.kill()
            client.process.wait()
            return
        took = time.time() - began
        if took > MOST_SECONDS or answer or client.said().count("SIGTERM") != 1:
            wrong.append("SIGTERM took %.1f s, with the answer %d and %d lines" % (took, answer, client.said().count("SIGTERM")))
    else:
        client.stop(how)


def with_full_pipe(program, top):
    """SIGTERM while nobody reads what the client says, so that the line about its end can't be written. Gives what is wrong."""
    client = torn.Quiet.__new__(torn.Quiet)
    client.program, client.folder, client.genesis = "%s/pipe" % top, top + "/piped", torn.GENESIS
    os.mkdir(client.folder)
    os.mkfifo(top + "/fifo")
    reader = os.open(top + "/fifo", os.O_RDONLY | os.O_NONBLOCK)
    writer = os.open(top + "/fifo", os.O_WRONLY | os.O_NONBLOCK)
    with open(client.program, "w") as f:
        f.write('#!/bin/sh\nexec %s "$@" 2> %s/fifo\n' % (program, top))
    os.chmod(client.program, 0o755)
    try:
        client.start()
        for size in (4096, 1):
            try:
                while True:
                    os.write(writer, b"x" * size)
            except BlockingIOError:
                pass
        began = time.time()
        client.process.send_signal(signal.SIGTERM)
        try:
            answer, took = client.process.wait(30), time.time() - began
        except subprocess.TimeoutExpired:
            return "it doesn't end in 30 s"
        return "" if took <= MOST_SECONDS and answer == -signal.SIGALRM else "it took %.1f s, with the answer %d" % (took, answer)
    finally:
        client.kill()
        os.close(reader), os.close(writer)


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
        i = 0

        def go():
            nonlocal i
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

        if kind == STUCK:
            def try_it():
                try:
                    go()
                except (OSError, ValueError, http.client.HTTPException):
                    # The client has ended meanwhile.
                    pass

            goes = threading.Thread(target=try_it, daemon=True)
            goes.start()
            # Until all blocks are there, or one has waited for a while
            many, since = 0, time.time()
            while goes.is_alive() and time.time() < since + 0.7:
                if len(asked) > many:
                    many, since = len(asked), time.time()
                time.sleep(0.01)
            is_waiting = goes.is_alive()
        else:
            go()
        failed = next((now for now, what, _, _, _ in calls_in(log) if what in ("failed", "refused", "half", "stuck")), None)
        if failed is None:
            return "the fault came too late", True
        is_fine = kind in HARMLESS and len(chosen) == len(chain.blocks)
        if kind == STUCK:
            # What was told before the disk stopped to answer holds, and nobody can know yet that it never will.
            is_fine = True
            wrong += ["an answer on a disk that is only slow: %s" % str(it)[:150] for _, it in asked if "error" in it]
        elif not is_fine:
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
        end(client, signal.SIGTERM if kind == STUCK else dice.choice((signal.SIGKILL, signal.SIGTERM)), wrong)
        if kind == STUCK:
            goes.join()
        last = chosen[-1][1] if chosen else -1

        # The power goes before a new start.
        cut = folder + "/cut"
        gone, sure = cut_power(client, log, cut)
        came = came_to_log(log, [bytes.fromhex(chain.blocks[k][0][2:]) + (k + 1).to_bytes(8, "big") for _, k in chosen])
        least = max([k for (told, k), there in zip(chosen, came) if told < sure and there < sure], default=-1)
        # What waits for the log waits only until the next block, and at most the last one can never have come there.
        if any(there == float("inf") for there in came[: -2]):
            wrong.append("choices never came to the log: %s" % [k + 1 for (_, k), there in zip(chosen, came) if there == float("inf")])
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
        kind += (", and a block waited" if is_waiting else "") if kind == STUCK else ", and all blocks came through" if is_fine else ""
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

        jobs = ((one_case, program, chain, top, i, KINDS[i % len(KINDS)], dice.randrange(1, 10 if KINDS[i % len(KINDS)] == "the choice" else 40), random.Random(seed * 1000 + i)) for i in range(count))
        # 16 blocks may wait for the disk, so the turn has to come early for one to wait longer than that.
        more = ((one_case, program, chain, top, count + i, STUCK, dice.randrange(1, 25), random.Random(seed * 1000 + count + i)) for i in range(count // 7))
        said = with_full_pipe(program, top)
        finish("SIGTERM while nobody reads: " + ("WRONG: " + said if said else "right"), not said)
        torn.in_turns(itertools.chain(jobs, more), finish)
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
