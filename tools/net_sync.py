#!/usr/bin/env python3
"""Lets real ethblood programs fetch chains from each other, and from another client if there is one.

    tools/net_sync.py ./ethblood [--peer ./peer] [--other CLIENT] [part ..]

Each client has a folder of its own and listens at 127.0.0.1 only. A new one gets nothing but the newest head, as from a
consensus client, and has to come out at the same state root as the one that has built the chain. `--peer` is the program of
apps/peer, which plays the node that lies. `--other` is eth-rattle's client. A part whose program is missing is skipped, and
says so.
"""
import os
import subprocess
import sys
import tempfile
import time

import drive
from drive import GENESIS, ZERO, Client, Port, check, free_port, transaction

LENGTH = 800
skipped = 0


def skip(what):
    global skipped
    skipped += 1
    print("skipped " + what)


class Node(Client):
    """A client that talks to others"""

    def __init__(self, program, folder, *options):
        self.options, self.listen = list(options), free_port()
        super().__init__(program, folder)

    def start(self):
        engine, public, secret = free_port(), free_port(), self.folder + "/jwt.hex"
        self.process = subprocess.Popen(
            [self.program, "--genesis", GENESIS, "--folder", self.folder + "/data", "--jwt-secret", secret]
            + ["--engine-port", str(engine), "--port", str(public), "--listen", "127.0.0.1:%d" % self.listen]
            + self.options,
            stderr=open(self.folder + "/log.txt", "a"),
        )
        for _ in range(200):
            time.sleep(0.05)
            try:
                Port(public)("eth_chainId")
                break
            except OSError:
                assert self.process.poll() is None, tail(self)
        self.key = bytes.fromhex(open(secret).read().strip().removeprefix("0x"))
        self.engine, self.public = Port(engine, self.key), Port(public)

    def name(self):
        return self.public("admin_nodeInfo")["enode"].split("?")[0]

    def point(self, head, safe=ZERO, finalized=ZERO):
        """What the client says to a new head"""
        state = {"headBlockHash": head, "safeBlockHash": safe, "finalizedBlockHash": finalized}
        return self.engine("engine_forkchoiceUpdatedV3", state, None)["payloadStatus"]["status"]

    def give(self, built):
        """What the client says to a new payload"""
        parts = built["executionPayload"], built["hashes"], built["root"], built["executionRequests"]
        return self.engine("engine_newPayloadV4", *parts)["status"]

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


def wait(holds, seconds):
    begun = time.time()
    while time.time() - begun < seconds:
        if holds():
            return round(time.time() - begun, 2)
        time.sleep(0.02)
    return None


def tail(node):
    return open(node.folder + "/log.txt").read()[-1500:]


def hash_of(built):
    return built["executionPayload"]["blockHash"]


def time_of(built):
    return int(built["executionPayload"]["timestamp"], 16)


class Town:
    def __init__(self, program, folder):
        self.program, self.folder, self.all = program, folder, []

    def node(self, *options):
        folder = "%s/%d" % (self.folder, len(self.all))
        os.mkdir(folder)
        self.all.append(Node(self.program, folder, *options))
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
    check("admin_peers", len(peers) == 1 and "eth/71" in peers[0]["caps"] and not peers[0]["network"]["inbound"], peers)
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


def main():
    args, options, parts = sys.argv[1:], {}, []
    program = os.path.abspath(args.pop(0))
    while args:
        it = args.pop(0)
        if it.startswith("--"):
            options[it] = os.path.abspath(args.pop(0))
        else:
            parts.append(it)
    with tempfile.TemporaryDirectory() as folder:
        town = Town(program, folder)
        try:
            source = town.node()
            first, at = source.first()
            begun = time.time()
            chain, nonce = build(source, first, at, LENGTH, 0)
            half = chain[LENGTH // 2]
            other, _ = build(source, hash_of(half), time_of(half) + 1, 60, 0, sent=0)
            source.choose(hash_of(chain[-1]))
            print("built %d blocks in %.1f s" % (LENGTH + 60, time.time() - begun))
            for name, run in [
                ("fetch", lambda: fetch(town, source, chain)),
                ("moving", lambda: moving(town, source, chain)),
                ("held", lambda: held(town, source, chain)),
                ("branches", lambda: branches(town, source, chain, other)),
                ("killed", lambda: killed(town, source, chain)),
                ("sent", lambda: sent(town, source, chain, nonce)),
            ]:
                if not parts or name in parts:
                    print("-- " + name)
                    run()
        finally:
            town.leave()
    print("%d failed, %d skipped" % (drive.failed, skipped))
    sys.exit(1 if drive.failed else 0)


if __name__ == "__main__":
    main()
