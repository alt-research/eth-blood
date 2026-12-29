#!/usr/bin/env python3
"""What ethblood and Geth tell those who listen while the same chain changes its branch.

    tools/news-beside-geth.py ETHBLOOD [--seed 1] [--blocks 24] [--steps 40] [--name NAME] [--folder FOLDER]

Another ethblood first builds a tree of blocks. Then both clients get the same transactions, blocks and heads, and after each head the news of
filters (HTTP) and subscriptions (WebSocket) are compared: logs, removed logs, heads, blocks and pending transactions, also in their order.
Geth is the one of `tools/beside-geth.py`, with its ports on 127.0.0.1 only. Geth doesn't go back to a block of its own chain, so no step
asks for that."""
import argparse
import collections
import importlib.util
import json
import os
import random
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import drive  # noqa: E402
from drive import CHAIN, ZERO, hexed, keccak, rlp, sign  # noqa: E402
from websocket import Socket  # noqa: E402

spec = importlib.util.spec_from_file_location("beside_geth", HERE + "/beside-geth.py")
beside = importlib.util.module_from_spec(spec)
spec.loader.exec_module(beside)

TELLER = 0x7E11
# log1(0, 0, calldata[0])
CODE = "0x5f355f5fa100"


class Side:
    def __init__(self, client, sockets):
        self.client, self.ask = client, client.public
        self.filters = {
            "logs, filter": self.ask("eth_newFilter", {}),
            "some logs, filter": self.ask("eth_newFilter", {"address": "0x%040x" % TELLER, "topics": [["0x%064x" % i for i in range(4)]]}),
            "blocks, filter": self.ask("eth_newBlockFilter"),
            "pending, filter": self.ask("eth_newPendingTransactionFilter"),
        }
        self.socket = Socket(sockets)
        self.names = {
            self.socket("eth_subscribe", "logs", {}): "logs, subscription",
            self.socket("eth_subscribe", "logs", {"topics": [["0x%064x" % i for i in range(4)]]}): "some logs, subscription",
            self.socket("eth_subscribe", "newHeads"): "heads, subscription",
            self.socket("eth_subscribe", "newPendingTransactions"): "pending, subscription",
        }

    def news(self, quiet=0.4):
        out = {name: [] for name in [*self.filters, *self.names.values()]}
        for name, it in self.socket.settled(1, quiet, quiet):
            out[self.names[name]].append(it)
        for what, name in self.filters.items():
            out[what] = self.ask("eth_getFilterChanges", name)
        return out


def tree(builder, dice, blocks):
    """Blocks on random parents, each with its parent's hash and the transactions that were new for it"""
    first, at = builder.first()
    out, heights = {}, {first: 0}
    for i in range(blocks):
        near = sorted(heights, key=heights.get)[-6:]
        parent = dice.choice(near)
        key, sent = 1000 + i, []
        for nonce in range(dice.randrange(4)):
            body = [CHAIN, nonce, 10**9, 10**11, 60_000, TELLER.to_bytes(20, "big"), 0, dice.randrange(6).to_bytes(32, "big"), []]
            sent.append(hexed(b"\x02" + rlp(body + sign(key, keccak(b"\x02" + rlp(body))))))
            builder.public("eth_sendRawTransaction", sent[-1])
        built = builder.build(parent, at + 12 * (heights[parent] + 1) + i % 3)
        head = built["executionPayload"]["blockHash"]
        if head in heights:
            continue
        heights[head] = heights[parent] + 1
        builder.choose(head)
        out[head] = (parent, sent, built)
    return out


