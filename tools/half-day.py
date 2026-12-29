#!/usr/bin/env python3
"""Twelve hours of a network from tools/network.py with six different nodes, load from spamoor, and trouble at set times.

    tools/half-day.py FOLDER SETUP [--hours 12] [--load 1] [--on 16-31] [--watch LOG] [--compare-last 1500]

Start it right after `network.py start`. Nodes 1 to 3 have to be ethblood, all six have validators. What happens, in parts of the time:

    0.08 and 0.12   node 1 is stopped in the usual way and started again, node 2 is killed
    0.17 to 0.33    node 2 is off, with its consensus client and validators; node 1 is killed meanwhile
    0.39            node 3 loses all that it has, and begins with the state of others
    0.46            the network is cut in two halves for three epochs, so none of them can make a block final, and each has its own branch
    0.54 to 0.67    clients of other makers are killed and stopped, then node 1 with its consensus client
    0.75            again two halves, with all three ethblood on one side, and node 1 is killed in between
    0.83            nodes 1, 2 and 3 are stopped and started one after another, and killed again ten times
    0.88            node 1 begins anew as well

After each event all nodes have to come to the same chain. Every answer INVALID to a consensus client is written down with what both said.
Slots without a block count for the node whose validators had them, apart for those in which something was done to that node on purpose
(and for all nodes while the network is cut). At the end ethblood is compared with Geth as tools/traffic.py does it, and all others by
each block's hash, receipts and logs and by accounts.

--watch LOG is what `tools/join.py watch` says about another client on this machine. If its `newPayload` takes a third longer over half an hour than
in the hours before, everything of this network stops. SETUP is the file trusted_setup.txt of c-kzg-4844.
"""
import argparse
import collections
import importlib.util
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("long_run", HERE + "/long-run.py")
long_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(long_run)
ask = long_run.ask
SPAMOOR = "ethpandaops/spamoor:master"
RICH = 80


class Stopped(Exception):
    pass


def long_code(size, seed):
    """Code for a creation whose contract is `size` bytes long and never twice the same: it has the number of the block in it."""
    rest = random.Random(seed).randbytes(size - 64)
    # The bytes behind these 17 go to 64, and the block's number to 32. The first byte of the contract is a STOP.
    begin = bytes.fromhex("61%04x6011604039" "43602052" "61%04x5ff3" % (len(rest), size))
    return "0x" + (begin + rest).hex()


