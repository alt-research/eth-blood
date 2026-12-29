#!/usr/bin/env python3
"""How long does ethblood take to start on a large state, and for the first blocks, if the system has nothing of the state in memory?

    tools/cold-start.py FOLDER TURNS ETHBLOOD [ETHBLOOD...]

FOLDER is a client's data folder that no client has open, for example one of `bigstate make`. It isn't changed: each start gets a copy, in which
the tables are links. The programs take turns, each once with the files out of the system's memory and once with them in it. The tool says
how long it took from the start of the program until it answers, how much the disk had to give, and how much memory the client has then.

BLOCKS names a file of `bigstate blocks` for this state. Then the client also gets the first COUNT blocks of Amsterdam (10 if nothing is said),
and the tool says how long each took. With the files in memory they are the same blocks, on a new copy, so these times show what the disk
costs. A program that needs another folder, since it has another format, is given as ETHBLOOD@FOLDER.

It needs Linux, and a file system that allows links. GENESIS can name another genesis file, BELOW the folder for the copies, and MORE has
more settings for the client.
"""
import importlib.util
import os
import shutil
import statistics
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
GENESIS = os.environ.get("GENESIS", here + "/../apps/ethblood/amsterdam-genesis.json")


def tool(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(here, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def files_in(folder):
    return [os.path.join(top, name) for top, _, names in os.walk(folder) for name in names]


def copy(first, to):
    for path in files_in(first):
        out = os.path.join(to, os.path.relpath(path, first))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        (os.link if path.endswith(".sst") else shutil.copy2)(path, out)


def forget(folder):
    """Makes the system drop what it has of these files."""
    os.sync()
    for path in files_in(folder):
        fd = os.open(path, os.O_RDONLY)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        os.close(fd)


def field(path, name):
    for line in open(path):
        if line.startswith(name):
            return int(line.split()[1])
    return 0


def run(big, program, folder, blocks):
    """The seconds of the start, what the client took from the disk and has in memory then, the seconds of each block, and the same for them"""
    client = big.Client(program, folder, os.environ.get("MORE", "").split(), GENESIS)
    try:
        proc = "/proc/%d/" % client.process.pid
        used = lambda: (field(proc + "io", "read_bytes") / 1e6, field(proc + "status", "RssAnon") / 1e3)
        first, times = used(), []
        for block, accesses in blocks:
            payload, beacon = big.payload(block, accesses)
            begin = time.monotonic()
            said = client.engine("engine_newPayloadV%d" % (5 if accesses else 4), payload, [], beacon, [])
            if accesses:  # The others are from before the fork.
                times.append(time.monotonic() - begin)
            if said["status"] != "VALID":
                sys.exit("WRONG: block %s is %s" % (payload["blockNumber"], said))
        return client.started, first, times, used()
    finally:
        client.kill()


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__.strip())
    big = tool("big-chain")
    first, turns, programs = sys.argv[1], int(sys.argv[2]), [it.partition("@") for it in sys.argv[3:]]
    blocks = []
    if "BLOCKS" in os.environ:
        blocks = big.read_blocks(os.environ["BLOCKS"])
        old = sum(not accesses for _, accesses in blocks)
        blocks = blocks[: old + int(os.environ.get("COUNT", 10))]
    for folder in dict.fromkeys(own or first for _, _, own in programs):
        tables = [it for it in files_in(folder) if it.endswith(".sst")]
        print("%s: %d tables with %d MB, load %.1f" % (folder, len(tables), sum(map(os.path.getsize, tables)) / 1e6, os.getloadavg()[0]), flush=True)
    found = {}
    for turn in range(turns):
        for program, _, own in programs if turn % 2 == 0 else programs[::-1]:
            for how in ("cold", "warm"):
                with tempfile.TemporaryDirectory(dir=os.environ.get("BELOW", os.path.dirname(os.path.abspath(first)))) as folder:
                    copy(own or first, folder)
                    if how == "cold":
                        forget(folder)
                    found.setdefault((program, how), []).append(run(big, program, folder, blocks))
    for (program, how), all_of in found.items():
        name = "%-20s %s" % (os.path.basename(program), how)
        took, read, times, after = zip(*all_of)
        half = lambda values: statistics.median(values)
        print("%s start: %s s, half under %.2f. From the disk %.0f MB, memory of its own %.0f MB" % (
            name, ", ".join("%.2f" % it for it in took), half(took), half([r for r, _ in read]), half([m for _, m in read])))
        if blocks:
            each = [half(it) * 1000 for it in zip(*times)]
            print("%s blocks: %s ms, half under %.0f, longest %.0f. From the disk %.0f MB, memory of its own %.0f MB" % (
                name, " ".join("%.0f" % it for it in each), half([t * 1000 for run_of in times for t in run_of]),
                max(t * 1000 for run_of in times for t in run_of), half([r for r, _ in after]), half([m for _, m in after])))
    print("load %.1f" % os.getloadavg()[0])


if __name__ == "__main__":
    main()
