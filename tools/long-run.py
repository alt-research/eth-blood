#!/usr/bin/env python3
"""A long run of a network from tools/network.py: traffic for every node, and one after another kills, cuts and a node that begins anew.

    tools/long-run.py FOLDER SETUP [--seconds 7200] [--seed 7] [--minutes-apart 15]

The network of FOLDER runs already. After each event it waits until all nodes have the same chain, and says how long that took. It reads
the head of each node every second, and counts there how often a node left a branch, and how many blocks of it. If the nodes don't agree
after --minutes-apart, it ends, since each further event would only hide the cause. Each minute that nodes are apart, it says who is
connected to whom. At the end it compares all nodes with the last one.

Nothing happens to nodes 3 and up but cuts of the last one. The memory of each execution client is written down every ten minutes, with the
time since it started: one that is killed again and again says nothing about how the memory grows. How long Teku took to make an old state
again is read from its output. A container for each node listens to its Engine API (tools/engine-calls.py), and the report has what it heard:
how long each kind of call took at most, and how often the execution client called a block valid or something else.
SETUP is the file trusted_setup.txt of c-kzg-4844.
"""
import argparse
import collections
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


class Apart(Exception):
    pass


def ask(port, method, *params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    q = urllib.request.Request("http://127.0.0.1:%d" % port, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=10) as answer:
        return json.load(answer).get("result")


class Run:
    def __init__(self, folder, setup, seconds, seed, apart, only_cuts=False):
        self.folder, self.setup, self.most_apart, self.only_cuts = folder, setup, 60 * apart, only_cuts
        self.end, self.begun = time.time() + seconds, time.time()
        self.dice = random.Random(seed)
        with open(folder + "/net.json") as f:
            net = json.load(f)
        self.kinds = [n["el"] + "/" + n["cl"] for n in net["nodes"]]
        self.builders = {i for i, n in enumerate(net["nodes"], 1) if int(n["validators"])}
        self.count, self.begin, self.slot = len(self.kinds), net["begin"], net["slot_ms"] / 1000
        self.name, self.ports = {False: ("ebl", 20000), True: ("ebl-b", 30000)}.get(net.get("second", False), (net.get("second"), 10000))
        self.before = net.get("before", 0)
        # Teku runs its validators itself.
        self.has_validators = net["nodes"][0]["cl"] != "teku" and net["nodes"][0]["validators"] not in (0, "0")
        self.senders, self.events, self.took, self.turns = {}, collections.Counter(), collections.defaultdict(list), [collections.Counter() for _ in self.kinds]
        self.back = [collections.Counter() for _ in self.kinds]
        self.slow, self.longest = [0] * self.count, [0.0] * self.count
        self.is_over, self.more = False, ["--amsterdam"] if net.get("amsterdam") else []
        self.memory, self.proposers = collections.defaultdict(list), {}
        # The validators of a node have numbers in a row.
        self.whose = [i for i, n in enumerate(net["nodes"], 1) for _ in range(int(n["validators"]))]

    def port(self, i):
        return self.ports + 545 + 1000 * i

    def say(self, *words):
        print(time.strftime("%H:%M:%S"), "%6d" % (time.time() - self.begun), *words, flush=True)

    def net(self, what, *more):
        done = subprocess.run([sys.executable, HERE + "/network.py", what, self.folder, *map(str, more)], capture_output=True, text=True)
        if done.returncode:
            self.say("  tools/network.py", what, *more, (done.stdout + done.stderr)[-300:].strip())
        return done.stdout

    def wake(self):
        """Starts each Lighthouse without validators again, once the first slot is here. One that starts before never begins to look for its
        execution client (9.0.0, `client/src/builder.rs`). If that is away for a moment after Gloas, the node stays where it is for good."""
        for i, kind in enumerate(self.kinds, 1):
            if kind.endswith("/lighthouse") and i not in self.builders:
                self.net("kill", i, "cl")
                self.net("go", i, "cl")

    # What the nodes say

    def who(self):
        """Who is connected to whom right now"""
        names = {}
        for i in range(1, self.count + 1):
            it = subprocess.run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", "%s-%d-box" % (self.name, i)], capture_output=True, text=True)
            names[it.stdout.strip()] = i
        out = []
        for i in range(1, self.count + 1):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/eth/v1/node/peers" % (self.ports + 52 + 1000 * i), timeout=5) as answer:
                    all = json.load(answer)["data"]
                places = [(re.search(r"/ip4/([0-9.]+)", it.get("last_seen_p2p_address") or ""), it["state"]) for it in all]
                seen = sorted({names.get(ip[1], ip[1]) for ip, state in places if ip and state == "connected"}, key=str)
                blind = " and %d without an address" % sum(state == "connected" and not ip for ip, state in places) if any(not ip for ip, _ in places) else ""
                it = "consensus %s%s" % (seen, blind)
            except (OSError, ValueError, KeyError) as why:
                it = "consensus client: %s" % type(why).__name__
            try:
                it += ", execution %d" % int(ask(self.port(i), "net_peerCount"), 16)
            except (OSError, ValueError, TypeError) as why:
                it += ", execution client: %s" % type(why).__name__
            try:
                with open("%s/%d/cl/data/beacon/logs/libp2p.log" % (self.folder, i), errors="replace") as f:
                    deaf = f.read().count("too many subscriptions")
                it += ", didn't listen to what others want %d times" % deaf if deaf else ""
            except OSError:
                pass
            if self.kinds[i - 1].endswith("/teku"):
                # It doesn't listen to those below 0.
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/teku/v1/nodes/peer_scores" % (self.ports + 52 + 1000 * i), timeout=5) as answer:
                        bad = [round(float(x["gossip_score"]), 1) for x in json.load(answer)["data"] if float(x["gossip_score"]) < 0]
                    it += ", bad points for others: %s" % bad if bad else ""
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            out.append("%d: %s" % (i, it))
        return "; ".join(out)

    def weigh(self):
        """Writes down how much memory each execution client has every ten minutes."""
        while not self.is_over:
            line = []
            for i in range(1, self.count + 1):
                it = subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}} {{.State.StartedAt}}", "%s-%d-el" % (self.name, i)], capture_output=True, text=True)
                try:
                    pid = it.stdout.split()[0]
                    with open("/proc/%s/status" % pid) as f:
                        own = int(re.search(r"RssAnon:\s+(\d+)", f.read())[1]) // 1024
                    with open("/proc/%s/stat" % pid) as f, open("/proc/uptime") as now:
                        up = float(now.read().split()[0]) - int(f.read().rsplit(")", 1)[1].split()[19]) / os.sysconf("SC_CLK_TCK")
                    self.memory[i].append((round(time.time() - self.begun), round(up), own))
                    line.append("%d: %d MB (up %d min)" % (i, own, up / 60))
                except (OSError, IndexError, TypeError, ValueError):
                    line.append("%d: not there" % i)
            self.say("    memory of the execution clients: " + ", ".join(line))
            for _ in range(600):
                if self.is_over:
                    return
                time.sleep(1)

    def rebuilt(self):
        """How long Teku took to make old states again"""
        out = []
        for i, kind in enumerate(self.kinds, 1):
            if kind.endswith("/teku"):
                said = subprocess.run(["docker", "logs", "%s-%d-cl" % (self.name, i)], capture_output=True, text=True, errors="replace")
                out += ["node %d: %s" % (i, line[:260]) for line in (said.stdout + said.stderr).split("\n") if re.search("[Rr]egenerat|[Rr]ebuil[dt]", line)]
        return out

    def head(self, i):
        try:
            head, last = (ask(self.port(i), "eth_getBlockByNumber", t, False) for t in ("latest", "finalized"))
            return int(head["number"], 16), head["hash"], int(last["number"], 16) if last else 0
        except (OSError, TypeError, ValueError):
            return None

    def agree(self):
        heads = [self.head(i) for i in range(1, self.count + 1)]
        if None in heads:
            return False, heads
        low, high = min(h[0] for h in heads), max(h[0] for h in heads)
        if high - low > 2 or low < 2:
            return False, heads
        try:
            return len({ask(self.port(i), "eth_getBlockByNumber", hex(low - 1), False)["hash"] for i in range(1, self.count + 1)}) == 1, heads
        except (OSError, TypeError, ValueError):
            return False, heads

    def watch(self, i):
        """Counts how often the node leaves a branch, and for how many blocks. What happens between two looks counts as one change."""
        chain, port = {}, self.port(i)

        def get(which):
            begun = time.time()
            block = ask(port, "eth_getBlockByNumber", which, False)
            took = time.time() - begun
            self.longest[i - 1] = max(self.longest[i - 1], took)
            if took > 0.5:
                self.slow[i - 1] += 1
                self.say("    node %d took %.1f s for a block, load %.0f" % (i, took, os.getloadavg()[0]))
            return int(block["number"], 16), block["hash"], block["parentHash"]

        while not self.is_over:
            time.sleep(1)
            try:
                chain = self.follow(i, chain, get)
            except (OSError, TypeError, ValueError):
                pass

    def follow(self, i, chain, get):
        n, name, _ = get("latest")
        new = {}
        while chain.get(n) != name:
            new[n] = name
            # So far down when it begins, begins anew or is far ahead
            if n - 1 < min(chain, default=n) or len(new) > 300:
                return new
            n, name, _ = get(hex(n - 1))
        left = sum(m > n for m in chain)
        if left and new:
            self.turns[i - 1][left] += 1
        elif left:
            self.back[i - 1][left] += 1
        return {**{m: h for m, h in chain.items() if n - 300 < m <= n}, **new}

    def settle(self, what):
        begun, good, notice = time.time(), 0, 60
        while True:
            is_same, heads = self.agree()
            good = good + 1 if is_same else 0
            passed = time.time() - begun
            if good == 3:
                self.took[what].append(round(passed))
                self.say("  all agree after %d s: heads %s, finalized %s" % (passed, [h[0] for h in heads], [h[2] for h in heads]))
                return
            if passed > notice:
                notice += 60
                self.say("  still apart after %d s: %s" % (passed, [h and (h[0], h[1][:10], h[2]) for h in heads]))
                self.say("    connected: " + self.who())
            if passed > self.most_apart:
                raise Apart("%s: %s" % (what, heads))
            self.traffic()
            time.sleep(2)

    def traffic(self):
        for i in range(1, self.count + 1):
            if i not in self.senders or self.senders[i].poll() is not None:
                self.senders[i] = subprocess.Popen(
                    [sys.executable, HERE + "/traffic.py", "send", "http://127.0.0.1:%d" % self.port(i), str(self.before + i * 11 - 10), self.setup, "--seconds", "900", "--pause", "0.4", *self.more],
                    stdout=open("%s/sent-%d.txt" % (self.folder, i), "a"), stderr=subprocess.STDOUT)

    def wait(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.traffic()
            time.sleep(min(5, max(0.1, end - time.time())))

    def look(self):
        """Lets a container listen to the Engine API of each node."""
        for i in range(1, self.count + 1):
            box = "%s-%d" % (self.name, i)
            subprocess.run(["docker", "rm", "-f", box + "-look"], capture_output=True)
            subprocess.run(["docker", "run", "-d", "--name", box + "-look", "--network", "container:%s-box" % box, "--cpus", "0.3", "--memory", "128m", "--log-opt",
                            "max-size=50m", "-v", HERE + "/engine-calls.py:/calls.py:ro", "python:3.14-alpine", "python3", "/calls.py"], capture_output=True, check=True)

    def heard(self, i):
        """What the client of node i answered to its consensus client"""
        name = "%s-%d-look" % (self.name, i)
        subprocess.run(["docker", "stop", name], capture_output=True)
        lines = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stdout.split("\n")
        times, statuses, others = {}, {}, []
        for line in lines:
            if line.startswith("in all "):
                times = {method: "%s calls, half of them within %s, the longest %s" % (n, half, most) for method, n, half, most in re.findall(r"(\w+):(\d+)/(\d+)/(\d+)", line)}
            if re.fullmatch(r" *\d+ \w+ .*", line):
                n, method, status = line.split(None, 2)
                statuses[method + " " + status] = int(n)
            elif "{" in line and "SYNCING" not in line:
                others.append(line)
        return times, statuses, others

    def ask_who_proposes(self):
        """Notes for each slot which node has to propose. Consensus clients forget that once the epoch is final."""
        while not self.is_over:
            epoch = max(0, int((time.time() - self.begin) / self.slot / 32))
            for i in range(1, self.count + 1):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/eth/v1/validator/duties/proposer/%d" % (self.ports + 52 + 1000 * i, epoch), timeout=5) as answer:
                        self.proposers[epoch] = {int(it["slot"]): self.whose[int(it["validator_index"])] for it in json.load(answer)["data"]}
                    break
                except (OSError, ValueError, KeyError):
                    pass
            time.sleep(10)

    def missed(self):
        """For each node: how many slots its validators had, and how many of those have no block in the chain. A node that began with
        the state of others may not have the first blocks, so somebody else is asked then."""
        slots, there = collections.Counter(), collections.Counter()
        node = next(i for i in range(self.count, 0, -1) if ask(self.port(i), "eth_getBlockByNumber", "0x1", False))
        port, last = self.port(node), self.head(node)[0]
        of = {round((int(ask(port, "eth_getBlockByNumber", hex(n), False)["timestamp"], 16) - self.begin) / self.slot) for n in range(1, last + 1)}
        for epoch in self.proposers.values():
            for slot, node in epoch.items():
                if 0 < slot <= max(of):
                    slots[node] += 1
                    there[node] += slot in of
        return {i: (slots[i], slots[i] - there[i]) for i in sorted(slots)}

    # What happens to them

    def cut(self, i, seconds, dies=False):
        dies = dies and not self.only_cuts
        self.say("node %d is cut off for %d s%s" % (i, seconds, ", and its client is killed meanwhile" if dies else ""))
        self.net("split", i)
        self.wait(seconds / 2)
        if dies:
            self.net("kill", i, "el")
            self.wait(3)
            self.net("go", i, "el")
        self.wait(seconds / 2)
        self.say("  heads apart: %s" % [h and (h[0], h[1][:10]) for h in map(self.head, range(1, self.count + 1))])
        self.say("    connected: " + self.who())
        self.net("join")

    def kill(self, i, seconds, *parts):
        if self.only_cuts:
            return self.wait(seconds)
        self.say("%s of node %d killed for %d s" % (" and ".join(parts), i, seconds))
        for part in parts:
            self.net("kill", i, part)
        self.wait(seconds)
        for part in reversed(parts):
            self.net("go", i, part)

    def anew(self, i, has_validators, from_checkpoint):
        """From the first block, the consensus client checks all columns again, which takes longer with each round."""
        if self.only_cuts:
            return
        self.say("node %d begins anew, with %s" % (i, "the final state of another consensus client" if from_checkpoint else "nothing"))
        if has_validators:
            self.net("stop", i, "vc")
        self.net("stop", i, "cl")
        self.net("wipe", i, "el")
        self.net("wipe", i, "cl")
        self.net("go", i, "el")
        self.net("go", i, "cl", *["--checkpoint"] * from_checkpoint)
        self.settle("a node begins anew")
        if has_validators:
            self.net("go", i, "vc")

    def play(self):
        others = [("cut off", lambda: self.cut(1, 60)), ("client killed", lambda: self.kill(1, 5, "el")), ("client killed", lambda: self.kill(2, 20, "el")),
                  ("cut off and killed", lambda: self.cut(1, 60, True)), ("cut off", lambda: self.cut(2, 90)),
                  ("a node begins anew", lambda: self.anew(1, self.has_validators, around > 1)),
                  ("cut off", lambda: self.cut(self.count, 60)), ("both killed", lambda: self.kill(1, 15, "cl", "el")), ("client killed", lambda: self.kill(2, 1, "el")),
                  ("cut off", lambda: self.cut(1, 150)), ("cut off and killed", lambda: self.cut(2, 60, True)), ("both killed", lambda: self.kill(2, 40, "cl", "el"))]
        self.settle("the begin")
        around = 0
        while time.time() < self.end:
            around += 1
            self.say("round %d" % around)
            for what, event in others:
                if time.time() > self.end:
                    break
                self.events[what] += 1
                event()
                self.settle(what)
                self.wait(self.dice.randrange(30, 90))
            print(self.net("status"), flush=True)

    def finish(self):
        for p in self.senders.values():
            p.terminate()
        time.sleep(30)
        self.settle("the end")

    def report(self):
        self.is_over = True
        self.say("events: %s" % dict(self.events))
        for what, times in self.took.items():
            self.say("  %s: all agreed after %s s" % (what, times))
        for i, turns in enumerate(self.turns):
            self.say("node %d (%s): left a branch %d times (blocks left: times) %s, went back without another branch %s, longest answer %.2f s, %d over 0.5 s" % (
                i + 1, self.kinds[i], sum(turns.values()), dict(sorted(turns.items())), dict(sorted(self.back[i].items())), self.longest[i], self.slow[i]))
        for i, all in sorted(self.memory.items()):
            self.say("node %d (%s): memory in MB, by minutes since it started: %s" % (i, self.kinds[i - 1], ", ".join("%d: %d" % (up / 60, own) for _, up, own in all)))
        try:
            self.say("slots without a block: " + ", ".join("node %d: %d of %d" % (i, gone, all) for i, (all, gone) in self.missed().items()))
        except (OSError, TypeError, ValueError, KeyError) as why:
            self.say("slots without a block: not known (%s)" % why)
        for i in range(1, self.count + 1):
            times, statuses, others = self.heard(i)
            self.say("node %d (%s) said %s" % (i, self.kinds[i - 1], statuses))
            for method, them in times.items():
                self.say("    %s, times in ms: %s" % (method, them))
            for line in others[:40]:
                self.say("    " + line[:300])
        found = self.rebuilt()
        self.say("Teku made old states again %d times" % len(found))
        for line in found[:30]:
            self.say("  " + line)


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("folder")
    p.add_argument("setup")
    p.add_argument("--seconds", type=float, default=7200)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--minutes-apart", type=float, default=15)
    p.add_argument("--only-cuts", action="store_true", help="nobody is killed or begins anew, only the time for it passes")
    a = p.parse_args()
    run = Run(a.folder, a.setup, a.seconds, a.seed, a.minutes_apart, a.only_cuts)
    for i in range(1, run.count + 1):
        threading.Thread(target=run.watch, args=(i,), daemon=True).start()
    for what in (run.weigh, run.ask_who_proposes):
        threading.Thread(target=what, daemon=True).start()
    run.look()
    is_good = True
    try:
        run.play()
        run.finish()
    except Apart as e:
        is_good = False
        run.say("STILL APART:", e)
        print(run.net("status"), flush=True)
    run.report()
    if is_good:
        for i in range(1, run.count):
            done = subprocess.run([sys.executable, HERE + "/traffic.py", "compare", "http://127.0.0.1:%d" % run.port(i), "http://127.0.0.1:%d" % run.port(run.count), "--states", "60"])
            is_good = is_good and done.returncode == 0
    sys.exit(not is_good)


if __name__ == "__main__":
    main()