def is_before(all, a, b):
    """Whether block a is on the way from the first block to b"""
    while b in all:
        if a == b:
            return True
        b = all[b][0]
    return a == b


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("ethblood")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--blocks", type=int, default=24)
    p.add_argument("--steps", type=int, default=40)
    p.add_argument("--name", default="news-beside-geth")
    p.add_argument("--folder")
    p.add_argument("--shown", type=int, default=3)
    a = p.parse_args()
    dice = random.Random(a.seed)
    folder = os.path.abspath(a.folder or tempfile.mkdtemp(prefix="news-beside-geth-"))
    with open(drive.GENESIS) as f:
        start = json.load(f)
    start["alloc"]["%040x" % TELLER] = {"balance": "0x0", "nonce": "0x1", "code": CODE}
    for i in range(a.blocks):
        start["alloc"][beside.chains.address_of(1000 + i)[2:]] = {"balance": hex(10**21)}
    with open(folder + "/genesis.json", "w") as f:
        json.dump(start, f)
    drive.GENESIS = folder + "/genesis.json"
    for name in ("builder", "ethblood"):
        os.makedirs(folder + "/" + name)
    builder = drive.Client(a.ethblood, folder + "/builder")
    try:
        all = tree(builder, dice, a.blocks)
    finally:
        builder.kill()
    drive.Client.more = ["--ws-port", str(drive.free_port())]
    blood, geth = drive.Client(a.ethblood, folder + "/ethblood"), None
    same, different, shown, fewer = (collections.Counter() for _ in range(4))
    try:
        geth = beside.Geth(drive.GENESIS, folder + "/geth", a.name, sockets=True)
        sides = [Side(blood, int(drive.Client.more[1])), Side(geth, geth.sockets)]
        head, given, moves = blood.first()[0], set(), 0

        def compare(step):
            mine, others = (side.news() for side in sides)
            for what in mine:
                x, y = mine[what], others[what]
                if what == "heads, subscription":
                    # Geth's headers here name what only later forks have, as null.
                    y = [{k: v for k, v in it.items() if v is not None} for it in y]
                if what in ("blocks, filter", "heads, subscription") and len(x) > 1 and len(y) == 1:
                    # Geth names only the newest of all that a head brings along.
                    fewer[what] += 1
                    x = x[-1:]
                if x == y:
                    same[what] += len(x)
                    continue
                if "pending" in what and sorted(x) == sorted(y):
                    # Geth takes its accounts in any order.
                    same[what] += len(x)
                    continue
                order = lambda list: sorted(json.dumps(it, sort_keys=True) for it in list)
                kind = what + (": another order" if order(x) == order(y) else "")
                different[kind] += 1
                shown[kind] += 1
                if shown[kind] <= a.shown:
                    brief = lambda list: [
                        it[:10] if isinstance(it, str) else it["hash"][:10] if "hash" in it else (it["blockNumber"], it["blockHash"][:10], it["logIndex"], it["removed"]) for it in list
                    ]
                    print("%s, %s\n    ethblood %s\n    Geth     %s" % (step, kind, brief(x), brief(y)), flush=True)
                    print("    %s" % beside.first_difference(x, y))

        def give(hash):
            """The block and those before it, to both"""
            if hash not in all or hash in given:
                return
            parent, sent, built = all[hash]
            give(parent)
            for raw in sent:
                # A block that came before may have it already.
                said = ["result" in side.ask.full("eth_sendRawTransaction", raw) for side in sides]
                assert said[0] == said[1], said
            for side in sides:
                status = side.client.engine("engine_newPayloadV4", built["executionPayload"], built["hashes"], built["root"], built["executionRequests"])
                assert status["status"] in ("VALID", "ACCEPTED"), status
            given.add(hash)

        for step in range(a.steps):
            goal = dice.choice([it for it in all if not is_before(all, it, head)])
            moves += not is_before(all, head, goal)
            give(goal)
            compare("step %d, new transactions" % step)
            for side in sides:
                out = side.client.engine("engine_forkchoiceUpdatedV3", {"headBlockHash": goal, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}, None)
                assert out["payloadStatus"]["status"] == "VALID", out
            way = []
            at = goal
            while not is_before(all, at, head):
                way.append(at[:10])
                at = all[at][0]
            compare("step %d, from %s back to %s, then %s" % (step, head[:10], at[:10], way[::-1]))
            head = goal
        print("seed %d: %d blocks, %d heads, %d of them on another branch" % (a.seed, len(all), a.steps, moves))
        for what in sorted(set(same) | set(different)):
            print("  %-45s %5d pieces of news the same, %3d answers different" % (what, same[what], different[what]))
        print("  %d times Geth named only the newest of several blocks, and ethblood all" % sum(fewer.values()))
    finally:
        blood.kill()
        if geth:
            geth.stop()
    sys.exit(1 if different else 0)


if __name__ == "__main__":
    main()
