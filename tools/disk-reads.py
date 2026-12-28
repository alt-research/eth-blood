#!/usr/bin/env python3
"""How much the client reads from the disk for a value that isn't in memory. Fails if that is more than a lookup needs.

    tools/disk-reads.py BIGSTATE [--accounts 200000] [--slots 1000000] [--reads 8000] [--most 16] [--folder FOLDER]

It makes a state with `bigstate`, makes the system forget the files, and reads at random places: a quarter each of accounts and slots
that are there and that aren't. Only the first half has to come from the disk. MOST is the limit for each of those, in kB. A time
doesn't show such a fault on a machine with much memory: when all files were mapped and read as memory, each value cost about 65 kB,
since the system reads what is around a missing page too.

Linux only, and on a real disk, not in a folder that is in memory.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile


def forget(folder):
    os.sync()
    for top, _, names in os.walk(folder):
        for name in names:
            fd = os.open(os.path.join(top, name), os.O_RDONLY)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            os.close(fd)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("bigstate")
    p.add_argument("--accounts", type=int, default=200_000)
    p.add_argument("--slots", type=int, default=1_000_000)
    p.add_argument("--reads", type=int, default=8000)
    p.add_argument("--most", type=float, default=16)
    p.add_argument("--folder")
    o = p.parse_args()
    genesis = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../apps/ethblood/dev-genesis.json")
    folder = tempfile.mkdtemp(prefix="disk-reads-", dir=o.folder)
    try:
        def run(what, *more):
            command = [o.bigstate, what, folder + "/data", genesis, str(o.accounts), str(o.slots), "1", *more]
            r = subprocess.run(command, capture_output=True, text=True)
            if r.returncode:
                sys.exit("%s: %s" % (" ".join(command), r.stdout + r.stderr))
            return r.stdout

        run("make")
        forget(folder)
        said = run("read", str(o.reads))
        found = re.search(r"(\d+) kB read from the disk", said)
        if not found:
            sys.exit("no size in this:\n" + said)
        read, there = int(found[1]), o.reads // 2
        if read < there:
            sys.exit("only %d kB for %d values: these files weren't out of memory, so this shows nothing" % (read, there))
        each = read / there
        print("%d kB from the disk for %d values that are there, %.1f kB each, and as many that aren't" % (read, there, each))
        if each > o.most:
            print("WRONG: more than %g kB each" % o.most)
            return 1
        return 0
    finally:
        shutil.rmtree(folder)


if __name__ == "__main__":
    sys.exit(main())
