#!/usr/bin/env python3
"""Is a store that is being filled with whole files still sound after a power cut?

    tools/torn-fill.py CRASH COUNT [SEED]       CRASH is apps/crash, built

`crash fill` writes files with rows in order, puts them into the store, takes out ranges and writes batches, all while the housekeeping
goes on. It gets killed three times on the way. strace writes down each call that changes a file, and from that `torn-store.py` makes the
folder as a disk could have it if the power went away at some moment. Then `crash filled` has to find every step that was done by
then, and of the one under way all or nothing.

This needs Linux and strace. THREADS says how many checks run at once (8), and KEEP=1 keeps the folders of wrong cases. The end is 1 if
anything was wrong.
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


def filled(program, folder, seed, top, dice):
    """Fills a store three times for a moment. Gives the lists of calls, and when each step was said to be done."""
    os.makedirs(folder)
    logs, done = [], []
    for i in range(3):
        log = "%s/calls%d" % (top, i)
        args = ["strace", "-f", "-qq", "-ttt", "-xx", "-s", "1000000000", "-e", "trace=" + torn.CALLS, "-o", log]
        with open(folder + "/said.txt", "ab") as said:
            process = subprocess.Popen(args + [program, "fill", folder + "/data", str(seed)], stdout=said, stderr=said)
            time.sleep(dice.uniform(2, 4))
            pid = int(open("/proc/%d/task/%d/children" % (process.pid, process.pid)).read().split()[0])
            # It stops first, so that no call is halfway at the end: strace couldn't say whether that one did anything.
            os.kill(pid, signal.SIGSTOP)
            time.sleep(0.5)
            os.kill(pid, signal.SIGKILL)
            process.wait()
        logs.append(log)
        for now, name, _, call in torn.calls_in(log):
            if name == "write" and call[0].startswith("1, "):
                text = bytes.fromhex(re.search(r'"((?:\\x[0-9a-f]{2})*)"', call[0])[1].replace("\\x", ""))
                number = re.fullmatch(rb"(\d+)\n", text)
                assert number, call
                done.append((now, int(number[1])))
    return logs, done


def cuts(program, count, seed, dice, top):
    first = top + "/first"
    logs, done = filled(program, first, seed, top, dice)
    calls = [names for _, _, _, names in torn.replay(logs, first)]
    # Every third cut is right before or after a call that changes a name.
    changes, moments = [i for i, names in enumerate(calls) if names], collections.Counter()
    for i in range(count):
        near = min(max(dice.choice(changes) + dice.randrange(-2, 3), 0), len(calls) - 1)
        moments[near if i % 3 == 0 else dice.randrange(len(calls))] += 1
    counts, wrong, number = collections.Counter(), 0, 0

    def one(number, how, least):
        args = [program, "filled", top + "/cut%d/data" % number, str(seed), str(least)]
        out = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        said = out.stdout.strip().split("\n")[-1]
        is_wrong = out.returncode != 0
        kind = re.sub(r"\d+", "#", said)[:110] or ("nothing yet" if not is_wrong else "it stops without a word")
        return number, how, kind, is_wrong, said

    def jobs():
        nonlocal number
        for disk, seen, now, _ in torn.replay(logs, first):
            for _ in range(moments[seen]):
                how = dice.choice(("none", "all", "some", "pages", "sectors", "names", "any", "any", "any"))
                disk.write(top + "/cut%d" % number, dice, how)
                yield one, number, how, max([step for when, step in done if when < now], default=0)
                number += 1

    def finish(number, how, kind, is_wrong, said):
        nonlocal wrong
        counts[how, ("WRONG: " if is_wrong else "") + kind] += 1
        wrong += is_wrong
        if is_wrong and wrong <= 10:
            print("cut %d, %s: %s" % (number, how, said[:400]), flush=True)
        if not (is_wrong and os.environ.get("KEEP")):
            shutil.rmtree(top + "/cut%d" % number)

    torn.in_turns(jobs(), finish)
    print("%d calls, %d steps, %d cuts" % (len(calls), done[-1][1] if done else 0, number))
    return torn.tell(counts, wrong)


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__.strip())
    program, count = os.path.abspath(sys.argv[1]), int(sys.argv[2])
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else random.randrange(10**6)
    top, code = tempfile.mkdtemp(prefix="torn-fill."), 1
    print("seed %d" % seed, flush=True)
    try:
        code = cuts(program, count, seed, random.Random(seed), top)
    finally:
        if code and os.environ.get("KEEP"):
            print("kept in " + top)
        else:
            shutil.rmtree(top, ignore_errors=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
