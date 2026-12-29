#!/usr/bin/env python3
"""Lets ethblood fetch the blocks from before its first state, while new ones come, and compares all of them with Geth's.

    tools/old_blocks.py FOLDER ETHBLOOD FROM KILLS PACE [CLIENT] [LIAR]     FROM is geth, other, both or liars, and CLIENT is eth-rattle's
    tools/old_blocks.py FOLDER long COUNT [EMPTY]                           puts blocks as long as those of the main network onto the chain,
                                                                            and then EMPTY ones with nothing in them

`tools/snap_sync.sh FOLDER old ..` starts Geth and this in containers without a network, with the chain of `tools/snap_sync.py`. Once the
state is here, the client is killed or stopped KILLS times at random moments. From then on there is a new block each PACE seconds, and how long the client
takes for each is measured, both while old blocks come and afterwards.

In the end each block from the first one on has to be the same as Geth's: its payload body by number and by hash, with the list of accesses
if it is of Amsterdam, and for some also the receipts and the whole block. `earliest` may never name a block that isn't here. Then a second client fetches everything from the first.

FROM can end with a plus and a number, like geth+2500: then only so many blocks have to be here, and the files have 64 blocks each. So there
are many more of them, and the oldest ones go again while new blocks come.

SCALE and LINE in the environment mean what they do for `tools/snap_sync.py`.

LIAR is an ethblood that changes a byte in each second answer with bodies, receipts or lists (`tools/liar.patch`). With `liars` it has the blocks
from an earlier run (in FOLDER/liar), and Geth is there too.
"""
import json
import multiprocessing
import os
import random
import shutil
import statistics
import sys
import time

import drive
import net_sync
import snap_sync
from drive import check
from net_sync import Node, Other, tail, wait


# How many blocks a file has in a run with a window. Without one it is what the client takes.
IN_FILE = 64


# Puts all that it's called with into a log.
LOGGER = bytes.fromhex("365f5f37365fa000")


def long_one(job):
    """A transaction with 60 KB, half of them zeros"""
    nonce, to = job
    data = b"".join(random.Random(nonce * 1000 + i).randbytes(32) + bytes(32) for i in range(60 * 16))
    return snap_sync.transaction(nonce, to, data, 16_000_000)


def make_long(folder, count, empty):
    """Each block has two of them, so its body and its receipts have 120 KB each."""
    chain = snap_sync.Chain(snap_sync.Geth(folder), folder)
    place = snap_sync.contract(chain.nonce)
    chain.send(b"", snap_sync.deploy(LOGGER), 1_000_000)
    chain.block(seconds=0.2)
    begun, first = time.time(), chain.nonce
    with multiprocessing.Pool(6) as pool:
        for i, one in enumerate(pool.imap(long_one, [(first + i, place) for i in range(2 * count)], 8)):
            chain.geth.public("eth_sendRawTransaction", one)
            if i % 2:
                _, used = chain.block(seconds=0.05)
                assert used > 2 * 60_000 * 8, "the logs aren't there: %d" % used
    for _ in range(empty):
        chain.block()
    print("%d blocks more, up to %d, in %d s" % (count + empty, chain.number, time.time() - begun))


def hashes(geth, numbers):
    return [geth.public("eth_getBlockByNumber", hex(n), False)["hash"] for n in numbers]


