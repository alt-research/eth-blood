#!/usr/bin/env python3
"""Syncs ethblood by snapshots from Geth and eth-rattle, on a private chain with a large state whose head moves on all the time.

    tools/snap_sync.py make FOLDER                                      builds the chain on a Geth that has just begun
    tools/snap_sync.py more FOLDER COUNT                                puts so many blocks onto the chain
    tools/snap_sync.py run FOLDER ETHBLOOD FROM KILLS PACE [CLIENT]     FROM is geth, other or both, and CLIENT is eth-rattle's

`tools/snap_sync.sh` starts Geth and this in containers without a network. FOLDER has `genesis.json`, `jwt.hex` and, after `make`,
`blocks.jsonl`, all payloads in a row.

The chain begins with Prague, which ethblood doesn't know, and comes to Osaka after some blocks. So nobody can follow it from its first
block without a sync. Its state has a million accounts, three contracts with 150,000 slots each, and 20,000 small contracts, each with a
code of its own. With `amsterdam` as one more word for `genesis`, it comes to that fork 40 blocks after Osaka. With `osaka` it begins with that
fork and without the large and small contracts, so that SYNC=blocks can fetch and run all blocks from the first one on. While ethblood syncs, there is a new block each PACE seconds, which changes, adds and removes accounts and slots. KILLS
is how often the program is killed on its way, and with commas between several numbers so many programs sync at the same time.

With SCALE=N in the environment, the state is N times smaller, for `make` and all that comes after it. With LINE=N the clients reach the
others over one line that brings only N KB in a second, all together. SYNC=snap/1 or SYNC=snap/2 chooses how ethblood puts the state right:
node by node, or with the lists of accesses of the blocks. Without it, it does the second on a chain with Amsterdam.

After the sync the client has to say VALID to the newest blocks, which it can only if it runs them on the right state. Then it is stopped,
and `ethblood --examine on` reads all of the state again and makes the tries anew.
"""
import asyncio
import concurrent.futures
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time

import drive
import net_sync
from drive import ZERO, check, keccak, rlp
from net_sync import Line, Node, Other, tail, wait

SCALE = int(os.environ.get("SCALE") or 1)
ACCOUNTS, WITHDRAWN = 1_000_000 // SCALE, 10_000
LARGE, SLOTS, SMALL = 3, 150_000 // SCALE, 20_000 // SCALE
GAS = 1_000_000_000
SYNC = os.environ.get("SYNC") or "snap"
# Prague's blocks: for the accounts, for the contracts with many slots, for the small ones, and a few more
EARLY = ACCOUNTS // WITHDRAWN + LARGE * 4 + 6 + 10
LATE = 120
# Blocks of Osaka, if the chain goes on to Amsterdam
OSAKA = 40
START = 1_700_000_000


def assemble(*parts):
    """Code out of numbers, bytes, and names: ":name" is a place to jump to, "@name" pushes it."""
    places, out = {}, b""
    for _ in range(2):
        out = b""
        for it in parts:
            if isinstance(it, int):
                out += bytes([it])
            elif isinstance(it, bytes):
                out += it
            elif it[0] == ":":
                places[it[1:]] = len(out)
                out += b"\x5b" if it[1] != "_" else b""
            else:
                out += b"\x60" + bytes([places.get(it[1:], 0)])
    return out


# Called with (first, end, v), it sets slot i to v * (i + 1) for each i from the first one to the end.
LOOP = (":loop", 0x81, 0x81, 0x10, 0x15, "@exit", 0x57)
WRITER = assemble(
    b"\x60\x20\x35\x5f\x35", *LOOP, b"\x60\x40\x35\x81\x60\x01\x01\x02\x81\x55\x60\x01\x01", "@loop", 0x56, ":exit", 0x00
)
# Sets three slots to the number that is pushed first, and has that number and some zeros as its code.
CHILD = b"\x7f" + bytes(32) + b"\x80\x5f\x55\x80\x60\x01\x55\x80\x60\x02\x55\x80\x5f\x52\x60\x3f\x16\x60\x20\x01\x5f\xf3"
# Called with (first, end), it makes a contract out of CHILD for each number.
FACTORY = assemble(
    0x60, len(CHILD), "@_child", b"\x5f\x39\x60\x20\x35\x5f\x35", *LOOP,
    b"\x80\x60\x01\x52\x60", len(CHILD), b"\x5f\x5f\xf0\x50\x60\x01\x01", "@loop", 0x56, ":exit", 0x00, ":_child", CHILD,
)


