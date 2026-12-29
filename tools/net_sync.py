#!/usr/bin/env python3
"""Lets real ethblood programs fetch chains from each other, and from another client if there is one.

    tools/net_sync.py ./ethblood [--peer ./peer] [--other CLIENT] [--at-once N] [part ..]

Each client has a folder of its own and listens at 127.0.0.1 only. A new one gets nothing but the newest head, as from a
consensus client, and has to come out at the same state root as the one that has built the chain. `--peer` is the program of
apps/peer, which plays the node that lies. `--other` is eth-rattle's client. A part whose program is missing is skipped, and
says so. With `--at-once`, N parts run at the same time, each with clients, folders and ports of its own. The chain is built once then,
for all parts but one.
"""
import concurrent.futures
import glob
import http.client
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import drive
from drive import GENESIS, ZERO, Client, Port, check, rlp, transaction

LENGTH = 800
skipped = 0
# The system gives ports above these to anybody who asks for any, also to a process beside this one at the same moment.
next_port = int(os.environ.get("NET_SYNC_PORT") or random.randrange(20_000, 24_000))


def free_port():
    global next_port
    while True:
        next_port += 1
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", next_port))
                return next_port
            except OSError:
                pass


def skip(what):
    global skipped
    skipped += 1
    print("skipped " + what)


class Line(Port):
    """A port whose connection may have ended because nobody has used it for a while"""

    used = 0

    def post(self, body, headers=None):
        if time.time() - self.used > 10:
            self.connection.close()
        self.used = time.time()
        return super().post(body, headers)


def outpost_of(client):
    """The process of this client that talks to other nodes, or 0"""
    for thread in glob.glob("/proc/%d/task/*/children" % client.process.pid):
        try:
            for pid in open(thread).read().split():
                if b"--others" in open("/proc/%s/cmdline" % pid, "rb").read().split(b"\0"):
                    return int(pid)
        except OSError:
            pass
    return 0


