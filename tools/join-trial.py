#!/usr/bin/env python3
"""Tries tools/join.py on a private network of tools/network.py: a start from a checkpoint, kills, and both guards.

    tools/network.py make NET geth/lighthouse/64 geth/lighthouse/64 geth/lighthouse/64 --early --find --name NAME --amsterdam 5
    tools/network.py start NET
    tools/join-trial.py NET FOLDER ETHBLOOD [--name eb-join] [--seed 1] [--kills 6] [--again]

The network begins with Cancun, as Hoodi did, so ethblood has to take its state from others, as soon as Osaka began 64 blocks ago. It finds them by discovery from one
first node, whose name has no port for connections, as those of public networks. Then:
1. Both clients start with empty folders, and the first kills come right then, while the state and the old blocks are fetched.
2. ethblood, Lighthouse or both get killed or stopped again and again. Each time the node has to come back to the head of the others.
3. The folder gets larger than it may, and later the disk seems to have too little room: a large file does that, with limits right beside
   what there is. Both guards have to stop their clients in good order, `start` has to refuse, and once the file is gone all has to go on.
4. All blocks and their receipts, and accounts and slots with proofs, are compared with Geth's, and `examine` makes all tries anew.
"""
import argparse
import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from join import GB, Node, ask, compare, head_of, one  # noqa: E402
from network import Network, docker, enode  # noqa: E402