class Run(long_run.Run):
    def __init__(self, a):
        super().__init__(a.folder, a.setup, 3600 * a.hours, 7, 60)
        with open(a.folder + "/net.json") as f:
            self.fork = json.load(f).get("amsterdam", 0) * 32
        self.a, self.wrong, self.refused, self.excused, self.disk = a, None, [], [], collections.defaultdict(list)
        self.began = time.time()

    def look(self):
        super().look()
        if self.a.on:
            subprocess.run(["docker", "update", "--cpuset-cpus", self.a.on, *("%s-%d-look" % (self.name, i) for i in range(1, self.count + 1))], capture_output=True, check=True)

    # Load

    def spam(self):
        load = self.a.load
        many = lambda n: max(1, round(n * load))
        with open(self.folder + "/spamoor.yaml", "w") as f:
            json.dump([
                {"scenario": "eoatx", "name": "ether", "config": {"throughput": many(60), "max_pending": 200, "max_wallets": 60, "base_fee": 200, "random_target": True, "random_amount": True, "amount": 100}},
                {"scenario": "erc20tx", "name": "tokens", "config": {"throughput": many(20), "max_pending": 80, "max_wallets": 20, "base_fee": 200, "random_target": True}},
                {"scenario": "storagespam", "name": "slots", "config": {"throughput": many(3), "max_pending": 9, "max_wallets": 10, "base_fee": 200, "gas_units_to_burn": 2000000}},
                {"scenario": "storagerefundtx", "name": "slots that go", "config": {"throughput": many(1), "max_pending": 4, "max_wallets": 5, "base_fee": 200, "slots_per_call": 50}},
                {"scenario": "blob-combined", "name": "blobs", "config": {"throughput": many(3), "max_pending": 9, "max_wallets": 10, "base_fee": 200, "blob_fee": 200, "sidecars": 3, "fulu_activation": 0}},
                {"scenario": "setcodetx", "name": "7702", "config": {"throughput": many(5), "max_pending": 20, "max_wallets": 10, "base_fee": 200, "max_authorizations": 4, "random_target": True, "gas_limit": 1500000}},
                {"scenario": "deploytx", "name": "long codes", "config": {"throughput": 1, "max_pending": 2, "max_wallets": 20, "base_fee": 15, "bytecodes": ",".join(long_code(n, n) for n in (4000, 9000, 24576))}},
            ], f)
        subprocess.run(["docker", "rm", "-f", self.name + "-spamoor"], capture_output=True)
        # By address, since ethblood and Geth don't answer to names that they don't know.
        place = lambda i: subprocess.run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", "%s-%d-box" % (self.name, i)], capture_output=True, text=True).stdout.strip()
        hosts = [x for i in range(1, self.count + 1) for x in ("-h", "http://%s:18545" % place(i))]
        done = subprocess.run(["docker", "run", "-d", "--name", self.name + "-spamoor", *(["--cpuset-cpus", self.a.on] if self.a.on else []), "--network", self.name + "-net", "--cpus", "2", "--memory", "1g",
                               "--log-opt", "max-size=50m", "-v", self.folder + "/spamoor.yaml:/load.yaml:ro", SPAMOOR, "run", "/load.yaml", *hosts, "-p", "%064x" % (self.before + RICH),
                               "--slot-duration", "%gs" % self.slot], capture_output=True, text=True)
        if done.returncode:
            sys.exit(done.stderr)

    def traffic(self):
        """Besides spamoor, all kinds of transactions of tools/traffic.py, for one ethblood and Geth"""
        if self.wrong:
            raise Stopped(self.wrong)
        for i in (1, 4):
            if i not in self.senders or self.senders[i].poll() is not None:
                self.senders[i] = subprocess.Popen(
                    [sys.executable, HERE + "/traffic.py", "send", "http://127.0.0.1:%d" % self.port(i), str(self.before + i * 11 - 10), self.setup, "--seconds", "1800", "--pause", "1", *self.more],
                    stdout=open("%s/sent-%d.txt" % (self.folder, i), "a"), stderr=subprocess.STDOUT)

    # What is watched

    def guard(self):
        """Notes each INVALID, with what the client wrote then"""
        seen = set()
        while not self.is_over:
            for i in range(1, self.count + 1):
                said = subprocess.run(["docker", "logs", "--since", "20s", "%s-%d-look" % (self.name, i)], capture_output=True, text=True).stdout
                for line in said.split("\n"):
                    if "INVALID" in line and "{" in line and (i, line) not in seen:
                        seen.add((i, line))
                        self.refused.append((i, line))
                        self.say("REFUSED by node %d (%s): %s" % (i, self.kinds[i - 1], line[:400]))
                        for part in ("el", "cl"):
                            log = subprocess.run(["docker", "logs", "--tail", "300", "%s-%d-%s" % (self.name, i, part)], capture_output=True, text=True, errors="replace")
                            with open("%s/refused-%d-%d-%s.txt" % (self.folder, len(self.refused), i, part), "w") as f:
                                f.write(log.stdout + log.stderr)
            if shutil.disk_usage(self.folder).free < 80 * 2**30:
                self.wrong = "less than 80 GB of the disk are free"
            time.sleep(8)

    def times(self):
        """Median times of `newPayload` of the other client, minute by minute"""
        try:
            with open(self.a.watch, errors="replace") as f:
                return [int(it[1]) for it in (re.match(r"\d\d:\d\d:\d\d head .*newPayload: \d+, (\d+) ms", line) for line in f) if it]
        except OSError:
            return []

    def beside(self):
        """Stops this network if the other client on the machine suffers from it"""
        if not self.a.watch:
            return
        before = self.times()[-180:]
        usual = self.a.usual or statistics.median(before)
        self.say("the other client's newPayload took %g ms before" % usual)
        begun = len(self.times())
        while not self.is_over:
            time.sleep(600)
            all = self.times()
            # Shorter than before if somebody started that client and its log again
            begun = begun if len(all) >= begun else 0
            since = all[begun:]
            if len(since) < 30:
                self.say("    the other client's newPayload: only %d minutes are known, so nothing is checked" % len(since))
            else:
                now = statistics.median(since[-30:])
                self.say("    the other client's newPayload: %g ms in the last 30 minutes, %g before, %g since the start" % (now, usual, statistics.median(since)))
                if now > usual * 4 / 3 + 1:
                    self.wrong = "the other client's newPayload takes %g ms instead of %g" % (now, usual)

    def size(self):
        """How much disk each execution client uses, every ten minutes"""
        while not self.is_over:
            line = []
            for i in range(1, self.count + 1):
                said = subprocess.run(["du", "-sm", "%s/%d/el" % (self.folder, i)], capture_output=True, text=True).stdout.split()
                if said:
                    self.disk[i].append((round(time.time() - self.begun), int(said[0])))
                    line.append("%d: %s MB" % (i, said[0]))
            self.say("    disk of the execution clients: " + ", ".join(line))
            for _ in range(600):
                if self.is_over:
                    return
                time.sleep(1)

    # What happens

    def at(self, part):
        """Waits for this part of all the time"""
        self.wait(self.began + part * 3600 * self.a.hours - time.time())

    def during(self, nodes, what, event):
        """Does it, waits for all to agree, and remembers when these nodes couldn't be expected to make blocks"""
        begun = time.time()
        self.events[what] += 1
        event()
        self.settle(what)
        self.excused.append((begun, time.time(), set(nodes)))

    def restart(self, i):
        self.say("the client of node %d is stopped and started again" % i)
        begun = time.time()
        self.net("stop", i, "el")
        gone = time.time()
        self.net("go", i, "el")
        while not self.head(i):
            time.sleep(0.05)
        self.say("  stopped after %.1f s, and answers %.1f s after its start" % (gone - begun, time.time() - gone))

    def off(self, i, seconds):
        self.say("node %d is off for %.0f minutes" % (i, seconds / 60))
        for part in ("vc", "cl", "el"):
            self.net("stop", i, part)
        half = time.time() + seconds / 2
        self.wait(seconds / 2)
        others = [k for k in range(1, 4) if k != i]
        self.say("the client of node %d is killed, while node %d is off" % (others[0], i))
        self.net("kill", others[0], "el")
        self.net("go", others[0], "el")
        self.excused.append((half, half + 60, {others[0]}))
        self.wait(half + seconds / 2 - time.time())
        for part in ("el", "cl", "vc"):
            self.net("go", i, part)
        self.say("node %d is back" % i)

    def halves(self, some, epochs, killed=0):
        self.say("nodes %s are cut off from the others for %g epochs" % (some, epochs))
        self.net("split", *some)
        self.wait(epochs * 16 * self.slot)
        if killed:
            self.say("the client of node %d is killed meanwhile" % killed)
            self.kill(killed, 1, "el")
        self.wait(epochs * 16 * self.slot)
        self.say("  heads apart: %s" % [h and (h[0], h[1][:10], h[2]) for h in map(self.head, range(1, self.count + 1))])
        self.net("join")

    def play(self):
        every = range(1, self.count + 1)
        epoch = 32 * self.slot
        self.settle("the begin")
        self.at(0.08)
        self.during([1], "a usual stop", lambda: self.restart(1))
        self.at(0.12)
        self.during([2], "a kill", lambda: self.kill(2, 1, "el"))
        self.at(0.17)
        self.during([2], "one off for long", lambda: self.off(2, 3600 * self.a.hours / 6))
        self.at(0.39)
        self.during([3], "one begins anew", lambda: self.anew(3, True, True))
        self.at(0.46)
        self.during(every, "two halves", lambda: self.halves([1, 4, 6], 3))
        self.at(0.54)
        for i in (4, 5, 6):
            self.during([i], "a kill of another maker's", lambda: self.kill(i, 2, "el"))
            self.wait(epoch)
        self.at(0.62)
        for i in (4, 5, 6):
            self.during([i], "a usual stop of another maker's", lambda: self.restart(i))
            self.wait(epoch)
        self.at(0.67)
        self.during([1], "both killed", lambda: self.kill(1, 15, "cl", "el"))
        self.at(0.75)
        self.during(every, "two halves", lambda: self.halves([1, 2, 3], 3, killed=1))
        self.at(0.83)
        for i in (1, 2, 3):
            self.during([i], "a usual stop", lambda: self.restart(i))
        for turn in range(10):
            i = 1 + turn % 3
            self.during([i], "a kill", lambda: self.kill(i, 0.5, "el"))
        self.at(0.88)
        self.during([1], "one begins anew", lambda: self.anew(1, True, True))
        self.at(1)
        print(self.net("status"), flush=True)

    # What came out

    def missed(self):
        """For each node: its slots, how many of them have no block, and how many of those were its own fault"""
        node = 4
        port, last = self.port(node), self.head(node)[0]
        of = {round((int(ask(port, "eth_getBlockByNumber", hex(n), False)["timestamp"], 16) - self.begin) / self.slot) for n in range(1, last + 1)}
        out = {i: [0, 0, 0] for i in range(1, self.count + 1)}
        lost = []
        for epoch in self.proposers.values():
            for slot, who in epoch.items():
                if 0 < slot <= max(of):
                    out[who][0] += 1
                    if slot not in of:
                        moment = self.begin + slot * self.slot
                        # A node that is behind may also leave the block of the one before it out, so the slot after an event counts to it.
                        excused = any(a - self.slot <= moment <= b + self.slot and who in nodes for a, b, nodes in self.excused)
                        out[who][1 if excused else 2] += 1
                        if not excused:
                            lost.append((slot, who))
        self.say("slots without a block that nothing explains (slot, node): %s" % sorted(lost)[:200])
        return out

    def report(self):
        super_missed, self.missed = self.missed, lambda: {}
        super().report()
        self.missed = super_missed
        for i, (all, excused, own) in self.missed().items():
            self.say("node %d (%s): %d slots, %d without a block while something was done to it, %d at other times" % (i, self.kinds[i - 1], all, excused, own))
        for i, all in sorted(self.disk.items()):
            self.say("node %d (%s): disk in MB, by minutes since the begin: %s" % (i, self.kinds[i - 1], ", ".join("%d: %d" % (t / 60, mb) for t, mb in all[:: max(1, len(all) // 24)])))
        self.say("answers INVALID: %d %s" % (len(self.refused), dict(collections.Counter(self.kinds[i - 1] for i, _ in self.refused))))

    def brief(self, i, other, start):
        """What clients of different makers have to say alike: the parts that the specifications name"""
        mine, right = self.port(i), self.port(other)
        last = min(self.head(i)[0], self.head(other)[0])
        counts, wrong, first = collections.Counter(), collections.Counter(), {}

        def same(what, key, *call):
            x, y = (key(ask(port, *call)) for port in (mine, right))
            counts[what] += 1
            if x != y:
                wrong[what] += 1
                first.setdefault(what, "%s: %s against %s" % (call, str(x)[:300], str(y)[:300]))

        accounts = set()
        logs = lambda all: [(x["address"], x["topics"], x["data"], x["transactionHash"], int(x["logIndex"], 16)) for x in all]
        for n in range(1, last + 1):
            same("blocks", lambda x: x and (x["hash"], x["stateRoot"]), "eth_getBlockByNumber", hex(n), False)
            if n >= start:
                same("receipts", lambda all: all and [(r["transactionHash"], r["status"], int(r["gasUsed"], 16), int(r["cumulativeGasUsed"], 16), r["contractAddress"], logs(r["logs"])) for r in all],
                     "eth_getBlockReceipts", hex(n))
                same("logs", logs, "eth_getLogs", {"fromBlock": hex(n), "toBlock": hex(n)})
                accounts.update(x for t in ask(right, "eth_getBlockByNumber", hex(n), True)["transactions"] for x in (t["from"], t["to"]) if x)
        for x in random.Random(7).sample(sorted(accounts), min(300, len(accounts))):
            n = hex(min(self.head(i)[0], self.head(other)[0]) - 5)
            for what in ("eth_getBalance", "eth_getTransactionCount", "eth_getCode"):
                same("accounts", lambda y: y, what, x, n)
            for slot in ("0x0", "0x1", "0x2"):
                same("slots", lambda y: y, "eth_getStorageAt", x, slot, n)
        self.say("node %d (%s) against node %d (%s), blocks 1 to %d, with receipts from %d: %s, different: %s" % (
            i, self.kinds[i - 1], other, self.kinds[other - 1], last, start, dict(counts), dict(wrong) or "nothing"))
        for what, text in first.items():
            self.say("  %s: %s" % (what, text))
        return not wrong


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("folder", type=os.path.abspath)
    p.add_argument("setup")
    p.add_argument("--hours", type=float, default=12)
    p.add_argument("--load", type=float, default=1)
    p.add_argument("--on")
    p.add_argument("--watch")
    p.add_argument("--usual", type=float, metavar="MS", help="what `newPayload` of the other client took before, if this isn't the first run beside it")
    p.add_argument("--compare-last", type=int, default=1500)
    a = p.parse_args()
    run = Run(a)
    run.look()
    run.spam()
    for i in range(1, run.count + 1):
        threading.Thread(target=run.watch, args=(i,), daemon=True).start()
    for what in (run.weigh, run.size, run.guard, run.beside, run.ask_who_proposes):
        threading.Thread(target=what, daemon=True).start()
    is_good = True
    try:
        run.play()
        subprocess.run(["docker", "stop", run.name + "-spamoor"], capture_output=True)
        run.finish()
    except (long_run.Apart, Stopped) as why:
        is_good = False
        run.say("STOPPED:", type(why).__name__, why)
        subprocess.run(["docker", "stop", run.name + "-spamoor"], capture_output=True)
        for sender in run.senders.values():
            sender.terminate()
        print(run.net("status"), flush=True)
    run.report()
    if run.wrong:
        for i in range(1, run.count + 1):
            for part in ("vc", "cl", "el"):
                run.net("stop", i, part)
        print("everything is stopped, and all folders are still there")
        sys.exit(3)
    if is_good:
        last = run.head(4)[0]
        start = max(1, last - a.compare_last)
        for i in range(1, run.count + 1):
            is_good = (i == 4 or run.brief(i, 4, start)) and is_good
        for i in (1, 2, 3):
            done = subprocess.run([sys.executable, HERE + "/traffic.py", "compare", "http://127.0.0.1:%d" % run.port(i), "http://127.0.0.1:%d" % run.port(4), "--from", str(start), "--states", "200"])
            is_good = is_good and done.returncode == 0
    sys.exit(not is_good or bool(run.refused))


if __name__ == "__main__":
    main()
