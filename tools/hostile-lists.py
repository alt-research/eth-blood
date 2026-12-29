#!/usr/bin/env python3
"""How long does ethblood take for a block of Amsterdam whose list of accesses is made to cost it time?

    tools/hostile-lists.py FOLDER BLOCKS ACCOUNTS TURNS ETHBLOOD [ETHBLOOD...]

FOLDER and BLOCKS come from `bigstate make` and `bigstate blocks`, with ACCOUNTS accounts. The client reads ahead by the list that comes with a
block. Such a list may name up to one account or slot for each 2,000 gas, whether the block looks at them or not. A block with a wrong list
is invalid, but that shows only at its end. So for each kind of list the programs take turns on a linked copy of FOLDER that the system has
nothing of in memory. The client gets blocks one after the other, each first with the list of that kind, which it has to refuse, and then as it is.
The times are those of half of all blocks, of the slowest block in half of the turns, and the longest of all. With more than one program, a
line says how much longer each takes than the first one: the same block in the same turn, for half of them, and how many of them were slower.
A program that needs another folder, since it has another format, is given as ETHBLOOD@FOLDER. The kinds are

    right       the block as it is
    useless     only accounts that the block doesn't look at
    more        the right list, and as many other accounts as it may have
    before      the same, but the others have lower addresses than most of the right ones, so whoever goes by the order reads them first
    slots       the right list, and as many slots of the largest account

It needs Linux, and a file system that allows links. BELOW is the folder for the copies, and MORE has more settings for the client.
"""
import importlib.util
import os
import random
import shutil
import statistics
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import drive


def tool(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(here, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


big, cold = tool("big-chain"), tool("cold-start")
KINDS = ["right", "useless", "more", "before", "slots"]
BLOCKS = 6
# What a client has to say in the end. If it said that the list has a fault in its form, it would never have read ahead by it.
WHY = "BadBlock.AccessList"


def address(i):
    return (big.BASE + i).to_bytes(20, "big")


def with_list(block, accesses, kind, accounts, dice):
    """The block with another list, and that list"""
    entries = {big.parts(e)[0]: big.parts(e) for e in big.parts(accesses)}
    header, *rest = big.parts(block)
    fields = big.parts(header)
    room = int.from_bytes(fields[9], "big") // 2000 - sum(1 + len(big.parts(e[1])) + len(big.parts(e[2])) for e in entries.values())
    if kind == "slots":
        largest = entries.setdefault(address(0), [address(0), b"\xc0", b"\xc0", b"\xc0", b"\xc0", b"\xc0"])
        known = {big.parts(s)[0] for s in big.parts(largest[1])} | set(big.parts(largest[2]))
        keys = set(big.parts(largest[2]))
        while len(keys) < room - 1:
            key = dice.randrange(1, 100_000)
            key = key.to_bytes((key.bit_length() + 7) // 8, "big")
            if key not in known:
                keys.add(key)
        largest[2] = drive.rlp(sorted(keys, key=lambda k: int.from_bytes(k, "big")))
    else:
        others = range(accounts) if kind != "before" else range(room * 2)
        added = [address(i) for i in dice.sample(others, room + len(entries)) if address(i) not in entries][:room]
        if kind == "useless":
            entries = {}
        for it in added:
            entries[it] = [it, b"\xc0", b"\xc0", b"\xc0", b"\xc0", b"\xc0"]

    # `drive.rlp` takes bytes for strings, so what is encoded already is put together here.
    def as_list(items):
        body = b"".join(items)
        if len(body) < 56:
            return bytes([0xC0 + len(body)]) + body
        size = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
        return bytes([0xF7 + len(size)]) + size + body

    accesses = as_list([as_list([drive.rlp(e[0]), *e[1:]]) for _, e in sorted(entries.items())])
    fields[21] = drive.keccak(accesses)
    header = as_list([drive.rlp(f) for f in fields])
    return as_list([header, *rest]), accesses


def run(program, first, blocks, kind, lists):
    """The seconds for each block with this list, and then for the same blocks as they are"""
    folder = tempfile.mkdtemp(prefix="lists-", dir=os.environ.get("BELOW"))
    times = [], []
    try:
        cold.copy(first, folder)
        cold.forget(folder)
        client = big.Client(program, folder, os.environ.get("MORE", "").split(), cold.GENESIS)
        for number, (block, accesses) in enumerate(blocks):
            if not accesses:  # From before the fork
                payload, beacon = big.payload(block, accesses)
                assert client.engine("engine_newPayloadV4", payload, [], beacon, [])["status"] == "VALID"
                continue
            tries = [(block, accesses, "VALID")]
            if kind != "right":
                tries.insert(0, (*lists[number], "INVALID"))
            for i, (raw, own, want) in enumerate(tries):
                payload, beacon = big.payload(raw, own)
                begin = time.monotonic()
                said = client.engine("engine_newPayloadV5", payload, [], beacon, [])
                times[want == "VALID"].append(time.monotonic() - begin)
                if said["status"] != want or want == "INVALID" and said["validationError"] != WHY:
                    raise SystemExit("WRONG: %s with the list %s is %s" % (payload["blockNumber"], kind, said))
        client.kill()
    finally:
        shutil.rmtree(folder)
    return times


def main():
    if len(sys.argv) < 6:
        sys.exit(__doc__)
    first, blocks, accounts, turns, programs = sys.argv[1], big.read_blocks(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5:]
    old = sum(not accesses for _, accesses in blocks)
    blocks = blocks[: old + BLOCKS]
    for kind in os.environ.get("KINDS", " ".join(KINDS)).split():
        # Making them takes longer than a turn, so all turns have the same ones.
        dice = random.Random(kind)
        lists = [with_list(*it, kind, accounts, dice) if it[1] and kind != "right" else None for it in blocks]
        # For each program all blocks with this list, and all as they are, each in all turns
        seen = {p: ([[] for _ in range(BLOCKS)], [[] for _ in range(BLOCKS)]) for p in programs}
        for turn in range(turns):
            # Each one is the first as often as the others.
            for p in programs[turn % len(programs) :] + programs[: turn % len(programs)]:
                program, _, folder = p.partition("@")
                for all, new in zip(seen[p], run(program, folder or first, blocks, kind, lists)):
                    for one, time_of in zip(all, new):
                        one.append(time_of)
        for p in programs:
            half = lambda times: statistics.median(times) * 1000
            ms = lambda all: "%5.0f ms, slowest block %5.0f, longest %5.0f" % (half(sum(all, [])), max(map(half, all)), max(sum(all, [])) * 1000) if all[0] else "-"
            print("%-8s %-20s this list: %-50s the same blocks after that: %s, load %.1f" % (kind, os.path.basename(p.partition("@")[0]), ms(seen[p][0]), ms(seen[p][1]), os.getloadavg()[0]), flush=True)
        for p in programs[1:]:
            pairs = [[b / a for one, two in zip(seen[programs[0]][i], seen[p][i]) for a, b in zip(one, two)] for i in range(2)]
            say = lambda them: "%+.1f %%, %d of %d slower" % ((statistics.median(them) - 1) * 100, sum(it > 1 for it in them), len(them)) if them else "-"
            print("%-8s %-20s against the first: this list %s; the blocks after that %s" % (kind, os.path.basename(p.partition("@")[0]), say(pairs[0]), say(pairs[1])), flush=True)


if __name__ == "__main__":
    main()
