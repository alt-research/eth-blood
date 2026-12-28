#!/usr/bin/env python3
"""Who waits for a slow disk: slow-disk.py PROGRAM [--delay MS] [--calls fsync,fdatasync] [--blocks 60] [--slots 0] [--most MS] [--slowest N]

One client builds blocks. Another one gets them, and each of the named calls in it is held back for so long, as a busy disk does. Prints
how long newPayload and forkchoiceUpdated took, how long others waited for answers meanwhile, and what the client asked of the disk. With
--most, it fails if anybody waited longer. --slots N lets each block write about N new slots. --slowest N says for the N slowest answers to
the consensus client which files were written and synced meanwhile, and how much of the time was neither.

It needs Linux and a C compiler: a small library is loaded before the C library and stands before its calls. strace can hold calls back too,
but it stopped the whole program now and then, for up to 230 ms, and so blamed the client for waits that it doesn't have."""
import argparse
import collections
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
import drive

# i = calldata[0]; loop: sstore(keccak(i), i); i += 1; until gas < 30000
RUN = bytes.fromhex("5f35" "5b" "80" "5f52" "80" "60205f20" "55" "600101" "617530" "5a" "11" "6002" "57" "00")
HELD = "fdatasync", "fsync", "pwrite"
# Each call sleeps first if its name is in the environment, and then writes down when it began, how long it took, and for which file.
LIBRARY = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
static double now(void) { struct timespec t; clock_gettime(CLOCK_REALTIME, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static void hold(const char *name) {
    const char *ms = getenv(name);
    if (!ms) return;
    struct timespec t = { atol(ms) / 1000, atol(ms) % 1000 * 1000000 };
    nanosleep(&t, 0);
}
static void note(const char *name, int fd, double begun) {
    static int log = -1;
    double end = now();
    char from[64], file[512], line[700];
    if (log < 0) log = open(getenv("SLOW_LOG"), O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
    snprintf(from, sizeof from, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(from, file, sizeof file - 1);
    file[n < 0 ? 0 : n] = 0;
    n = snprintf(line, sizeof line, "%.6f %.6f %s %s\n", begun, end - begun, name, file);
    if (write(log, line, n) < 0) abort();
}
#define NEXT(name) static __typeof__(name) *real; if (!real) real = (__typeof__(name) *)dlsym(RTLD_NEXT, #name); double begun = now(); hold("SLOW_" #name)
int fdatasync(int fd) { NEXT(fdatasync); int out = real(fd); note("fdatasync", fd, begun); return out; }
int fsync(int fd) { NEXT(fsync); int out = real(fd); note("fsync", fd, begun); return out; }
ssize_t pwrite(int fd, const void *b, size_t n, off_t at) { NEXT(pwrite); ssize_t out = real(fd, b, n, at); note("pwrite", fd, begun); return out; }
"""


def made(program, folder, count, slots):
    """So many blocks after the first one, as getPayload gives them"""
    c = drive.Client(program, folder)
    try:
        head, at = c.first()
        out, fee, sent = [], 0, 0
        if slots:
            start = b"\x61" + len(RUN).to_bytes(2, "big") + b"\x80\x60\x0a\x5f\x39\x5f\xf3"
            c.public("eth_sendRawTransaction", drive.transaction(0, b"", data=start + RUN, gas=300_000))
            contract = drive.keccak(drive.rlp([bytes.fromhex(drive.ME[2:]), 0]))[12:]
        for i in range(count):
            if slots and i > 0 and fee < 5 * 10**10:
                for _ in range(max(1, slots // 740)):
                    c.public("eth_sendRawTransaction", drive.transaction(1 + sent, contract, data=(sent << 40).to_bytes(32, "big"), gas=2**24))
                    sent += 1
            elif not slots:
                c.public("eth_sendRawTransaction", drive.transaction(i, value=5 + i))
            at += 12
            out.append(c.make(head, at))
            head, fee = out[-1]["executionPayload"]["blockHash"], int(out[-1]["executionPayload"]["baseFeePerGas"], 16)
        return out
    finally:
        c.kill()


class Asker(threading.Thread):
    """Asks the same all the time, and notes how long each answer took"""

    def __init__(self, port, *question):
        super().__init__()
        self.port, self.question, self.took, self.is_over = drive.Port(port), question, [], False

    def run(self):
        while not self.is_over:
            begun = time.time()
            self.port(*self.question)
            self.took.append(time.time() - begun)
            time.sleep(0.002)


def shown(times):
    times = sorted(1000 * t for t in times)
    return "half under %.1f ms, longest %.1f ms" % (times[len(times) // 2], times[-1])


def covered(spans, begun, end):
    """How much of a time is covered by spans that may lie over each other"""
    total, at = 0, begun
    for a, b in sorted(spans):
        a, b = max(a, at), min(b, end)
        if b > a:
            total, at = total + b - a, b
    return total


def show_slowest(spans, calls, many):
    steps = [(t[i + 1] - t[i], name, n, t[i], t[i + 1]) for n, t in enumerate(spans) for i, name in enumerate(("newPayload", "forkchoiceUpdated"))]
    for took, name, n, begun, end in sorted(steps, reverse=True)[:many]:
        inside = [c for c in calls if c[0] < end and c[0] + c[1] > begun]
        parts = collections.defaultdict(list)
        for at, long, call, file in inside:
            parts["%s of %s" % (call, file)].append((at, at + long))
        said = ["%s %.0f ms (%d)" % (what, 1000 * covered(those, begun, end), len(those)) for what, those in sorted(parts.items(), key=lambda x: -covered(x[1], begun, end))]
        rest = took - covered([(at, at + long) for at, long, _, _ in inside], begun, end)
        print("  %s of block %d: %.0f ms, of them %s, none of these %.0f ms" % (name, n + 1, 1000 * took, ", ".join(said[:6]) or "no call", 1000 * rest))


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("program")
    p.add_argument("--delay", type=int, default=0)
    p.add_argument("--calls", default="fsync,fdatasync", help="of " + ", ".join(HELD))
    p.add_argument("--blocks", type=int, default=60)
    p.add_argument("--slots", type=int, default=0)
    p.add_argument("--most", type=float)
    p.add_argument("--slowest", type=int, default=0)
    a = p.parse_args()
    if not set(a.calls.split(",")) <= set(HELD):
        p.error("--calls takes only " + ", ".join(HELD))
    program = os.path.abspath(a.program)
    with tempfile.TemporaryDirectory() as folder:
        os.mkdir(folder + "/builder")
        blocks = made(program, folder + "/builder", a.blocks, a.slots)
        log, slow = folder + "/calls.txt", folder + "/slow"
        with open(folder + "/slow.c", "w") as f:
            f.write(LIBRARY)
        subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-o", folder + "/slow.so", folder + "/slow.c", "-ldl"], check=True)
        held = ["SLOW_%s=%d" % (name, a.delay) for name in a.calls.split(",") if a.delay]
        with open(slow, "w") as f:
            f.write('#!/bin/sh\nexec env LD_PRELOAD=%s SLOW_LOG=%s %s %s "$@"\n' % (folder + "/slow.so", log, " ".join(held), program))
        os.chmod(slow, 0o755)
        os.mkdir(folder + "/node")
        c = drive.Client(slow, folder + "/node")
        try:
            askers = {
                "a balance": Asker(c.public.number, "eth_getBalance", drive.ME, "latest"),
                "the newest number": Asker(c.public.number, "eth_blockNumber"),
                "the first block": Asker(c.public.number, "eth_getBlockByNumber", "0x0", True),
            }
            for it in askers.values():
                it.start()
            time.sleep(0.3)
            given, chosen, spans = [], [], []
            for it in blocks:
                t = [time.time()]
                said = c.engine("engine_newPayloadV4", it["executionPayload"], it["hashes"], it["root"], it["executionRequests"])
                assert said["status"] == "VALID", said
                t.append(time.time())
                c.choose(it["executionPayload"]["blockHash"])
                t.append(time.time())
                given.append(t[1] - t[0]), chosen.append(t[2] - t[1]), spans.append(t)
                time.sleep(0.05)
            for it in askers.values():
                it.is_over = True
            for it in askers.values():
                it.join()
        finally:
            c.kill()
        print("%s held back by %d ms, %d blocks" % (a.calls, a.delay, len(blocks)) if a.delay else "a disk as it is, %d blocks" % len(blocks))
        times = {"newPayload": given, "forkchoiceUpdated": chosen} | {name: it.took for name, it in askers.items()}
        for name, took in times.items():
            print("  %-18s %s" % (name, shown(took)))
        calls, all_calls = collections.defaultdict(list), []
        for line in open(log):
            begun, took, call, file = line.rstrip("\n").split(" ", 3)
            begun = float(begun)
            all_calls.append((begun, float(took), call, re.sub(r"[0-9a-f]+(?=\.)", "N", os.path.relpath(file, folder + "/node/data"))))
            if begun < spans[0][0]:
                continue
            step = next(("newPayload" if begun < t[1] else "forkchoiceUpdated" for t in spans if t[0] <= begun <= t[2]), "between")
            calls[step, call, re.sub(r"[0-9a-f]+(?=\.)", "N", os.path.relpath(file, folder + "/node/data"))].append(float(took))
        for (step, call, file), took in sorted(calls.items()):
            print("  %-18s %4d %s %s, %s" % (step, len(took), call, file, shown(took)))
        show_slowest(spans, all_calls, a.slowest)
        longest = 1000 * max(max(t) for t in times.values())
        if a.most is not None and longest > a.most:
            sys.exit("somebody waited %.0f ms, more than %.0f" % (longest, a.most))


if __name__ == "__main__":
    main()