class Digger:
    """A client that begins with a state from others, and then fetches what was before"""

    def __init__(self, program, folder, kills, names, window):
        os.mkdir(folder)
        options = ["--test-history", "%d,16,%d" % (window, IN_FILE)] if window else []
        self.window = window
        self.node = Node(program, folder, "--peers", ",".join(names), "--sync", "snap", *options)
        self.kills, self.killed, self.dice = kills, 0, random.Random(folder)
        self.seen, self.statuses, self.waits, self.next_kill, self.whole, self.done_after, self.dug = [], [], {True: [], False: []}, None, None, 0, 0.0

    def earliest(self):
        """The oldest block that the client says it has. That has to be true right then."""
        block = self.node.public("eth_getBlockByNumber", "earliest", True)
        number = int(block["number"], 16)
        if number > 0 and (not self.seen or self.seen[-1] != number):
            body = self.node.engine("engine_getPayloadBodiesByRangeV1", hex(number), "0x1")
            receipts = self.node.public("eth_getBlockReceipts", hex(number))
            check("block %d is the oldest one, and all of it is here" % number, body[0] is not None and receipts is not None, (body, receipts))
        if not self.seen or self.seen[-1] != number:
            self.seen.append(number)
        return number

    def hear(self, built, finalized):
        begun = time.time()
        payload = self.node.give(built)
        took = time.time() - begun
        self.statuses.append((payload, self.node.point(built["executionPayload"]["blockHash"], finalized, finalized)))
        if self.statuses[-1] != ("VALID", "VALID"):
            return
        self.whole = self.whole or time.time()
        self.earliest()
        # The end can also come to it, since fewer old blocks are wanted with each new one.
        if not self.done_after and self.is_done():
            self.done_after, self.dug = len(self.seen), time.time()
        is_done = self.is_done()
        self.waits[is_done].append(took)
        if self.next_kill is None:
            self.next_kill = self.later()
        if not is_done and self.killed < self.kills and time.time() > self.next_kill:
            # Every second time it's asked to stop, and has to do that within 20 seconds.
            if self.killed % 2:
                self.node.process.terminate()
                self.node.process.wait(20)
            else:
                self.node.kill()
            self.killed += 1
            self.node.start()
            self.next_kill = self.later()

    def pace(self, wanted):
        """How long to wait for the next block. While the state comes, that is at least half a second. Geth sometimes leaves slots out when a
        block comes while it reads, and with many blocks a second that happens so often that it looks like a liar."""
        return wanted if self.whole else max(wanted, 0.5)

    def later(self):
        return time.time() + self.dice.choice([0.1, 1, 2]) * self.dice.uniform(0.3, 1.5)

    def wanted(self):
        """The oldest block that has to be here"""
        return max(0, self.node.number() + 1 - self.window) // IN_FILE * IN_FILE if self.window else 0

    def is_done(self):
        return bool(self.seen) and self.seen[-1] <= self.wanted()

    def is_steady(self):
        """`earliest` only goes down until all is here, and from then on only up, as far as blocks may go."""
        down, up = self.seen[: self.done_after], self.seen[self.done_after - 1 :]
        return down == sorted(down, reverse=True) and up == sorted(up) and (self.window or len(up) == 1) and len(down) > 1