class Trial:
    def __init__(self, a):
        self.a, self.dice, self.failed = a, random.Random(a.seed), 0
        self.net = Network(a.net)
        self.other = "http://127.0.0.1:%d" % self.net.port(1, 545)

    def say(self, *words):
        print(time.strftime("%H:%M:%S", time.gmtime()), *words, flush=True)

    def check(self, what, holds, seen=""):
        self.failed += not holds
        self.say("ok  " if holds else "FAIL", what, seen)

    def join(self, *args, quiet=True):
        done = subprocess.run([sys.executable, HERE + "/join.py", *args], capture_output=True, text=True)
        if not quiet or done.returncode:
            self.say("  join.py", args[0], "gave %d:" % done.returncode, (done.stdout + done.stderr).strip()[-300:])
        return done.returncode

    def at_head(self, seconds):
        """Waits until the node has the block of the others, and says how long that took"""
        begun = time.time()
        while time.time() < begun + seconds:
            try:
                (a, _, _), (b, _, _) = head_of(self.node.rpc), head_of(self.other)
                at = min(a, b)
                if a and abs(a - b) <= 1 and one(self.node.rpc, "eth_getBlockByNumber", hex(at), False)["hash"] == one(self.other, "eth_getBlockByNumber", hex(at), False)["hash"]:
                    return time.time() - begun
            except (OSError, TypeError, ValueError):
                pass
            time.sleep(0.5)
        return None

    def back(self, what, seconds=240):
        took = self.at_head(seconds)
        self.check("%s: at the head again" % what, took is not None, "after %.0f s" % took if took is not None else "not after %d s" % seconds)
        return took is not None

    def limits(self, **new):
        with open(self.a.folder + "/join.json") as f:
            s = json.load(f)
        s.update(new)
        with open(self.a.folder + "/join.json", "w") as f:
            json.dump(s, f, indent=2)
        self.node = Node(self.a.folder)

    def guard(self, what, file, size, **limits):
        """Sets limits that hold now, and breaks them with a large file"""
        self.join("stop", self.a.folder)
        old = {k: getattr(self.node, k) for k in limits}
        self.limits(**limits)
        self.join("start", self.a.folder)
        self.back(what + ", new limits")
        with open(file, "wb") as f:
            os.posix_fallocate(f.fileno(), 0, size)
        begun = time.time()
        while time.time() < begun + 180 and any(self.node.state(p)["runs"] for p in ("el", "cl")):
            time.sleep(0.5)
        ends = {p: self.node.state(p) for p in ("el", "cl")}
        self.check(what + ": both have stopped", not any(e["runs"] for e in ends.values()), "after %.0f s, with %s" % (time.time() - begun, [e["code"] for e in ends.values()]))
        self.check(what + ": by the guard", all(e["code"] == 77 for e in ends.values()))
        logs = docker("logs", "--tail", "4", self.node.full("el")) + subprocess.run(["docker", "logs", "--tail", "4", self.node.full("el")], capture_output=True, text=True).stderr
        self.say("  the last lines of ethblood:", " / ".join(logs.strip().splitlines()[-4:])[:500])
        self.check(what + ": start refuses", self.join("start", self.a.folder) != 0)
        os.remove(file)
        self.limits(**old)
        self.check(what + ": start works again", self.join("start", self.a.folder, quiet=False) == 0)
        self.back(what + ", with room again")

    def run(self):
        a = self.a
        first = enode(1, self.net.ip(1)).rsplit(":", 1)[0] + ":0?discport=30303"
        args = ["make", a.folder, "--private", a.net, "--ethblood", a.ethblood, "--name", a.name, "--bootnodes", first, "--checkpoints",
                ",".join("http://%s:5052" % self.net.ip(i) for i in range(1, len(self.net.nodes) + 1)), "--port", str(a.port)]
        self.check("make", self.join(*args) == 0)
        self.node = Node(a.folder)
        self.check("start from a checkpoint", self.join("start", a.folder, quiet=False) == 0)
        for i in range(3):
            time.sleep(self.dice.uniform(1, 7))
            self.join("kill", a.folder, "el")
            self.join("start", a.folder)
        self.back("three kills at the start", 600)
        for i in range(a.kills):
            how, what = self.dice.choice(["kill", "kill", "stop"]), self.dice.choice([["el"], ["el"], ["cl"], []])
            away = self.dice.choice([0, 0, 5, 30])
            self.join(how, a.folder, *what)
            time.sleep(away)
            self.join("start", a.folder)
            if not self.back("%s %s, %d s away" % (how, " ".join(what) or "both", away)):
                break
            time.sleep(self.dice.uniform(2, 15))
        free, used = self.node.room()
        self.guard("the folder is too large", a.folder + "/large", GB, most_disk=used + GB // 2)
        free, used = self.node.room()
        # Others write to this disk too.
        self.guard("the disk is short", a.folder + "/large", 12 * GB, keep_free=free - 6 * GB)
        self.finish()

    def finish(self):
        begun = time.time()
        # The old blocks may still be on their way.
        while one(self.node.rpc, "eth_getBlockByNumber", "0x1", False) is None and time.time() < begun + 180:
            time.sleep(1)
        head, bad, count, forks = head_of(self.node.rpc)[0] - 1, [], 0, {}
        for at in range(0, head + 1, 20):
            some = range(at, min(at + 20, head + 1))
            for call in ("eth_getBlockByNumber", "eth_getBlockReceipts"):
                calls = [(call, hex(n), True) if call == "eth_getBlockByNumber" else (call, hex(n)) for n in some]
                for n, x, y in zip(some, ask(self.node.rpc, *calls), ask(self.other, *calls)):
                    count += 1
                    if x != y or x[0] is None:
                        bad.append((call, n, str(x)[:150], str(y)[:150]))
        self.check("all blocks and receipts from the first one to %d are those of Geth" % head, not bad, "%d answers, %d different %s" % (count, len(bad), bad[:2]))
        got = compare(self.node.rpc, self.other, 100, self.dice, 2000)
        self.check("accounts and slots", not got["faults"], "%s, different: %s" % (got["same"], got["faults"][:3]))
        self.join("stop", self.a.folder)
        self.check("examine", self.node.examine() == 0)
        self.say("%d failures" % self.failed)


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("net")
    p.add_argument("folder")
    p.add_argument("ethblood")
    p.add_argument("--name", default="eb-join")
    p.add_argument("--port", type=int, default=26545)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--kills", type=int, default=6)
    p.add_argument("--again", action="store_true", help="only step 4, with a folder of an earlier trial")
    a = p.parse_args()
    t = Trial(a)
    if a.again:
        t.node = Node(a.folder)
        t.join("start", a.folder)
        t.back("started again")
        t.finish()
    else:
        t.run()
    return 1 if t.failed else 0


if __name__ == "__main__":
    sys.exit(main())