class Cuts:
    """Kills the process that talks to other nodes again and again, each time after between LEAST and MOST seconds, and notes how long it takes until
    the client is connected again"""

    def __init__(self, client, least, most):
        self.client, self.least, self.most, self.count, self.back, self.is_over = client, least, most, 0, [], False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        dice = random.Random(self.client.folder)
        while not self.is_over:
            time.sleep(dice.uniform(self.least, self.most))
            pid = outpost_of(self.client)
            try:
                if not pid or self.is_over:
                    continue
                os.kill(pid, signal.SIGKILL)
                self.count += 1
                # The count of before may still be there for a moment.
                begun = time.time()
                while time.time() - begun < 20 and outpost_of(self.client) in (0, pid):
                    time.sleep(0.005)
                port = Port(self.client.public.number)
                while time.time() - begun < 20 and int(port("net_peerCount"), 16) == 0:
                    time.sleep(0.01)
                self.back.append(round(time.time() - begun, 2))
            except (OSError, AssertionError, http.client.HTTPException):
                pass  # The client itself has just ended.

    def __str__(self):
        back = sorted(self.back)
        return "%d cuts, and connected again after %s" % (self.count, "%.2f s, at most %.2f" % (back[len(back) // 2], back[-1]) if back else "no time that counts")


class Node(Client):
    """A client that talks to others. With CUTS=LEAST,MOST in the environment, its process for that gets killed all the time."""

    cuts = None

    def __init__(self, program, folder, *options):
        self.options, self.listen = list(options), free_port()
        if os.environ.get("LIAR_HOW") and type(self) is Node:
            os.environ["LIAR_REAL"] = os.path.abspath(program)
            self.options += ["--test-others", os.path.join(os.path.dirname(os.path.abspath(__file__)), "lying-outpost.py")]
        super().__init__(program, folder)
        if os.environ.get("CUTS") and type(self) is Node:
            self.cuts = Cuts(self, *map(float, os.environ["CUTS"].split(",")))

    def start(self):
        engine, public, secret = free_port(), free_port(), self.folder + "/jwt.hex"
        self.process = subprocess.Popen(
            [self.program, "--genesis", GENESIS, "--folder", self.folder + "/data", "--jwt-secret", secret]
            + ["--engine-port", str(engine), "--port", str(public), "--listen", "127.0.0.1:%d" % self.listen]
            + self.options,
            stderr=open(self.folder + "/log.txt", "a"),
        )
        self.wait_for_start(public)
        self.key = bytes.fromhex(open(secret).read().strip().removeprefix("0x"))
        self.engine, self.public = Line(engine, self.key), Line(public)

    def wait_for_start(self, public):
        # It takes about 5 seconds, and more than 10 if many start at once.
        end = time.time() + 60
        while time.time() < end:
            time.sleep(0.05)
            try:
                return Port(public)("eth_chainId")
            except OSError:
                assert self.process.poll() is None, tail(self)
        raise AssertionError("no answer 60 seconds after the start: " + tail(self))

    def most_memory(self):
        """In MB, since the start"""
        return int(re.search(r"VmHWM:\s+(\d+)", open("/proc/%d/status" % self.process.pid).read())[1]) // 1024

    def name(self):
        return self.public("admin_nodeInfo")["enode"].split("?")[0]

    def point(self, head, safe=ZERO, finalized=ZERO):
        """What the client says to a new head"""
        state = {"headBlockHash": head, "safeBlockHash": safe, "finalizedBlockHash": finalized}
        return self.engine("engine_forkchoiceUpdatedV3", state, None)["payloadStatus"]["status"]

    def give(self, built):
        """What the client says to a new payload"""
        parts = built["executionPayload"], built["hashes"], built["root"], built["executionRequests"]
        # Only payloads of Amsterdam have a slot.
        return self.engine("engine_newPayloadV5" if "slotNumber" in parts[0] else "engine_newPayloadV4", *parts)["status"]

    def number(self):
        return int(self.public("eth_blockNumber"), 16)

    def reach(self, built, seconds=60):
        """How long it took to have this block as the head, or nothing if it didn't"""
        want = built["executionPayload"]
        took = wait(lambda: self.public("eth_getBlockByNumber", "latest", False)["hash"] == want["blockHash"], seconds)
        if took is not None:
            head = self.public("eth_getBlockByNumber", "latest", False)
            assert head["stateRoot"] == want["stateRoot"], head
        return took


class Other(Node):
    """eth-rattle's client"""

    def start(self):
        engine, public, secret = free_port(), free_port(), self.folder + "/jwt.hex"
        with open(secret, "w") as f:
            f.write("5e" * 32)
        self.process = subprocess.Popen(
            [self.program, "--genesis", GENESIS, "--data", self.folder + "/data", "--jwt", secret]
            + ["--engine", "127.0.0.1:%d" % engine, "--rpc", "127.0.0.1:%d" % public, "--listen", "127.0.0.1:%d" % self.listen]
            + self.options,
            stdout=open(self.folder + "/log.txt", "a"),
            stderr=subprocess.STDOUT,
        )
        self.wait_for_start(public)
        self.engine, self.public = Line(engine, b"\x5e" * 32), Line(public)


def wait(holds, seconds):
    begun = time.time()
    while time.time() - begun < seconds:
        if holds():
            return round(time.time() - begun, 2)
        time.sleep(0.02)
    return None


def tail(node):
    return open(node.folder + "/log.txt").read()[-20_000:]


def hash_of(built):
    return built["executionPayload"]["blockHash"]


def time_of(built):
    return int(built["executionPayload"]["timestamp"], 16)


class Town:
    def __init__(self, program, folder):
        self.program, self.folder, self.all = program, folder, []

    def node(self, *options, other=None, data=None):
        folder = "%s/%d" % (self.folder, len(self.all))
        os.mkdir(folder)
        if data:
            shutil.copytree(data, folder + "/data")
        self.all.append(Other(other, folder, *options) if other else Node(self.program, folder, *options))
        return self.all[-1]

    def leave(self, *nodes):
        for it in nodes or self.all:
            if it.process.poll() is None:
                it.kill()


def build(node, parent, at, count, nonce, sent=2):
    """Builds blocks with some transactions each, on a block of this time. Gives all of them, and the next nonce."""
    out = []
    for i in range(count):
        for _ in range(sent if i % 3 == 0 else 0):
            data = os.urandom(40) if i % 2 else b""
            node.public("eth_sendRawTransaction", transaction(nonce, to=bytes([i % 200 + 1]) * 20, value=i + 1, data=data))
            nonce += 1
        at += 12
        out.append(node.make(parent, at))
        parent = hash_of(out[-1])
    return out, nonce


# What is tried


def fetch(town, source, chain):
    head = chain[-1]
    new = town.node("--peers", source.name())
    check("a peer", wait(lambda: new.public("net_peerCount") == "0x1", 10) is not None, tail(new))
    peers = new.public("admin_peers")
    check("admin_peers", len(peers) == 1 and "eth/72" in peers[0]["caps"] and not peers[0]["network"]["inbound"], peers)
    check("eth_syncing before", new.public("eth_syncing") is False)
    said = new.give(head), new.point(hash_of(head))
    check("SYNCING while blocks are missing", said == ("SYNCING", "SYNCING"), said)
    progress = new.public("eth_syncing")
    took = new.reach(head)
    check("%d blocks from the newest payload alone, in %s s" % (len(chain), took), took is not None, tail(new))
    check("eth_syncing on the way", progress is not False and int(progress["highestBlock"], 16) >= len(chain) - 1, progress)
    check("eth_syncing afterwards", wait(lambda: new.public("eth_syncing") is False, 3) is not None)
    said = new.give(head), new.point(hash_of(head), hash_of(chain[-3]), hash_of(chain[-9]))
    check("VALID afterwards", said == ("VALID", "VALID"), said)
    middle = chain[len(chain) // 2]["executionPayload"]
    found = new.public("eth_getBlockByNumber", middle["blockNumber"], False)
    check("a block in the middle", found["hash"] == middle["blockHash"], found)
    town.leave(new)

    new = town.node("--peers", source.name())
    new.point(hash_of(head))
    check("the same from the head's hash alone", new.reach(head) is not None, tail(new))
    town.leave(new)


def named(town, source, chain):
    """Nodes that a user names while the client runs, as hive does it"""
    new = town.node()
    said = new.public.full("admin_addPeer", source.name())
    check("admin_addPeer is off", "--admin on" in str(said.get("error")), said)
    town.leave(new)
    new = town.node("--admin", "on")
    new.point(hash_of(chain[-1]))
    check("it takes a node", new.public("admin_addPeer", source.name()) is True)
    check("something else gets an error", "error" in new.public.full("admin_addPeer", "enode://1@2"))
    check("and it fetches from there", new.reach(chain[-1]) is not None, tail(new))
    check("the node is static", new.public("admin_peers")[0]["network"]["static"])
    town.leave(new)


def moving(town, source, chain):
    """A new head comes again and again while the client fetches, as with a consensus client that is at the head."""
    new = town.node("--peers", source.name())
    for i in range(LENGTH // 2, LENGTH, 5):
        new.give(chain[i])
        new.point(hash_of(chain[i]), "0x" + "55" * 32, "0x" + "66" * 32)
        time.sleep(0.05)
    new.give(chain[-1])
    new.point(hash_of(chain[-1]))
    check("a head that moves", new.reach(chain[-1]) is not None, tail(new))
    town.leave(new)


def imported(town, source, chain, raws):
    """Blocks from files, the last of which is cut, and one that is invalid"""
    folder = town.folder
    blocks = [bytes.fromhex(it[2:]) for it in raws[:60]]
    wrong = bytes.fromhex(spoil(raws[:61], 61)[0][60][2:])
    for name, data in ("a", b"".join(blocks[:40])), ("b", wrong), ("c", b"".join(blocks[40:]) + raws[60][2:22].encode()):
        with open("%s/%s.rlp" % (folder, name), "wb") as f:
            f.write(data)
    new = town.node("--import", ",".join("%s/%s.rlp" % (folder, it) for it in "abc"))
    check("blocks from files", new.number() == 60 and new.reach(chain[59], 1) is not None, tail(new))
    check("what was left out", "60 blocks from files, 2 left out" in tail(new), tail(new))
    new.kill()
    new.start()
    check("the same files once more", new.number() == 60, tail(new))
    check("and it goes on", new.give(chain[60]) == "VALID" and new.point(hash_of(chain[60])) == "VALID", tail(new))
    town.leave(new)


def killed(town, source, chain):
    new = town.node("--peers", source.name())
    name = new.name()
    new.point(hash_of(chain[-1]))
    for goal in (50, 250, 500):
        wait(lambda: new.number() >= goal, 30)
        new.kill()
        new.start()
        at = new.number()
        check("after SIGKILL at block %d or later, it goes on from %d" % (goal, at), at >= goal, tail(new))
        check("the same name", new.name() == name)
        new.point(hash_of(chain[-1]))
    check("the head after three times SIGKILL", new.reach(chain[-1]) is not None, tail(new))
    town.leave(new)


def branches(town, source, chain, other):
    """`other` leaves the chain in its middle."""
    new = town.node("--peers", source.name())
    new.point(hash_of(chain[-1]))
    wait(lambda: new.number() >= 100, 30)
    new.point(hash_of(other[-1]))
    check("another branch while it fetches", new.reach(other[-1]) is not None, tail(new))
    said = new.point(hash_of(chain[-1]))
    check("and back again, first %s" % said, new.reach(chain[-1]) is not None, tail(new))
    town.leave(new)


def held(town, source, chain):
    """Payloads that come before their parents, and no other node"""
    new = town.node()
    for built in chain[:10]:
        assert new.give(built) == "VALID"
    new.point(hash_of(chain[9]))
    said = [new.give(built) for built in reversed(chain[11:20])]
    check("payloads without their parents", set(said) == {"SYNCING"}, said)
    check("a head among them", new.point(hash_of(chain[19])) == "SYNCING")
    check("the missing one", new.give(chain[10]) == "VALID")
    check("then all of them", new.reach(chain[19], 5) is not None and new.point(hash_of(chain[19])) == "VALID", tail(new))
    for built in reversed(chain[20:25]):
        new.give(built)
    check("a head after all are here is valid at once", new.point(hash_of(chain[24])) == "VALID", tail(new))
    town.leave(new)


def sent(town, source, chain, nonce):
    """Transactions go from node to node, and so do their blobs."""
    # Other parts have left transactions of the same account in the source's pool. That is only in memory.
    source.kill()
    source.start()
    source.point(hash_of(chain[-1]))
    new = town.node("--peers", source.name())
    new.point(hash_of(chain[-1]))
    assert new.reach(chain[-1]) is not None, tail(new)
    time.sleep(0.5)
    hash = new.public("eth_sendRawTransaction", transaction(nonce, value=7))
    took = wait(lambda: source.public("eth_getTransactionByHash", hash), 10)
    check("a transaction goes to another node, in %s s" % took, took is not None, tail(new))
    blob = source.public("eth_sendRawTransaction", drive.with_blobs(nonce + 1, 2))
    took = wait(lambda: new.public("eth_getTransactionByHash", blob), 10)
    check("one with blobs, in %s s" % took, took is not None, tail(new))
    made = source.make(hash_of(chain[-1]), time_of(chain[-1]) + 12)
    check("both are in a block", len(made["executionPayload"]["transactions"]) == 2, made["executionPayload"]["transactions"])
    blobs = new.engine("engine_getBlobsV2", made["hashes"])
    check("getBlobsV2 of blobs that came from another node", blobs is not None and len(blobs) == 2)
    said = new.give(made), new.point(hash_of(made))
    check("the other node takes the block", said == ("VALID", "VALID"), said)
    town.leave(new)


def both(town, source, chain):
    """One node is there for callers of IPv4 and of IPv6 at the same port."""
    middle = town.node("--peers", source.name(), "--listen", "[::]:%d" % free_port())
    middle.point(hash_of(chain[-1]))
    assert middle.reach(chain[-1]) is not None, tail(middle)
    key, port = middle.name().split("@")[0], middle.name().rsplit(":", 1)[1]
    for place, own in ("127.0.0.1", "127.0.0.1"), ("[::1]", "[::1]"):
        new = town.node("--peers", "%s@%s:%s" % (key, place, port), "--listen", "%s:%d" % (own, free_port()))
        new.point(hash_of(chain[-1]))
        took = new.reach(chain[-1])
        check("a node at [::] gives its blocks to one that calls %s, in %s s" % (place, took), took is not None, tail(new))
        seen = {it["network"]["remoteAddress"].rsplit(":", 1)[0] for it in middle.public("admin_peers")}
        check("it knows its caller as %s" % place, place in seen and not any("ffff" in it for it in seen), seen)
        town.leave(new)
    town.leave(middle)


# Nodes that aren't honest


class Liar:
    """apps/peer with these blocks, which it may lie about"""

    def __init__(self, program, folder, first, blocks, *options):
        self.folder = folder
        for name, lines in ("first", [first]), ("blocks", blocks):
            with open("%s/%s.txt" % (folder, name), "w") as f:
                f.write("\n".join(lines))
        self.process = subprocess.Popen(
            [program, "--network", "1337", "--first", folder + "/first.txt", "--blocks", folder + "/blocks.txt"]
            + ["--seconds", "600"] + list(options),
            stderr=open(folder + "/log.txt", "w"),
        )
        wait(lambda: "listens at" in tail(self), 20)
        self.enode = tail(self).split("listens at ")[1].split()[0].split("?")[0]

    def name(self):
        return self.enode

    def kill(self):
        self.process.kill()
        self.process.wait()


def liar(town, program, source, blocks, *options):
    """One that has these blocks from the start"""
    folder = "%s/%d" % (town.folder, len(town.all))
    os.mkdir(folder)
    town.all.append(Liar(program, folder, source.public("debug_getRawHeader", "0x0"), blocks, *options))
    return town.all[-1]


def items(data):
    """The items of an RLP list, each as RLP"""

    def size(at):
        kind = data[at]
        if kind < 0x80:
            return 0, 1
        if kind < 0xB8:
            return 1, kind - 0x80
        if kind < 0xC0:
            return 1 + kind - 0xB7, int.from_bytes(data[at + 1 : at + 1 + kind - 0xB7], "big")
        if kind < 0xF8:
            return 1, kind - 0xC0
        return 1 + kind - 0xF7, int.from_bytes(data[at + 1 : at + 1 + kind - 0xF7], "big")

    head, length = size(0)
    assert head + length == len(data)
    at, out = head, []
    while at < len(data):
        head, length = size(at)
        out.append(data[at : at + head + length])
        at += head + length
    return out


def as_list(parts):
    body = b"".join(parts)
    if len(body) < 56:
        return bytes([0xC0 + len(body)]) + body
    size = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([0xF7 + len(size)]) + size + body


def spoil(raws, number):
    """The same chain with a wrong state root in block `number`, and the blocks after it on top of that one. Gives its hashes too."""
    out, hashes, parent = [], [], None
    for i, raw in enumerate(raws, 1):
        block = items(bytes.fromhex(raw[2:]))
        header = items(block[0])
        if i == number:
            header[3] = b"\xa0" + b"\x77" * 32
        if parent:
            header[0] = b"\xa0" + parent
        block[0] = as_list(header)
        if i >= number:
            parent = drive.keccak(block[0])
        out.append("0x" + as_list(block).hex())
        hashes.append("0x" + drive.keccak(block[0]).hex())
    return out, hashes


def lies(town, program, source, chain, raws, *which):
    at = LENGTH // 4
    for lie in which:
        bad = liar(town, program, source, raws, "--lie", lie, "--from", str(at))
        alone = town.node("--peers", bad.name())
        check("connected with one that lies about " + lie, wait(lambda: alone.public("net_peerCount") == "0x1", 10) is not None)
        alone.point(hash_of(chain[-1]))
        both = town.node("--peers", bad.name() + "," + source.name())
        wait(lambda: both.public("net_peerCount") == "0x2", 10)
        both.point(hash_of(chain[-1]))
        took = both.reach(chain[-1], 90)
        check("%s: with an honest one beside it, all blocks in %s s" % (lie, took), took is not None, tail(both))
        gone = wait(lambda: alone.public("net_peerCount") == "0x0", 90)
        check("%s: it has to go, after %s s more" % (lie, gone), gone is not None, tail(alone))
        said = alone.point(hash_of(chain[-1])), alone.number() < at
        check("%s: alone, no block after the last good one" % lie, said == ("SYNCING", True), (said, alone.number()))
        town.leave(bad, alone, both)


def invalid(town, program, source, chain, raws):
    """A chain whose hashes and bodies fit, with one block that is wrong"""
    at = LENGTH // 4
    blocks, hashes = spoil(raws, at)
    assert hashes[at - 2] == hash_of(chain[at - 2]) and hashes[at - 1] != hash_of(chain[at - 1])
    bad = liar(town, program, source, blocks)
    new = town.node("--peers", bad.name())
    wait(lambda: new.public("net_peerCount") == "0x1", 10)
    check("a head after an invalid block", new.point(hashes[-1]) == "SYNCING")
    took = wait(lambda: new.point(hashes[-1]) == "INVALID", 30)
    state = {"headBlockHash": hashes[-1], "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}
    said = new.engine("engine_forkchoiceUpdatedV3", state, None)["payloadStatus"]
    last = said["latestValidHash"] == hash_of(chain[at - 2])
    check("is INVALID with the last valid block, after %s s" % took, took is not None and last, (said, tail(new)))
    check("the one that sent it has to go", wait(lambda: new.public("net_peerCount") == "0x0", 10) is not None, tail(new))
    check("the head is a valid one", new.number() < at, new.number())
    town.leave(bad, new)


def apart(town, program, source, chain):
    """The process that talks to other nodes ends: right after its start, while the client has a node that a user has named, and by what a node sends."""
    new = town.node("--admin", "on")
    new.public("admin_addPeer", source.name())
    assert wait(lambda: new.public("net_peerCount") == "0x1", 10) is not None
    name, old = new.name(), outpost_of(new)
    os.kill(old, signal.SIGKILL)
    assert wait(lambda: outpost_of(new) not in (0, old), 10) is not None
    took = wait(lambda: [it["network"]["static"] for it in new.public("admin_peers")] == [True], 10)
    check("a node that a user has named is there again after %s s" % took, took is not None, tail(new))
    check("the client has the same name", new.name() == name)
    new.point(hash_of(chain[-1]))
    check("and it fetches from there", new.reach(chain[-1]) is not None, tail(new))
    town.leave(new)

    folder = "%s/early" % town.folder
    os.mkdir(folder)
    seen = []

    def strike():
        """Kills it as soon as it is there."""
        while not seen:
            for path in glob.glob("/proc/[0-9]*/cmdline"):
                try:
                    if folder.encode() in open(path, "rb").read() and b"--others" in open(path, "rb").read():
                        seen.append(int(path.split("/")[2]))
                        os.kill(seen[0], signal.SIGKILL)
                except (OSError, ProcessLookupError):
                    pass

    hand = threading.Thread(target=strike)
    hand.start()
    new = Node(town.program, folder, "--peers", source.name())
    town.all.append(new)
    hand.join()
    new.point(hash_of(chain[-1]))
    took = new.reach(chain[-1])
    check("killed at its start, it comes again, and all blocks in %s s" % took, took is not None, tail(new))
    town.leave(new)

    # A transaction that ends the process while it reads it, as a fault in its code would
    bait = town.folder + "/bait.txt"
    with open(bait, "w") as f:
        fields = [1337, 0, 10**9, 10**11, 21000, b"\x11" * 20, 1, b"", [], 1, b"\x22" * 32, b"\xfa" * 32]
        f.write("0x02" + rlp(fields).hex())
    new = town.node("--peers", source.name(), "--test-faults", "on")
    new.point(hash_of(chain[-1]))
    assert new.reach(chain[-1]) is not None
    before = outpost_of(new)
    bad = liar(town, program, source, [], "--peer", new.name(), "--send", bait, "--key", "42" * 32)
    took = wait(lambda: "has ended" in tail(new), 20)
    check("a node ends the process, after %s s" % took, took is not None, (tail(new), tail(bad)))
    check("that node is left alone", "will be left alone" in tail(new), tail(new))
    took = wait(lambda: outpost_of(new) not in (0, before) and new.public("net_peerCount") == "0x1", 20)
    check("the honest one is there again after %s s" % took, took is not None, tail(new))
    town.leave(bad)
    bad = liar(town, program, source, [], "--peer", new.name(), "--send", bait, "--key", "42" * 32)
    time.sleep(5)
    check("and the other one can't do it again", tail(new).count("has ended") == 1 and "gone" in tail(bad), (tail(new), tail(bad)))
    built = source.make(hash_of(chain[-1]), time_of(chain[-1]) + 12)
    check("the client takes blocks", source.give(built) == "VALID" and new.give(built) == "VALID" and new.point(hash_of(built)) == "VALID", tail(new))
    town.leave(bad, new)


def stops(town, source, chain):
    """The only other node is killed while the client fetches, and comes back later."""
    middle = town.node("--peers", source.name())
    middle.point(hash_of(chain[-1]))
    assert middle.reach(chain[-1]) is not None
    # How long the client needs for all of them depends on the machine. If it was done before the other node ended, one more tries it with
    # less time.
    pause = 0.8
    while True:
        new = town.node("--peers", middle.name())
        new.point(hash_of(chain[-1]))
        time.sleep(pause)
        middle.kill()
        time.sleep(1)
        at = new.number()
        if at < LENGTH or pause < 0.02:
            break
        pause /= 1.5
        town.leave(new)
        middle.start()
    check("the other node has stopped, at block %d" % at, at < LENGTH, at)
    check("SYNCING meanwhile", new.point(hash_of(chain[-1])) == "SYNCING" and new.public("eth_syncing") is not False)
    middle.start()
    took = new.reach(chain[-1], 90)
    check("it is back, and all blocks are here after %s s" % took, took is not None, tail(new))
    town.leave(middle, new)


def states(town, program, source, chain):
    """Whole states with all slots and codes, each part with its proofs, from eth-blood to the node that only tries things"""
    middle = town.node("--peers", source.name())
    middle.point(hash_of(chain[-1]))
    assert middle.reach(chain[-1]) is not None, tail(middle)
    # The last two are too long ago.
    for number, is_there in (LENGTH, True), (LENGTH - 64, True), (LENGTH - 127, True), (LENGTH - 129, False), (5, False):
        it = liar(town, program, source, [], "--peer", middle.name(), "--want", hash_of(chain[-1]), "--states", str(number))
        took = wait(lambda: "the state has the root" in tail(it) or it.process.poll() is not None, 30 if is_there else 5)
        said = tail(it)
        fetched = [line for line in said.splitlines() if "accounts" in line or "codes" in line]
        if is_there:
            check("the state after block %d, in %s s: %s" % (number, took, ", ".join(fetched)), took is not None and "FAILED" not in said, said)
        else:
            check("the state after block %d isn't there" % number, "the state has the root" not in said, said)
        town.leave(it)
    middle.kill()
    middle.start()
    it = liar(town, program, source, [], "--peer", middle.name(), "--want", hash_of(chain[-1]), "--states", str(LENGTH))
    check("the head's state after a restart", wait(lambda: "the state has the root" in tail(it), 30) is not None, tail(it))
    town.leave(it, middle)


def busy(town, program, source, chain, nonce):
    """What the consensus client waits for new blocks, with nobody else there and with nodes that ask for everything all the time"""
    # The source may have transactions left from other parts.
    builder = town.node("--peers", source.name())
    builder.point(hash_of(chain[-1]))
    assert builder.reach(chain[-1]) is not None, tail(builder)
    ahead, _ = build(builder, hash_of(chain[-1]), time_of(chain[-1]), 90, nonce, sent=20)
    town.leave(builder)
    node = town.node("--peers", source.name())
    node.point(hash_of(chain[-1]))
    assert node.reach(chain[-1]) is not None, tail(node)

    def times(blocks):
        out = []
        for built in blocks:
            begun = time.time()
            said = node.give(built), node.point(hash_of(built))
            out.append(1000 * (time.time() - begun))
            assert said == ("VALID", "VALID"), said
            time.sleep(0.05)
        out.sort()
        return "median %.1f ms, longest %.1f ms" % (out[len(out) // 2], out[-1]), out

    alone, first = times(ahead[:30])
    others = []

    def one_more():
        # Blocks, receipts and a state, and then the same again
        options = "--peer", node.name(), "--want", hash_of(chain[-1]), "--states", str(LENGTH)
        others.append(liar(town, program, source, [], *options))

    done = 0
    for _ in range(6):
        one_more()
    out = []
    for at in range(30, 90):
        for it in list(others):
            if "has all of it" in tail(it) or it.process.poll() is not None:
                assert "FAILED" not in tail(it), tail(it)
                town.leave(it)
                others.remove(it)
                done += 1
                one_more()
        out += times(ahead[at : at + 1])[1]
    out.sort()
    print("        alone: " + alone)
    print("        beside six nodes that ask for everything (%d got it): median %.1f ms, longest %.1f ms" % (done, out[len(out) // 2], out[-1]))
    # One block in ten may wait for the disk, or for whatever else this machine does. The part `slow` looks at the disk.
    usual = first[len(first) // 2]
    check("nobody else holds up the blocks", out[len(out) // 2] < 3 * usual + 5 and out[len(out) * 9 // 10] < 3 * usual + 50, out)
    town.leave(node, *others)


def slow(program):
    """The same on a disk that takes 200 ms for each sync: no answer may wait for one"""
    if not sys.platform.startswith("linux"):
        return skip("the disk can be slowed down only on Linux")
    tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slow-disk.py")
    out = subprocess.run([sys.executable, "-B", tool, program, "--delay", "200", "--blocks", "40", "--most", "150"], capture_output=True, text=True)
    print("        " + "\n        ".join(line for line in out.stdout.splitlines() if "newPayload" in line or "forkchoiceUpdated" in line))
    check("no answer waits for a sync of 200 ms", out.returncode == 0, (out.stdout + out.stderr)[-1000:])


def snap(town, program, source, chain):
    """eth-rattle gets a state from eth-blood, and only the blocks around it."""
    new = town.node("--peers", source.name(), "--sync", "snap", other=program)
    new.give(chain[-1])
    new.point(hash_of(chain[-1]))
    took = new.reach(chain[-1], 60)
    log = open(new.folder + "/log.txt").read()
    check("eth-rattle has the head with a state from eth-blood, in %s s" % took, took is not None and "has the state after block" in log, log[-2500:])
    check("and all accounts are the same", all(
        new.public("eth_getBalance", it, "latest") == source.public("eth_getBalance", it, "latest")
        for it in [drive.ME] + ["0x" + bytes([i % 200 + 1]).hex() * 20 for i in range(0, 200, 3)]
    ))
    town.leave(new)


def beside(town, program, source, chain, nonce):
    """eth-rattle gets all blocks from eth-blood, and then a new eth-blood gets them from eth-rattle."""
    a = town.node("--peers", source.name(), other=program)
    check("eth-rattle connects", wait(lambda: int(a.public("net_peerCount"), 16) == 1, 20) is not None, tail(a))
    a.give(chain[-1])
    a.point(hash_of(chain[-1]))
    took = a.reach(chain[-1], 90)
    check("eth-rattle fetches %d blocks from eth-blood, in %s s" % (LENGTH, took), took is not None, tail(a))
    if took is None:
        return town.leave(a)
    new = town.node("--peers", a.name())
    check("eth-blood connects", wait(lambda: new.public("net_peerCount") == "0x1", 20) is not None, tail(new))
    print("        " + str([(it["name"], it["caps"]) for it in new.public("admin_peers")]))
    new.give(chain[-1])
    new.point(hash_of(chain[-1]))
    took = new.reach(chain[-1], 90)
    check("eth-blood fetches them from eth-rattle, in %s s" % took, took is not None, tail(new))
    time.sleep(1)
    for client, to, what in (new, a, "eth-rattle"), (a, new, "eth-blood"):
        hash = client.public("eth_sendRawTransaction", transaction(nonce, value=9))
        took = wait(lambda: to.public("eth_getTransactionByHash", hash), 15)
        check("a transaction goes to %s, in %s s" % (what, took), took is not None, (tail(new), tail(a)))
        nonce += 1
    blob = a.public("eth_sendRawTransaction", drive.with_blobs(nonce, 2))
    took = wait(lambda: new.public("eth_getTransactionByHash", blob), 15)
    check("one with blobs goes to eth-blood, in %s s" % took, took is not None, (tail(new), tail(a)))
    town.leave(a, new)


PARTS = "silence fetch named moving held branches both killed imported stops lies invalid apart beside states busy slow snap sent".split()


def make_chain(source):
    """All that the parts have to know about the chain, once it is built"""
    first, at = source.first()
    begun = time.time()
    chain, nonce = build(source, first, at, LENGTH, 0)
    half = chain[LENGTH // 2]
    other, _ = build(source, hash_of(half), time_of(half) + 1, 60, 0, sent=0)
    source.choose(hash_of(chain[-1]))
    raws = [source.public("debug_getRawBlock", it["executionPayload"]["blockNumber"]) for it in chain]
    print("built %d blocks in %.1f s" % (LENGTH + 60, time.time() - begun), flush=True)
    return chain, nonce, other, raws


def at_once(program, count, arguments, parts):
    """Builds the chain, runs each part in a process of its own, prints what each says when it ends, and adds up."""
    with tempfile.TemporaryDirectory() as folder:
        town = Town(program, folder)
        try:
            made = make_chain(town.node())
        finally:
            town.leave()
        with open(folder + "/chain.json", "w") as f:
            json.dump(made, f)
        run_parts(count, arguments, folder, parts)


def run_parts(count, arguments, folder, parts):
    def run(i):
        begun = time.time()
        # A client that has just started has only the state after its head, and eth-rattle wants an older one.
        chain = [] if parts[i] == "snap" else ["--chain", folder]
        out = subprocess.run(
            [sys.executable, "-B", os.path.abspath(__file__)] + arguments + chain + [parts[i]],
            capture_output=True, text=True, env=dict(os.environ, NET_SYNC_PORT=str(next_port + 200 * (i + 1))),
        )
        return parts[i], time.time() - begun, out

    failed, left_out, fine = 0, 0, 0
    with concurrent.futures.ThreadPoolExecutor(count) as pool:
        for part, took, out in pool.map(run, range(len(parts))):
            print("%s-- after %.1f s\n" % (out.stdout, took), flush=True)
            last = re.search(r"^(\d+) failed, (\d+) skipped$", out.stdout, re.M)
            if last is None:
                print("FAILED  %s came to no end: %s" % (part, out.stderr[-3000:]))
            failed += int(last[1]) if last else 1
            left_out += int(last[2]) if last else 0
            fine += len(re.findall(r"^ok ", out.stdout, re.M))
    print("%d ok, %d failed, %d skipped" % (fine, failed, left_out))
    sys.exit(1 if failed else 0)


def main():
    args, options, parts = sys.argv[1:], {}, []
    program = os.path.abspath(args.pop(0))
    while args:
        it = args.pop(0)
        if it == "--at-once":
            count = int(args.pop(0))
            arguments = [program] + [word for pair in options.items() for word in pair]
            while args and args[0].startswith("--"):
                arguments += [args.pop(0), os.path.abspath(args.pop(0))]
            at_once(program, count, arguments, parts + args or PARTS)
        if it.startswith("--"):
            options[it] = os.path.abspath(args.pop(0))
        else:
            parts.append(it)
    with tempfile.TemporaryDirectory() as folder:
        town = Town(program, folder)
        try:
            peer, other_one, made = options.get("--peer"), options.get("--other"), options.get("--chain")
            if made:
                source = town.node(data=made + "/0/data")
                with open(made + "/chain.json") as f:
                    chain, nonce, other, raws = json.load(f)
                # The client was killed right after the last block, so it may have lost some.
                for built in chain + other:
                    assert source.give(built) == "VALID", tail(source)
                source.choose(hash_of(chain[-1]))
            else:
                source = town.node()
                chain, nonce, other, raws = make_chain(source)
            for name, run in [
                ("fetch", lambda: fetch(town, source, chain)),
                ("named", lambda: named(town, source, chain)),
                ("moving", lambda: moving(town, source, chain)),
                ("held", lambda: held(town, source, chain)),
                ("branches", lambda: branches(town, source, chain, other)),
                ("both", lambda: both(town, source, chain)),
                ("killed", lambda: killed(town, source, chain)),
                ("imported", lambda: imported(town, source, chain, raws)),
                ("stops", lambda: stops(town, source, chain)),
                ("lies", peer and (lambda: lies(town, peer, source, chain, raws, "headers", "bodies", "nothing"))),
                ("silence", peer and (lambda: lies(town, peer, source, chain, raws, "silence"))),
                ("apart", peer and (lambda: apart(town, peer, source, chain))),
                ("invalid", peer and (lambda: invalid(town, peer, source, chain, raws))),
                ("beside", other_one and (lambda: beside(town, other_one, source, chain, nonce))),
                ("states", peer and (lambda: states(town, peer, source, chain))),
                ("busy", peer and (lambda: busy(town, peer, source, chain, nonce))),
                ("slow", lambda: slow(town.program)),
                ("snap", other_one and (lambda: snap(town, other_one, source, chain))),
                ("sent", lambda: sent(town, source, chain, nonce)),
            ]:
                if parts and name not in parts:
                    continue
                print("-- " + name)
                if run:
                    run()
                else:
                    skip(name + ", since its program isn't given")
        finally:
            town.leave()
    print("%d failed, %d skipped" % (drive.failed, skipped))
    sys.exit(1 if drive.failed else 0)


if __name__ == "__main__":
    main()
