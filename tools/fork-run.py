#!/usr/bin/env python3
"""Takes a network from tools/network.py over the fork to Amsterdam, with traffic for every node and with trouble at the worst moments.

    tools/fork-run.py FOLDER SETUP [--first NODE] [--cut NODE] [--kill-before NODE] [--kill-in-first NODE] [--anew NODE]
                      [--anew-before 20] [--minutes 5] [--trouble] [--seed 7]

Start it right after `network.py start`. The network has to be made with --amsterdam EPOCH, and EPOCH has to be 2 or later.

--first          this node's validators make the first block of the fork: those of all others stop for the slots before it
--cut            this node hears nobody from 2 slots before the fork to 8 slots after it, so it makes its own first block, and leaves it again
--kill-before    its execution client is killed 2 s before the fork, and started again at once
--kill-in-first  its execution client is killed as soon as it has the first block of the fork, and started again at once
--anew           its execution client loses its folder --anew-before seconds before the fork, and gets back as the network says (blocks or snap)
--minutes        how long it goes on after the fork
--trouble        with kills and cuts of the nodes that build blocks, one every five minutes, and the node of --anew begins anew two more times

If a client calls a payload invalid, everything stops at once and stays as it is, with all folders and logs: containers are stopped, not
removed. Otherwise the report says who built which block around the fork, and what each client said to its consensus client. Then all nodes
are compared with the first Geth among them: blocks, receipts, logs, proofs, traces, and the access lists of all blocks since the fork.
It ends with 0 if all is the same, 1 if a comparison found a difference, and 3 if it stopped.
SETUP is the file trusted_setup.txt of c-kzg-4844.
"""
import argparse
import collections
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from drive import hexed, keccak, token  # noqa: E402

spec = importlib.util.spec_from_file_location("long_run", HERE + "/long-run.py")
long_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(long_run)
ask = long_run.ask


class Wrong(Exception):
    pass