def deploy(code):
    return assemble(0x60, len(code), "@_code", b"\x5f\x39\x60", len(code), b"\x5f\xf3", ":_code", code)


def words(*numbers):
    return b"".join(it.to_bytes(32, "big") for it in numbers)


def account(i):
    return hashlib.sha256(b"account %d" % i).digest()[:20]


SENDER = bytes.fromhex("7e5f4552091a69125d5dfcb7b8c2659029395bdf")


def contract(nonce):
    return keccak(rlp([SENDER, nonce]))[12:]


def transaction(nonce, to, data, gas):
    return drive.transaction(nonce, to=to, data=data, gas=gas)


class Geth:
    """A Geth that runs already, at fixed ports"""

    def __init__(self, folder):
        self.engine, self.public = Line(8551, bytes.fromhex(open(folder + "/jwt.hex").read().strip())), Line(8545)
        assert wait(self.answers, 60) is not None, "Geth doesn't answer"

    def answers(self):
        # A connection whose request failed can't be used again.
        try:
            return Line(8545)("eth_chainId")
        except (OSError, http.client.HTTPException):
            return None

    def name(self):
        return self.public("admin_nodeInfo")["enode"].split("?")[0]

    point, give = Node.point, Node.give

    def build(self, parent, at, withdrawals, osaka, amsterdam, seconds):
        root = "0x%064x" % at
        attributes = {"timestamp": hex(at), "prevRandao": root, "suggestedFeeRecipient": "0x" + "aa" * 20}
        attributes |= {"withdrawals": withdrawals, "parentBeaconBlockRoot": root}
        state = {"headBlockHash": parent, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}
        is_new = at >= amsterdam
        if is_new:
            attributes |= {"slotNumber": hex((at - START) // 12), "targetGasLimit": hex(GAS)}
        out = self.engine("engine_forkchoiceUpdatedV4" if is_new else "engine_forkchoiceUpdatedV3", state, attributes)
        assert out["payloadStatus"]["status"] == "VALID", out
        time.sleep(seconds)
        version = 6 if is_new else 5 if at >= osaka else 4
        built = self.engine("engine_getPayloadV%d" % version, out["payloadId"])
        built = {k: built[k] for k in ("executionPayload", "executionRequests")} | {"hashes": [], "root": root}
        assert self.give(built) == "VALID"
        assert self.point(built["executionPayload"]["blockHash"]) == "VALID"
        return built


class Chain:
    """What is built on Geth, and what the blocks do"""

    def __init__(self, geth, folder, last=None):
        config = json.load(open(folder + "/genesis.json"))["config"]
        self.geth, self.osaka, self.amsterdam = geth, config["osakaTime"], config.get("amsterdamTime", 2**64)
        self.nonce = self.next_nonce()
        self.taken, self.dice, self.children = 0, random.Random(7), SMALL
        first = geth.public("eth_getBlockByNumber", "latest", False)
        self.parent, self.at, self.number = first["hash"], int(first["timestamp"], 16), int(first["number"], 16)

    def send(self, to, data, gas):
        answer = self.geth.public.full("eth_sendRawTransaction", transaction(self.nonce, to, data, gas))
        # After a sudden end of the last run, Geth's pool may be further on than its chain, and blocks take what is in there too.
        if "nonce too low" in str(answer.get("error")):
            self.nonce = self.next_nonce()
            return self.send(to, data, gas)
        # On a busy machine, the last run may also leave some that no block took. Another one with the same nonce does as well.
        known = ("already known", "replacement transaction underpriced")
        assert "error" not in answer or answer["error"]["message"] in known, answer
        self.nonce += 1

    def next_nonce(self):
        return int(self.geth.public("eth_getTransactionCount", "0x" + SENDER.hex(), "latest"), 16)

    def withdrawals(self, numbers):
        out = []
        for i in numbers:
            self.taken += 1
            out.append({"index": hex(self.taken + (self.number << 32)), "validatorIndex": "0x1", "address": "0x" + account(i).hex(), "amount": hex(1 + i % 77)})
        return out

    def block(self, withdrawals=(), seconds=0.0):
        self.at += 12
        built = self.geth.build(self.parent, self.at, list(withdrawals), self.osaka, self.amsterdam, seconds)
        self.parent, self.number = built["executionPayload"]["blockHash"], self.number + 1
        used = int(built["executionPayload"]["gasUsed"], 16)
        return built, used

    def traffic(self, seconds=0.15):
        """A block that changes a little of everything"""
        d = self.dice
        # New state costs much more in Amsterdam.
        gas, more = (16_000_000, 4_000_000) if self.at + 12 >= self.amsterdam else (6_000_000, 1_000_000)
        for k in range(3):
            large, first = contract(d.randrange(LARGE)), d.randrange(SLOTS + 5000)
            count = d.randrange(1, 200)
            self.send(large, words(first, first + count, d.choice([0, 0, 1, 2, 3, 12345])), gas)
        self.send(contract(LARGE), words(self.children, self.children + 3), more)
        self.children += 3
        some = [d.randrange(ACCOUNTS) for _ in range(30)] + [ACCOUNTS + d.randrange(10**9) for _ in range(20)]
        return self.block(self.withdrawals(some), seconds)


def make_genesis(folder, fork=""):
    base = json.load(open(drive.NEWER if fork == "amsterdam" else drive.GENESIS))
    base["config"]["osakaTime"] = START if fork == "osaka" else START + 12 * EARLY
    if fork == "amsterdam":
        base["config"]["amsterdamTime"] = START + 12 * (EARLY + OSAKA)
    base["timestamp"], base["gasLimit"] = hex(START), hex(GAS)
    json.dump(base, open(folder + "/genesis.json", "w"))


def make(folder):
    chain = Chain(Geth(folder), folder)
    begun, total = time.time(), 0
    with open(folder + "/blocks.jsonl", "w") as out:

        def note(it):
            built, used = it
            out.write(json.dumps(built) + "\n")
            return used

        for i in range(LARGE):
            chain.send(b"", deploy(WRITER), 1_000_000)
        chain.send(b"", deploy(FACTORY), 1_000_000)
        assert note(chain.block(seconds=0.5)) > 200_000
        # No transaction of Osaka may use so much gas, so a chain that begins with it has no large contracts at first.
        step = SLOTS // 4
        for i in range(LARGE if chain.osaka > START else 0):
            for first in range(0, SLOTS, step):
                chain.send(contract(i), words(first, first + step, i + 1), 950_000_000)
                assert note(chain.block(seconds=2)) > 20_000 * step, "slots are missing"
        for first in range(0, SMALL if chain.osaka > START else 0, SMALL // 5):
            chain.send(contract(LARGE), words(first, first + SMALL // 5), 950_000_000)
            assert note(chain.block(seconds=2)) > 80_000 * (SMALL // 5), "small contracts are missing"
        for first in range(0, ACCOUNTS, WITHDRAWN):
            note(chain.block(chain.withdrawals(range(first, first + WITHDRAWN))))
        while chain.at < chain.osaka - 12:
            note(chain.block())
        for _ in range(LATE):
            assert note(chain.traffic()) > 0
    print("%d blocks in %d seconds, Osaka since block %d" % (chain.number, time.time() - begun, EARLY))


def more(folder, count):
    chain = Chain(Geth(folder), folder)
    begun, empty = time.time(), 0
    for _ in range(count):
        # Geth begins with an empty block and has that until it's done with a better one. On a busy machine that takes a while.
        empty += chain.traffic(0.1)[1] == 0
    print("%d blocks more, up to %d, in %d s, %d of them without transactions" % (count, chain.number, time.time() - begun, empty))


def bring_up(other, folder):
    """Gives another client all blocks, unless it has them from the last time."""
    count = other.number()
    for i, line in enumerate(open(folder + "/blocks.jsonl")):
        if i < count:
            continue
        built = json.loads(line)
        status = other.give(built)
        assert status == "VALID", (i + 1, status, tail(other))
        assert other.point(built["executionPayload"]["blockHash"]) == "VALID"


def slow_line(names, rate):
    """Other names for these nodes, which lead to them over one line with so many bytes in a second. The way there isn't slow."""
    free, ports, is_open = time.monotonic(), [], threading.Event()

    async def pipe(r, w, is_slow):
        nonlocal free
        try:
            while data := await r.read(4096):
                if is_slow:
                    free = max(free, time.monotonic()) + len(data) / rate
                    await asyncio.sleep(free - time.monotonic())
                w.write(data)
                await w.drain()
        except OSError:
            pass
        finally:
            w.close()

    def to(port):
        async def serve(r, w):
            try:
                r2, w2 = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                return w.close()
            await asyncio.gather(pipe(r, w2, False), pipe(r2, w, True))

        return serve

    async def serve_all():
        for name in names:
            server = await asyncio.start_server(to(int(name.split("?")[0].rsplit(":", 1)[1])), "127.0.0.1", 0)
            ports.append(server.sockets[0].getsockname()[1])
        is_open.set()
        await asyncio.Event().wait()

    threading.Thread(target=asyncio.run, args=(serve_all(),), daemon=True).start()
    assert is_open.wait(10)
    return ["%s:%d?discport=0" % (name.split("?")[0].rsplit(":", 1)[0], port) for name, port in zip(names, ports)]


def run(folder, program, source, kills, pace, client=None):
    geth = Geth(folder)
    chain = Chain(geth, folder)
    net_sync.GENESIS = drive.GENESIS = folder + "/genesis.json"
    all, names = [], []
    if source in ("geth", "both"):
        names.append(geth.name())
    if source in ("other", "both"):
        os.makedirs(folder + "/other", exist_ok=True)
        other = Other(client, folder + "/other", "--peers", geth.name())
        all.append(other)
        begun = time.time()
        bring_up(other, folder)
        names.append(other.name())
        print("eth-rattle has all blocks after %d seconds" % (time.time() - begun))
        # Geth may be further on than the file, if this isn't the first run.
        other.point(chain.parent)
        assert wait(lambda: other.number() == chain.number, 300) is not None, ("eth-rattle doesn't follow", tail(other))
    if os.environ.get("LINE"):
        names = slow_line(names, 1000 * int(os.environ["LINE"]))
    # Every other one hears of a finalized block that is far back, as if the network couldn't finalize any for a long time.
    old = geth.public("eth_getBlockByNumber", "0x5", False)["hash"]
    some = [
        Learner(program, "%s/new-%s-%d-%d" % (folder, source, i, time.time()), int(it), names, old if i % 2 else None)
        for i, it in enumerate(kills.split(","))
    ]
    begun, blocks, is_over = time.time(), 0, False
    try:
        while time.time() - begun < 1800 and not all_done(some):
            loop = time.time()
            built, _ = chain.traffic()
            blocks += 1
            for it in some:
                it.blocks += it.done is None
            for it in all:
                assert it.give(built) == "VALID" and it.point(built["executionPayload"]["blockHash"]) == "VALID"
            with concurrent.futures.ThreadPoolExecutor(len(some)) as pool:
                finalized = geth.public("eth_getBlockByNumber", hex(chain.number - 70), False)["hash"]
                list(pool.map(lambda it: it.hear(built, finalized), some))
            time.sleep(max(0.0, pace - (time.time() - loop)))
        for it in some:
            what = "%s, %d kills" % (source, it.killed)
            took = round((it.done or time.time()) - begun, 1)
            check("%s: whole after %s seconds and %d blocks" % (what, took, it.blocks), it.done is not None, (it.statuses[-5:], tail(it.node)))
            check("%s: never said that a block is invalid" % what, all_are(it.statuses, ("SYNCING", "ACCEPTED", "VALID")), it.statuses)
            check("%s: all blocks after that were valid at once" % what, not it.lost, it.lost)
            print("        %s: %d MB of memory at most" % (what, it.node.most_memory()))
            if it.node.cuts:
                check("%s: %s" % (what, it.node.cuts), it.node.cuts.count > 0 and max(it.node.cuts.back, default=99) < 20, tail(it.node))
                it.node.cuts.is_over = True
            if it.done:
                log = open(it.node.folder + "/log.txt").read()
                lists = [int(it) for it in re.findall(r"the changes of (\d+) blocks put in", log)]
                if SYNC == "snap/2" and blocks > 150:
                    check("%s: the changes of %d blocks put in" % (what, max(lists, default=0)), sum(lists) > 0, tail(it.node))
                compare(it, geth)
                it.node.process.terminate()
                it.node.process.wait()
        with concurrent.futures.ThreadPoolExecutor(len(some)) as pool:
            list(pool.map(lambda it: examine(program, folder, it.node.folder), [it for it in some if it.done]))
        is_over = not drive.failed
    finally:
        for it in all + [it.node for it in some]:
            if it.process.poll() is None:
                it.kill()
        for it in some:
            print("--- %d kills" % it.killed)
            print("\n".join(line for line in open(it.node.folder + "/log.txt").read().split("\n") if "enode" not in line and "engine on" not in line)[-6000:])
            if is_over:
                shutil.rmtree(it.node.folder)


class Learner:
    """A client that begins with nothing, and may be killed again and again on its way"""

    def __init__(self, program, folder, kills, names, finalized):
        os.mkdir(folder)
        self.finalized, self.named = finalized, []
        self.node = Node(program, folder, "--peers", ",".join(names), "--sync", SYNC)
        self.kills, self.killed, self.statuses, self.done, self.blocks, self.lost = kills, 0, [], None, 0, []
        self.dice = random.Random(folder)
        self.next_kill = self.later()

    def later(self):
        # Sometimes right after the start, and sometimes after a good part of the work
        return time.time() + self.dice.choice([0.2, 2, 6, 15]) * self.dice.uniform(0.3, 1.5)

    def hear(self, built, finalized):
        """A new block. One that is done hears of them too until all are, since Geth has only the last 128 states to compare with."""
        try:
            finalized = self.finalized or finalized
            self.named.append(finalized)
            head = built["executionPayload"]["blockHash"]
            self.statuses.append((self.node.give(built), self.node.point(head, finalized, finalized)))
        except (OSError, AssertionError, http.client.HTTPException) as e:
            raise AssertionError((str(e), tail(self.node)))
        if self.statuses[-1] == ("VALID", "VALID"):
            self.done = self.done or time.time()
        elif self.done:
            self.lost.append(head)
        elif self.killed < self.kills and time.time() > self.next_kill:
            self.node.kill()
            self.killed += 1
            self.node.start()
            self.next_kill = self.later()


def all_done(some):
    return all(it.statuses[-10:] == [("VALID", "VALID")] * 10 for it in some)


def all_are(statuses, allowed):
    return all(it in allowed for pair in statuses for it in pair)


def compare(it, geth):
    node, d, same, count = it.node, random.Random(3), 0, 0
    at = hex(node.number())
    asked = [("eth_getBalance", "0x" + account(d.randrange(ACCOUNTS)).hex(), at) for _ in range(300)]
    asked += [("eth_getStorageAt", "0x" + contract(d.randrange(LARGE)).hex(), hex(d.randrange(SLOTS + 5000)), at) for _ in range(300)]
    asked += [("eth_getCode", "0x" + keccak(rlp([contract(LARGE), 1 + d.randrange(SMALL)]))[12:].hex(), at) for _ in range(100)]
    asked += [("eth_getBlockByNumber", at, True)]
    for question in asked:
        count += 1
        a, b = node.public(*question), geth.public(*question)
        same += all(b[k] == v for k, v in a.items() if k in b) if isinstance(a, dict) else a == b
    check("the same answers as Geth to %d questions" % count, same == count, (same, count))
    if it.finalized:
        # At first only its header is here, which is enough to accept it. It comes with the old blocks, so it may be here by now.
        answer = node.public.full("eth_getBlockByNumber", "finalized", False)
        if "error" in answer:
            check("it knows of the finalized block far back, and doesn't have it yet", answer["error"]["code"] == 4444, answer)
        else:
            check("the finalized block far back has come with the old ones", answer["result"]["hash"] == it.finalized, answer)
    else:
        finalized = node.public("eth_getBlockByNumber", "finalized", False)
        right = finalized["hash"] == geth.public("eth_getBlockByNumber", finalized["number"], False)["hash"]
        check("its finalized block is %d" % int(finalized["number"], 16), right and finalized["hash"] in it.named, finalized)


def examine(program, folder, new):
    begun = time.time()
    out = subprocess.run(
        [program, "--genesis", folder + "/genesis.json", "--folder", new + "/data", "--jwt-secret", new + "/jwt.hex", "--examine", "on"],
        capture_output=True, text=True,
    )
    check("all of the state read again in %.1f seconds: %s" % (time.time() - begun, out.stderr.strip()[-200:]), out.returncode == 0, out.stderr)


if __name__ == "__main__":
    what, folder = sys.argv[1], os.path.abspath(sys.argv[2])
    if what == "genesis":
        make_genesis(folder, *sys.argv[3:4])
    elif what == "make":
        make(folder)
    elif what == "more":
        more(folder, int(sys.argv[3]))
    else:
        run(folder, sys.argv[3], sys.argv[4], sys.argv[5], float(sys.argv[6]), *sys.argv[7:8])
        sys.exit(1 if drive.failed else 0)