def show(times):
    if not times:
        return "none"
    times = sorted(it * 1000 for it in times)
    return "%d payloads, median %.1f ms, 95%% %.1f ms, longest %.1f ms" % (len(times), statistics.median(times), times[len(times) * 95 // 100], times[-1])


def compare(digger, geth, what):
    node = digger.node
    head, same, dice = node.number(), 0, random.Random(5)
    # The client looks a few times a second whether blocks have become too old. Until then there may be more than have to be here.
    steady = wait(lambda: digger.earliest() == digger.wanted(), 20)
    check("%s: the oldest block is where the window begins, %d" % (what, digger.wanted()), steady is not None, digger.earliest())
    begin, lists = max(digger.earliest(), 1), 0
    for first in range(begin, head + 1, 256):
        count = min(256, head + 1 - first)
        ours = node.engine("engine_getPayloadBodiesByRangeV2", hex(first), hex(count))
        same += sum(a == b and a is not None for a, b in zip(ours, geth.engine("engine_getPayloadBodiesByRangeV2", hex(first), hex(count))))
        lists += sum(a is not None and a["blockAccessList"] is not None for a in ours)
    check("%s: the bodies of blocks %d to %d are Geth's" % (what, begin, head), same == head + 1 - begin, (same, head))
    config = json.load(open(net_sync.GENESIS))["config"]
    first = (config["amsterdamTime"] - snap_sync.START) // 12 if "amsterdamTime" in config else head + 1
    check("%s: %d of them have a list of accesses" % (what, lists), lists == head + 1 - max(first, begin), (first, lists))
    if begin > 1:
        older = node.engine("engine_getPayloadBodiesByRangeV1", hex(begin - 1), "0x1") + node.engine("engine_getPayloadBodiesByRangeV1", "0x1", "0x1")
        check("%s: none from before them" % what, older == [None, None], older)
    some = sorted(dice.sample(range(begin, head + 1), 400))
    names = hashes(geth, some)
    ours = [it for i in range(0, 400, 100) for it in node.engine("engine_getPayloadBodiesByHashV1", names[i : i + 100])]
    theirs = [it for i in range(0, 400, 100) for it in geth.engine("engine_getPayloadBodiesByHashV1", names[i : i + 100])]
    wrong = [(n, a is None) for n, a, b in zip(some, ours, theirs) if a is None or a != b]
    check("%s: 400 of them by their hashes, too" % what, len(ours) == 400 and not wrong, (begin, head, digger.earliest(), wrong))
    same = sum(node.public("eth_getBlockReceipts", hex(n)) == geth.public("eth_getBlockReceipts", hex(n)) for n in some)
    check("%s: the receipts of 400 blocks are Geth's" % what, same == 400, same)
    same = 0
    for n in some:
        a, b = node.public("eth_getBlockByNumber", hex(n), True), geth.public("eth_getBlockByNumber", hex(n), True)
        same += all(b[k] == v for k, v in a.items() if k in b)
    check("%s: 400 whole blocks are Geth's" % what, same == 400, same)


def run(folder, program, source, kills, pace, client=None, liar=None):
    source, _, window = source.partition("+")
    window = int(window or 0)
    geth = snap_sync.Geth(folder)
    chain = snap_sync.Chain(geth, folder)
    net_sync.GENESIS = drive.GENESIS = folder + "/genesis.json"
    names, others, is_over = [], [], False
    if source in ("geth", "both", "liars"):
        names.append(geth.name())
    if source in ("other", "both"):
        os.makedirs(folder + "/other", exist_ok=True)
        others.append(Other(client, folder + "/other", "--peers", geth.name()))
        snap_sync.bring_up(others[0], folder)
        others[0].point(chain.parent)
        assert wait(lambda: others[0].number() == chain.number, 300) is not None, ("eth-rattle doesn't follow", tail(others[0]))
        names.append(others[0].name())
    if source == "liars":
        shutil.rmtree(folder + "/liar-now", ignore_errors=True)
        shutil.copytree(folder + "/liar", folder + "/liar-now")
        others.append(Node(liar, folder + "/liar-now", "--peers", geth.name(), "--sync", "snap"))
        names.append(others[0].name())
    new = "%s/old-%s-%d" % (folder, source, time.time())
    if os.environ.get("LINE"):
        names = snap_sync.slow_line(names, 1000 * int(os.environ["LINE"]))
    one, second = Digger(program, new, kills, names, window), None
    begun = time.time()
    try:
        extra = 0
        while time.time() - begun < 1500 and extra < 60:
            loop = time.time()
            built, _ = chain.traffic()
            for it in others:
                it.give(built)
                it.point(built["executionPayload"]["blockHash"])
            finalized = geth.public("eth_getBlockByNumber", hex(chain.number - 70), False)["hash"]
            one.hear(built, finalized)
            # Some more blocks afterwards, to compare the waits
            extra += one.is_done()
            time.sleep(max(0.0, one.pace(pace) - (time.time() - loop)))
        what = "%s, %d kills" % (source, one.killed)
        if one.node.cuts:
            check("%s: %s" % (what, one.node.cuts), one.node.cuts.count > 0 and max(one.node.cuts.back, default=99) < 20, tail(one.node))
            one.node.cuts.is_over = True
        took = "state after %.1f s, old blocks %.1f s later" % ((one.whole or 0) - begun, one.dug - (one.whole or 0))
        check("%s: all old blocks are here (%s)" % (what, took), one.is_done(), (one.seen, tail(one.node)))
        shown = one.seen if len(one.seen) < 12 else "%s, ... %s" % (one.seen[:6], one.seen[-5:])
        check("%s: earliest went down until all was here, %s" % (what, shown), one.is_steady(), (one.done_after, one.seen))
        check("%s: never said that a block is invalid" % what, snap_sync.all_are(one.statuses, ("SYNCING", "ACCEPTED", "VALID")), one.statuses)
        print("        newPayload while old blocks came: %s" % show(one.waits[False]))
        print("        newPayload afterwards:            %s" % show(one.waits[True]))
        compare(one, geth, what)
        if source == "liars":
            log = open(new + "/log.txt").read()
            check("the liar had to go", "a node had to go" in log, log[-2000:])
        else:
            os.makedirs(new + "/second")
            second = Digger(program, new + "/second/one", 0, [one.node.name()], window)
            for _ in range(600):
                built, _ = chain.traffic()
                for it in (one.node,):
                    it.give(built)
                    it.point(built["executionPayload"]["blockHash"])
                finalized = geth.public("eth_getBlockByNumber", hex(chain.number - 70), False)["hash"]
                second.hear(built, finalized)
                if second.is_done():
                    break
                time.sleep(second.pace(pace))
            check("a second client has all of it from the first", second.is_done(), (second.seen, tail(second.node)))
            compare(second, geth, "the second client")
        is_over = not drive.failed
    finally:
        for it in others + [one.node] + ([second.node] if second else []):
            if it.process.poll() is None:
                it.process.terminate()
                it.process.wait()
        for it in [one] + ([second] if second else []):
            text = open(it.node.folder + "/log.txt").read().split("\n")
            print("---\n" + "\n".join(line for line in text if "enode" not in line and "engine on" not in line)[-5000:])
        if is_over:
            if not os.path.exists(folder + "/liar"):
                shutil.copytree(new, folder + "/liar", ignore=lambda *_: ["second"])
            shutil.rmtree(new)


if __name__ == "__main__":
    folder = os.path.abspath(sys.argv[1])
    if sys.argv[2] == "long":
        make_long(folder, int(sys.argv[3]), int((sys.argv + ["0"])[4]))
        sys.exit()
    run(folder, sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5]), *sys.argv[6:8])
    print(json.dumps({"failed": drive.failed}))
    sys.exit(1 if drive.failed else 0)