class Run(long_run.Run):
    def __init__(self, a):
        super().__init__(a.folder, a.setup, 0, a.seed, 15)
        with open(a.folder + "/net.json") as f:
            net = json.load(f)
        self.nodes, self.first_slot = net["nodes"], 32 * net["amsterdam"]
        self.fork = self.begin + self.first_slot * self.slot
        self.end = self.fork + 60 * a.minutes
        self.a, self.wrong = a, None
        with open(a.folder + "/jwt.hex") as f:
            self.key = bytes.fromhex(f.read().strip()[2:])

    def until(self, moment):
        time.sleep(max(0, moment - time.time()))

    def engine(self, i, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        q = urllib.request.Request("http://127.0.0.1:%d" % (self.ports + 551 + 1000 * i), body, {"Content-Type": "application/json", "Authorization": "Bearer " + token(self.key)})
        with urllib.request.urlopen(q, timeout=30) as answer:
            return json.load(answer)

    # What goes wrong

    def guard(self):
        """Stops everything as soon as a client calls a block invalid."""
        while not self.is_over:
            for i in range(1, self.count + 1):
                said = subprocess.run(["docker", "logs", "--since", "6s", "%s-%d-look" % (self.name, i)], capture_output=True, text=True).stdout
                bad = [line for line in said.split("\n") if "INVALID" in line]
                if bad and not self.wrong:
                    self.wrong = "node %d (%s): %s" % (i, self.kinds[i - 1], bad[0])
                    names = ["%s-%d-%s" % (self.name, k, part) for part in ("vc", "cl", "el") for k in range(1, self.count + 1)]
                    subprocess.run(["docker", "stop", "-t", "20", *names], capture_output=True)
                    self.is_over = True
            time.sleep(2)

    def traffic(self):
        if self.wrong:
            raise Wrong(self.wrong)
        super().traffic()

    # What happens around the fork

    def make_first(self, node):
        """Lets only this node propose until it has made the first block of the fork. Teku holds its validators itself, so it can't be kept from it."""
        slots = []
        for epoch in (self.first_slot // 32, self.first_slot // 32 + 1):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/eth/v1/validator/duties/proposer/%d" % (self.ports + 1052, epoch), timeout=5) as answer:
                    slots += [int(it["slot"]) for it in json.load(answer)["data"] if self.whose[int(it["validator_index"])] == node]
            except OSError:
                # Only the next epoch is known.
                break
        first = min(slots)
        self.say("node %d proposes first in slot %d, %d after the fork" % (node, first, first - self.first_slot))
        others = ["%s-%d-vc" % (self.name, i) for i in set(self.whose) - {node} if not self.kinds[i - 1].endswith("/teku")]
        if first > self.first_slot:
            self.until(self.fork - 0.3)
            try:
                subprocess.run(["docker", "pause", *others], capture_output=True, check=True)
                self.until(self.begin + first * self.slot - 0.3)
            finally:
                subprocess.run(["docker", "unpause", *others], capture_output=True)

    def cut_off(self, node):
        self.until(self.fork - 2 * self.slot)
        self.say("node %d is cut off" % node)
        self.net("split", node)
        self.until(self.fork + 8 * self.slot)
        self.say("node %d is back; heads: %s" % (node, [h and (h[0], h[1][:10]) for h in map(self.head, range(1, self.count + 1))]))
        self.net("join")

    def again(self, node, why):
        begun = time.time()
        self.net("kill", node, "el")
        self.net("go", node, "el")
        while not self.head(node):
            time.sleep(0.05)
        self.say("node %d killed %s, and answers again after %.1f s, %.1f s after the fork, at block %d" % (node, why, time.time() - begun, time.time() - self.fork, self.head(node)[0]))

    def kill_before(self, node):
        self.until(self.fork - 2)
        self.again(node, "right before the fork")

    def kill_in_first(self, node):
        self.until(self.fork)
        while True:
            try:
                block = ask(self.port(node), "eth_getBlockByNumber", "latest", False)
                if int(block["timestamp"], 16) >= self.fork:
                    return self.again(node, "in the first block of the fork, %d" % int(block["number"], 16))
            except (OSError, TypeError, ValueError):
                pass
            time.sleep(0.01)

    def lose_all(self, node):
        """Its execution client begins with an empty folder. Says when it has a state again."""
        self.net("wipe", node, "el")
        begun = time.time()
        self.net("go", node, "el")
        self.say("node %d begins anew, %d s after the fork" % (node, begun - self.fork))
        while time.time() - begun < 1200:
            head, others = self.head(node), self.head(1 if node != 1 else 2)
            if head and others and head[0] and others[0] - head[0] < 3:
                break
            time.sleep(0.5)
        self.say("node %d is at the head again after %.0f s, %.0f s after the fork, with block %s" % (node, time.time() - begun, time.time() - self.fork, head and head[0]))
        said = subprocess.run(["docker", "logs", "--tail", "12", "%s-%d-el" % (self.name, node)], capture_output=True, text=True)
        for line in (said.stdout + said.stderr).strip().split("\n"):
            print("      " + line[:250], flush=True)

    def go(self):
        a = self.a
        self.until(self.begin + self.slot)
        self.wake()
        self.wait(self.fork - 3 * self.slot - max(a.anew_before, 5) - time.time())
        plans = [(self.make_first, a.first), (self.cut_off, a.cut), (self.kill_before, a.kill_before), (self.kill_in_first, a.kill_in_first)]
        if a.anew:
            plans.append((lambda node: (self.until(self.fork - a.anew_before), self.lose_all(node)), a.anew))
        tasks = [threading.Thread(target=what, args=(node,)) for what, node in plans if node]
        for t in tasks:
            t.start()
        while any(t.is_alive() for t in tasks) or time.time() < self.fork + 9 * self.slot:
            self.wait(1)
        self.settle("the fork")
        self.around()
        if a.trouble:
            self.trouble()
        self.wait(self.end - time.time())

    def trouble(self):
        others = [i for i in range(1, self.count + 1) if i != self.a.anew]
        mine = [i for i in others if self.kinds[i - 1].startswith("ethblood")]
        plan = [lambda: self.kill(mine[0], 1, "el"), lambda: self.cut(mine[0], 60), lambda: self.anew_later(), lambda: self.kill(others[-1], 5, "el"),
                lambda: self.cut(others[-1], 60, True), lambda: self.cut(mine[0], 60, True), lambda: self.anew_later(), lambda: self.kill(mine[0], 15, "cl", "el")]
        at = time.time()
        for what in plan:
            at += 300
            if at + 200 > self.end:
                break
            self.wait(at - time.time())
            what()
            self.settle("trouble after the fork")

    def anew_later(self):
        if self.a.anew:
            self.lose_all(self.a.anew)

    # What came out

    def around(self):
        head, table = self.head(1)[0], []
        for n in range(1, head + 1):
            block = ask(self.port(1), "eth_getBlockByNumber", hex(n), False)
            slot = round((int(block["timestamp"], 16) - self.begin) / self.slot)
            if -6 <= slot - self.first_slot <= 12:
                table.append((n, slot, block))
        for n, slot, b in table:
            self.say("  block %d, slot %d%s, by node %d (%s): %d transactions, %d gas, %d blobs, access lists %s, %s" % (
                n, slot, " (Amsterdam)" if slot >= self.first_slot else "", int(b["miner"][-2:], 16), self.kinds[int(b["miner"][-2:], 16) - 1], len(b["transactions"]),
                int(b["gasUsed"], 16), int(b["blobGasUsed"], 16) // 131072, (b.get("blockAccessListHash") or "none")[:10], b["hash"][:18]))

    def lists(self):
        """Compares what the Engine API gives as access lists of all blocks since the fork, and checks some against the hash in the header."""
        head, geth = self.head(1)[0], next(i for i, k in enumerate(self.kinds, 1) if k.startswith("geth"))
        first = next(n for n in range(1, head + 1) if int(ask(self.port(1), "eth_getBlockByNumber", hex(n), False)["timestamp"], 16) >= self.fork)
        counts = {i: [0, 0, 0] for i in range(1, self.count + 1)}
        checked, wrong, size = 0, 0, 0
        for begin in range(first, head + 1, 32):
            count = min(32, head + 1 - begin)
            all = {i: self.engine(i, "engine_getPayloadBodiesByRangeV2", hex(begin), hex(count)).get("result") for i in counts}
            for k in range(count):
                right = all[geth] and all[geth][k]
                for i, bodies in all.items():
                    own = bodies and bodies[k]
                    # Same, different, and not there
                    counts[i][2 if not own or not own.get("blockAccessList") else own != right] += 1
                if right and right.get("blockAccessList"):
                    raw = bytes.fromhex(right["blockAccessList"][2:])
                    size += len(raw)
                    if len(raw) < 20_000 or k == 0:
                        checked += 1
                        wrong += hexed(keccak(raw)) != ask(self.port(1), "eth_getBlockByNumber", hex(begin + k), False)["blockAccessListHash"]
        self.say("access lists and bodies of blocks %d to %d, %d bytes, against node %d: %s" % (
            first, head, size, geth, "; ".join("node %d: %d same, %d different, %d not there" % (i, *c) for i, c in counts.items())))
        self.say("  %d lists hashed, %d don't fit their header" % (checked, wrong))
        return not wrong and not any(c[1] for c in counts.values())

    def old_payloads(self, most=100):
        """Asks each Lighthouse and Lodestar for the payloads of final blocks since the fork. It has deleted them, and asks its execution client for the
        body and the access list (`engine_getPayloadBodiesByHashV2`), as it does when another node wants them."""
        fetch = lambda i, what: json.load(urllib.request.urlopen("http://127.0.0.1:%d/eth/v1/beacon/%s" % (self.ports + 52 + 1000 * i, what), timeout=20))
        asked = [i for i, k in enumerate(self.kinds, 1) if k.endswith(("/lighthouse", "/lodestar"))]
        last = min(int(fetch(i, "states/head/finality_checkpoints")["data"]["finalized"]["epoch"]) for i in asked) * 32
        if last <= self.first_slot:
            self.say("payloads of final blocks: NOT CHECKED, since no block after the fork is final yet")
            return True
        slots = range(self.first_slot, last, max(1, (last - self.first_slot) // most))
        counts, why, all_same = {i: collections.Counter() for i in asked}, {}, True
        for slot in slots:
            said = {}
            for i in asked:
                try:
                    # Lodestar writes some letters of an address large, which says nothing but that the address has no typing error.
                    said[i] = json.dumps(fetch(i, "execution_payload_envelopes/%d" % slot)["data"], sort_keys=True).lower()
                    counts[i]["given"] += 1
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        counts[i]["no payload in this slot"] += 1
                    else:
                        counts[i]["fails"] += 1
                        why.setdefault(i, e.read().decode(errors="replace")[:300])
            all_same = all_same and len(set(said.values())) < 2
        self.say("payloads of final blocks, slots %d to %d, from the consensus clients: %s; those given are %s" % (
            self.first_slot, last, "; ".join("node %d: %s" % (i, dict(c)) for i, c in counts.items()), "the same" if all_same else "DIFFERENT"))
        for i, text in why.items():
            self.say("  node %d: %s" % (i, text))
        return all_same and not why


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("folder")
    p.add_argument("setup")
    for name in ("--first", "--cut", "--kill-before", "--kill-in-first", "--anew"):
        p.add_argument(name, type=int, default=0, metavar="NODE")
    p.add_argument("--anew-before", type=float, default=20)
    p.add_argument("--minutes", type=float, default=5)
    p.add_argument("--trouble", action="store_true")
    p.add_argument("--seed", type=int, default=7)
    run = Run(p.parse_args())
    run.look()
    for i in range(1, run.count + 1):
        threading.Thread(target=run.watch, args=(i,), daemon=True).start()
    for what in (run.weigh, run.guard, run.ask_who_proposes):
        threading.Thread(target=what, daemon=True).start()
    try:
        run.go()
        run.finish()
    except (long_run.Apart, Wrong) as e:
        run.say("STOPPED:", type(e).__name__, e)
        for sender in run.senders.values():
            sender.terminate()
        run.report()
        print("everything is still there, in %s and in the containers %s-*" % (run.folder, run.name))
        sys.exit(3)
    run.report()
    is_good = run.lists()
    is_good = run.old_payloads() and is_good
    geth = next(i for i, k in enumerate(run.kinds, 1) if k.startswith("geth"))
    for i in range(1, run.count + 1):
        if i != geth:
            done = subprocess.run([sys.executable, HERE + "/traffic.py", "compare", "http://127.0.0.1:%d" % run.port(i), "http://127.0.0.1:%d" % run.port(geth), "--states", "60"])
            is_good = is_good and done.returncode == 0
    sys.exit(not is_good)


if __name__ == "__main__":
    main()
