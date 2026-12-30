#!/usr/bin/env python3
"""ethblood beside Lighthouse as a plain node of a network that runs already: no validator and no keys. With limits, a guard and a watcher.

    tools/join.py make FOLDER --network hoodi --ethblood PROGRAM --public ADDRESS     # a public network, from networks/NAME
    tools/join.py make FOLDER --private NETFOLDER --ethblood PROGRAM --checkpoints URL,URL [--peers ENODE,..] [--bootnodes NODE,..]
    tools/join.py start FOLDER [el | cl] [--go-public] [--hours N]
    tools/join.py watch FOLDER [--other URL] [--seconds 3600] [--every 60] [--compare-every 600] [--strangers]
    tools/join.py compare FOLDER --other URL [--blocks 40] [--strangers]
    tools/join.py stop | kill FOLDER [el | cl]
    tools/join.py examine FOLDER                # after `stop el`: reads all of the state and makes its tries anew
    tools/join.py status | remove FOLDER        # `remove` leaves the folder as it is

`make` only writes files. For a public network, `start` does nothing without --go-public, so that nobody connects to one by mistake. A
private network is one of tools/network.py in NETFOLDER, and the node joins that one's network of containers.

Everything runs in containers of Docker, whose names begin with --name. Limits, all of them options of `make`:
- Memory: --memory-el and --memory-cl, 6 and 9 GB, and 0.5 GB for two small helpers. A GB is 10^9 bytes, so all of it is 15.5 GB. More is never taken: the system ends a client that wants it.
- Disk: each client has a guard in its own container, which looks at the disk every 5 seconds and at the folder every 20. It stops the client in good order when less than
  --keep-free GB (150) of the disk are left, or when the folder has more than --most-disk GB (250). The guard of the other client then stops
  that one too. If a guard can't read these numbers, it stops the client as well. `start` refuses until there is room again.
- Time: with --hours N, `start` sets an end by the clock, at which the guards stop both clients. It holds for later starts too, until
  another --hours. Nothing starts by itself: after a restart of the machine both clients stay off.
- Ports: JSON-RPC (--port), the API of Lighthouse (--port + 1) and nothing else are open on this machine, both at 127.0.0.1 only. The Engine
  API is at 127.0.0.1 inside of the containers. --open also opens the two ports for other nodes. Without it, both clients call others but
  can't be called, which is enough to follow a chain.

Before Lighthouse begins with an empty folder, the first two of the checkpoint servers have to name the same final block. No other one is asked. With `--witness URL`, a JSON-RPC node of
somebody else confirms the final block of the first server instead.

`watch` writes a line every minute, and one of JSON to watch.jsonl: the head and its hash against --other, blocks called invalid, connected nodes,
memory, disk, and how long the consensus client waited for answers (tools/engine-calls.py). Every --compare-every seconds it compares accounts
and slots with --other, as `compare` does: those that random blocks since the first one that is here touched, all after the same block near the head,
with proofs if the other client gives any. At the end it says all of it in short. What ethblood says about its phases goes to events.log with
its time, and whatever looks wrong goes to alerts.log.

--strangers is for an --other that belongs to somebody else, as a public server: it is asked for its head every 5 minutes at most, and for 25
accounts every half hour, 5 at a time with a pause between them. If it says no because of its limits, it isn't asked again.
"""
import argparse
import collections
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from network import IMAGES, RELAY, docker, me  # noqa: E402

GB = 10**9
# What each of the two helpers may have. Docker counts its "m" and "g" in powers of two, so every limit is given in bytes.
HELPER = GB // 4


def memory(most):
    return ["--memory", str(most), "--memory-swap", str(most)]


# Starts a client, and stops it when the disk gets short or its time is over. Bytes that have to stay free, bytes that the folder may have, seconds
# between two looks, and the time of the end in seconds since 1970, or 0
GUARD = r"""
free=$1 most=$2 every=$3 until=$4; shift 4
note=/all/stopped-by-guard
"$@" &
child=$!
trap 'kill -TERM $child 2>/dev/null' TERM INT
turn=0 why= since=0
while kill -0 $child 2>/dev/null; do
    if [ -z "$why" ]; then
        left=$(df -B1 --output=avail /all 2>/dev/null | tail -1 | tr -d ' ')
        [ "${left:-0}" -ge "$free" ] 2>/dev/null || why="${left:-an unknown number of} bytes of the disk are left, and $free have to stay free"
        if [ -z "$why" ] && [ $((turn % 4)) = 0 ]; then
            used=$(du -sB1 /all 2>/dev/null | cut -f1)
            [ "${used:-$((most + 1))}" -le "$most" ] 2>/dev/null || why="the folder has ${used:-an unknown number of} bytes, and may have $most"
        fi
        [ -n "$why" ] || [ "$until" = 0 ] || [ "$(date +%s)" -lt "$until" ] || why="its time is over"
        [ -n "$why" ] || [ ! -e "$note" ] || why="the guard of the other client has stopped that one"
        if [ -n "$why" ]; then
            echo "GUARD: $why. Stopping." >&2
            [ -e "$note" ] || echo "$(date -u +%FT%TZ) $why" > "$note"
            kill -TERM $child
            since=$SECONDS
        fi
    elif [ $((SECONDS - since)) -gt 90 ]; then
        kill -KILL $child
    fi
    sleep "$every" & wait -n $child $!
    turn=$((turn + 1))
done
wait $child
code=$?
[ -z "$why" ] || code=77
exit $code
"""


def ask(url, *calls, timeout=20):
    """The answers to several requests at once, each a pair of a result and an error"""
    out = []
    # Public servers take only small batches.
    for at in range(0, len(calls), 20):
        body = [{"jsonrpc": "2.0", "id": i, "method": c[0], "params": list(c[1:])} for i, c in enumerate(calls[at:at + 20])]
        q = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "join/1"})
        with urllib.request.urlopen(q, timeout=timeout) as answer:
            got = json.load(answer)
        if isinstance(got, dict):
            raise OSError(str(got)[:200])
        got = {g.get("id"): g for g in got}
        out += [(got.get(i, {}).get("result"), got.get(i, {}).get("error")) for i in range(len(body))]
    return out


class Limited(OSError):
    """The other node doesn't want to be asked so much."""


class Stranger:
    """A server of somebody else, which gets few questions, and none after it has said that there were too many"""
    def __init__(self, url):
        self.url, self.is_over, self.count = url, False, 0

    def ask(self, *calls):
        out = []
        for at in range(0, len(calls), 5):
            if self.is_over:
                raise Limited("not asked any more")
            if at:
                time.sleep(2)
            self.count += len(calls[at:at + 5])
            try:
                got = ask(self.url, *calls[at:at + 5])
            except urllib.error.HTTPError as why:
                self.is_over = why.code in (401, 402, 403, 418, 429)
                raise
            if any(e and (e.get("code") in (-32005, 429) or re.search(r"rate|too many|exceed.*limit|quota", str(e.get("message")), re.I)) for _, e in got):
                self.is_over = True
                raise Limited("it says that there were too many questions")
            out += got
        return out


def put(node, *calls):
    """Asks a node by its address, or a stranger"""
    return node.ask(*calls) if isinstance(node, Stranger) else ask(node, *calls)


def one(url, *call):
    result, error = put(url, call)[0]
    if error:
        raise OSError("%s: %s" % (call[0], str(error)[:200]))
    return result


def fetch(url, timeout=20):
    q = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "join/1"})
    with urllib.request.urlopen(q, timeout=timeout) as answer:
        return json.load(answer)


def number(text):
    return int(text, 16)


def make(a):
    folder = os.path.abspath(a.folder)
    if bool(a.network) == bool(a.private):
        sys.exit("either --network or --private")
    if os.path.exists(folder + "/join.json"):
        sys.exit("there is one already in " + folder)
    s = {"name": a.name, "port": a.port, "p2p": a.p2p, "is_open": a.open, "memory_el": a.memory_el, "memory_cl": a.memory_cl, "cores_el": a.cores_el,
         "cores_cl": a.cores_cl, "keep_free": int(a.keep_free * GB), "most_disk": int(a.most_disk * GB), "guard_every": a.guard_every, "more": a.more or [], "address": a.public or ""}
    listed = lambda x: [y for y in (x or "").split(",") if y]
    if a.network:
        where = os.path.join(HERE, "..", "networks", a.network)
        with open(where + "/network.json") as f:
            it = json.load(f)
        if not a.public:
            sys.exit("a public network needs --public ADDRESS. Without it ethblood would also call nodes at private addresses, which belong to somebody else here")
        s.update(consensus=["--network", it["consensus"]], is_public=True, docker_network="", slot=it["seconds_per_slot"], first_block=it["first_block"],
                 checkpoints=listed(a.checkpoints) or it["checkpoints"], bootnodes=listed(a.bootnodes) or it["first_nodes"], peers=listed(a.peers), witness=a.witness)
        genesis = where + "/genesis.json"
    else:
        with open(a.private + "/net.json") as f:
            it = json.load(f)
        s.update(consensus=["--testnet-dir", "/all/testnet"], is_public=False, docker_network=name_in(it) + "-net", slot=it["slot_ms"] / 1000, first_block="",
                 checkpoints=listed(a.checkpoints), bootnodes=listed(a.bootnodes), peers=listed(a.peers), witness=a.witness)
        genesis = a.private + "/genesis/metadata/genesis.json"
    os.makedirs(folder + "/el", exist_ok=True)
    os.makedirs(folder + "/cl", exist_ok=True)
    shutil.copy(genesis, folder + "/genesis.json")
    if a.private:
        shutil.copytree(a.private + "/genesis/metadata", folder + "/testnet")
    shutil.copy(a.ethblood, folder + "/ethblood")
    with open(folder + "/jwt.hex", "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        f.write("0x" + secrets.token_hex(32))
    with open(folder + "/join.json", "w") as f:
        json.dump(s, f, indent=2)
    print("made. Nothing runs yet, and nothing was sent anywhere.")


def name_in(net):
    from network import name_of

    return name_of(net.get("second", False))


class Node:
    def __init__(self, folder):
        self.folder, self.witness, self.until = os.path.abspath(folder), "", 0
        with open(self.folder + "/join.json") as f:
            self.__dict__.update(json.load(f))
        self.rpc, self.api = "http://127.0.0.1:%d" % self.port, "http://127.0.0.1:%d" % (self.port + 1)

    def full(self, part):
        return "%s-%s" % (self.name, part)

    def state(self, part):
        """Whether a container runs, how it ended, and whether the system ended it for its memory"""
        out = docker("inspect", "-f", "{{.State.Running}} {{.State.ExitCode}} {{.State.OOMKilled}} {{.Id}}", self.full(part), check=False).split()
        return {"runs": out[0] == "true", "code": int(out[1]), "oom": out[2] == "true", "id": out[3]} if len(out) == 4 else None

    def room(self):
        disk = os.statvfs(self.folder)
        used = subprocess.run(["du", "-sB1", self.folder], capture_output=True, text=True).stdout.split()
        return disk.f_bavail * disk.f_frsize, int(used[0])

    def box(self):
        """What both clients share: one network of their own, in which 127.0.0.1 is the same for both"""
        it = self.state("box")
        if it and it["runs"]:
            return
        if it:
            docker("start", self.full("box"))
            return
        net = self.docker_network
        if not net:
            net = self.full("net")
            if not docker("network", "ls", "-q", "-f", "name=^%s$" % net):
                docker("network", "create", net)
        ports = ["-p", "127.0.0.1:%d:18545" % self.port, "-p", "127.0.0.1:%d:15052" % (self.port + 1)]
        if self.is_open:
            for port in (self.p2p, self.p2p + 1, self.p2p + 2):
                ports += ["-p", "%d:%d/tcp" % (port, port), "-p", "%d:%d/udp" % (port, port)]
        relay = RELAY.replace("(8545, 8551)", "(8545, 5052)")
        assert relay != RELAY
        docker("run", "-d", "--name", self.full("box"), "--network", net, "--cpus", "0.5", *memory(HELPER), "--user", me(), "--log-opt", "max-size=5m",
               *ports, IMAGES["box"], "python3", "-c", relay)

    def ip(self):
        return docker("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", self.full("box"))

    def checkpoint(self):
        """The server for the first state, once another one has named the same final block. Only these two are asked."""
        if self.witness:
            return self.checkpoint_with_witness()
        two = [url.rstrip("/") for url in self.checkpoints[:2]]
        if len(two) < 2:
            sys.exit("two checkpoint servers are needed, so that one alone can't lead this node astray")
        # Every 6.4 minutes there is a new final block, and one server hears of it before the other.
        for turn in range(10):
            try:
                roots = [fetch(url + "/eth/v1/beacon/blocks/finalized/root")["data"]["root"] for url in two]
            except (OSError, ValueError, KeyError) as why:
                sys.exit("a checkpoint server gives no answer (%s), so there is no safe start. Others can be named in join.json" % why)
            if roots[0] == roots[1]:
                print("the final block is %s, as two servers say" % roots[0])
                return two[0]
            time.sleep(60 if self.is_public else self.slot)
        sys.exit("%s and %s name different final blocks: %s and %s. So neither is taken." % (*two, *roots))

    def checkpoint_with_witness(self):
        """The same with one checkpoint server and a JSON-RPC node of somebody else: a block names the root of the consensus block before it, so
        one of the blocks around that node's final one, or before it, has to name the root that the server gives."""
        url, other = self.checkpoints[0].rstrip("/"), Stranger(self.witness)
        for turn in range(5):
            try:
                root = fetch(url + "/eth/v1/beacon/blocks/finalized/root")["data"]["root"].lower().removeprefix("0x")
                final = one(other, "eth_getBlockByNumber", "finalized", False)
                at = int(final["number"], 16)
                # The server can be some epochs behind the other node, and the blocks before that one's final one are as final.
                places = [at + i for i in range(5)] + [at - i for i in range(1, 4 * 32 + 1)]
                for k in range(0, len(places), 5):
                    time.sleep(2)
                    for it, _ in put(other, *[("eth_getBlockByNumber", hex(n), False) for n in places[k:k + 5]]):
                        if it and it["parentBeaconBlockRoot"].lower() == "0x" + root:
                            print("the final block is 0x%s, as the server says and as block %d of the other node says" % (root, int(it["number"], 16)))
                            return url
            except (OSError, ValueError, KeyError, TypeError) as why:
                sys.exit("no answer about the final block (%s), so there is no safe start" % why)
            time.sleep(90 if self.is_public else self.slot)
        sys.exit("the other node has no block that names the final block 0x%s of %s. So it isn't taken." % (root, url))

    def command(self, part):
        if part == "el":
            return ["/all/ethblood", "--genesis", "/all/genesis.json", "--folder", "/all/el/data", "--jwt-secret", "/all/jwt.hex", "--listen", "0.0.0.0:%d" % self.p2p,
                    "--public", self.address or self.ip(), *(["--bootnodes", ",".join(self.bootnodes)] if self.bootnodes else ["--discovery", "off"]),
                    *(["--peers", ",".join(self.peers)] if self.peers else []), *self.more]
        own = ["--enable-private-discovery", "--ignore-ws-check", "--disable-peer-scoring", "--disable-packet-filter", "--enr-address=" + self.ip()] if not self.is_public else []
        if not self.is_public:
            found = []
            for url in self.checkpoints:
                try:
                    found.append(fetch(url + "/eth/v1/node/identity")["data"]["enr"])
                except OSError:
                    pass
            own += ["--boot-nodes=" + ",".join(found)] if found else []
        # With what it has already it goes on by itself, and the server isn't asked again.
        begin = [] if os.path.exists(self.folder + "/cl/data/beacon") else ["--checkpoint-sync-url=" + self.checkpoint()]
        return ["lighthouse", "beacon_node", "--debug-level=info", "--datadir=/all/cl/data", *self.consensus, "--listen-address=0.0.0.0", "--port=%d" % (self.p2p + 1),
                "--quic-port=%d" % (self.p2p + 2), "--http", "--http-address=127.0.0.1", "--http-port=5052", "--execution-endpoint=http://127.0.0.1:8551", "--execution-jwt=/all/jwt.hex",
                "--disable-upnp", "--private", *own, *begin]

    def start(self, part):
        it = self.state(part)
        if it and it["runs"]:
            return
        limits = {"el": (self.cores_el, self.memory_el), "cl": (self.cores_cl, self.memory_cl)}[part]
        command = self.command(part)
        if it:
            self.keep_log(part)
            docker("rm", self.full(part))
        docker("run", "-d", "--name", self.full(part), "--network", "container:" + self.full("box"), "--user", me(), "--cpus", "%g" % limits[0], *memory(int(limits[1] * GB)),
               "--cpu-shares", "256", "--stop-timeout", "150", "-e", "HOME=/all/" + part, "-v", self.folder + ":/all", "--log-opt", "max-size=50m",
               "--log-opt", "max-file=3", IMAGES[{"el": "ethblood", "cl": "lighthouse"}[part]], "bash", "-c", GUARD, "guard", str(self.keep_free), str(self.most_disk), str(self.guard_every), str(self.until), *command)

    def keep_log(self, part):
        """A container that goes takes its log with it."""
        with open("%s/%s.log" % (self.folder, part), "ab") as f:
            subprocess.run(["docker", "logs", self.full(part)], stdout=f, stderr=subprocess.STDOUT)

    def listen(self):
        """Hears how long ethblood takes for each answer to Lighthouse"""
        it = self.state("calls")
        if it and it["runs"]:
            return
        if it:
            docker("rm", self.full("calls"))
        docker("run", "-d", "--name", self.full("calls"), "--network", "container:" + self.full("box"), "--cpus", "0.5", *memory(HELPER), "--log-opt", "max-size=20m",
               "-v", HERE + "/engine-calls.py:/calls.py:ro", IMAGES["box"], "python3", "/calls.py")

    def end_after(self, hours):
        """Sets the end by the clock, for those that start from now on."""
        self.until = int(time.time() + 3600 * hours)
        with open(self.folder + "/join.json") as f:
            it = json.load(f)
        it["until"] = self.until
        with open(self.folder + "/join.json.new", "w") as f:
            json.dump(it, f, indent=1)
        os.replace(self.folder + "/join.json.new", self.folder + "/join.json")

    def up(self, parts, may_go_public):
        if self.is_public and not may_go_public:
            sys.exit("this would connect to a public network and its nodes. If that is what you want, and may do, say --go-public")
        if self.until and self.until <= time.time():
            sys.exit("its time was over at %s. --hours gives it more" % time.strftime("%F %T UTC", time.gmtime(self.until)))
        free, used = self.room()
        if free < self.keep_free + 5 * GB or used > self.most_disk:
            sys.exit("%.0f GB are free and %.0f have to stay free. The folder has %.0f GB and may have %.0f. So nothing is started." % (
                free / GB, self.keep_free / GB, used / GB, self.most_disk / GB))
        note = self.folder + "/stopped-by-guard"
        if os.path.exists(note) and not any((self.state(p) or {}).get("runs") for p in ("el", "cl")):
            print("last time the guard stopped it: " + open(note).read().strip())
            os.remove(note)
        self.box()
        for part in parts:
            self.start(part)
        self.listen()

    def down(self, parts, how):
        for part in parts:
            if (self.state(part) or {}).get("runs"):
                docker(how, self.full(part), check=False)

    def remove(self):
        for part in ("cl", "el", "calls", "box"):
            if self.state(part):
                if part in ("cl", "el"):
                    self.down([part], "stop")
                    self.keep_log(part)
                docker("rm", "-f", self.full(part))
        if not self.docker_network:
            docker("network", "rm", self.full("net"), check=False)

    def examine(self):
        if (self.state("el") or {}).get("runs"):
            sys.exit("stop ethblood first")
        done = subprocess.run(["docker", "run", "--rm", "--name", self.full("look"), "--network", "none", "--user", me(), "--cpus", "%g" % self.cores_el, *memory(int(self.memory_el * GB)),
                               "-v", self.folder + ":/all", IMAGES["ethblood"], "/all/ethblood", "--genesis", "/all/genesis.json", "--folder", "/all/el/data", "--jwt-secret", "/all/jwt.hex", "--examine", "on"])
        return done.returncode

    def memory(self, part):
        """What a client has for itself, what it has with the files in memory, and the most of that so far"""
        it = self.state(part)
        if not it or not it["runs"]:
            return None
        at = "/sys/fs/cgroup/system.slice/docker-%s.scope/" % it["id"]
        try:
            own = int(re.search(r"^anon (\d+)", open(at + "memory.stat").read(), re.M)[1])
            return own, int(open(at + "memory.current").read()), int(open(at + "memory.peak").read())
        except OSError:
            return None


def head_of(url):
    b = one(url, "eth_getBlockByNumber", "latest", False)
    return b and (number(b["number"]), b["hash"], number(b["timestamp"]))


def touched(url, blocks, dice):
    """Accounts that these blocks have to do with, and slots that their transactions read or write when they run once more"""
    places = collections.defaultdict(set)
    for b, _ in ask(url, *[("eth_getBlockByNumber", hex(n), True) for n in blocks]):
        if not b:
            continue
        places[b["miner"]]
        for w in b.get("withdrawals") or []:
            places[w["address"]]
        some = dice.sample(b["transactions"], min(12, len(b["transactions"])))
        for t in some:
            places[t["from"]]
            if t.get("to"):
                places[t["to"]]
        # Without its own limit, a wrong run could take the gas of a whole block, and some seconds.
        for got, _ in ask(url, *[("eth_createAccessList", {"from": t["from"], "to": t["to"], "input": t["input"], "value": t["value"], "gas": t["gas"]}, "latest")
                                 for t in some if t.get("to") and len(t["input"]) > 2]) if some else []:
            for entry in (got or {}).get("accessList", []):
                places[entry["address"]].update(entry["storageKeys"][:30])
        receipts, _ = ask(url, ("eth_getBlockReceipts", hex(b_number(b))))[0]
        for r in receipts or []:
            if r.get("contractAddress"):
                places[r["contractAddress"]]
            for log in r["logs"][:5]:
                places[log["address"]]
    return places


def b_number(b):
    return number(b["number"])


def compare(ours, other, count, dice, most=400, slots=30):
    """Compares accounts and slots after one block. Gives how many were the same, and what wasn't."""
    out = collections.Counter()
    faults = []
    (a, _, _), (b, _, _) = head_of(ours), head_of(other)
    at = min(a, b) - 2
    first, second = one(ours, "eth_getBlockByNumber", hex(at), False), one(other, "eth_getBlockByNumber", hex(at), False)
    if not first or not second or first["hash"] != second["hash"]:
        return {"at": at, "same": {}, "faults": ["block %d is %s here and %s there" % (at, first and first["hash"], second and second["hash"])]}
    # The oldest block that is here
    low, high = 0, at
    while low < high:
        middle = (low + high) // 2
        # A block that was left out gives an error, and one that hasn't come yet gives nothing.
        found, _ = ask(ours, ("eth_getBlockByNumber", hex(middle), False))[0]
        low, high = (low, middle) if found else (middle + 1, high)
    places = touched(ours, [dice.randint(low, at) for _ in range(count)], dice)
    chosen = dice.sample(sorted(places), min(most, len(places)))
    calls = [("eth_getProof", p, dice.sample(sorted(places[p]), min(slots, len(places[p]))), hex(at)) for p in chosen]
    mine = ask(ours, *calls)
    # If there is no proof for the first one, there is none for the others.
    theirs = put(other, calls[0]) if calls else []
    theirs += put(other, *calls[1:]) if calls and theirs[0][0] else [(None, None)] * (len(calls) - 1)
    for call, (x, bad), (y, no) in zip(calls, mine, theirs):
        if bad:
            faults.append("no proof here for %s: %s" % (call[1], bad))
        elif no or not y:
            # Many public servers give no proofs.
            singly = [("eth_getBalance", call[1], hex(at)), ("eth_getTransactionCount", call[1], hex(at)), ("eth_getCode", call[1], hex(at))] + [
                ("eth_getStorageAt", call[1], k, hex(at)) for k in call[2]]
            for what, (p, _), (q, error) in zip(singly, ask(ours, *singly), put(other, *singly)):
                kind = "slots" if what[0] == "eth_getStorageAt" else "values of accounts"
                if error:
                    out["not answered there"] += 1
                elif p == q:
                    out[kind] += 1
                else:
                    faults.append("%s: %s here and %s there" % (what, str(p)[:80], str(q)[:80]))
        else:
            for k in ("balance", "nonce", "codeHash", "storageHash"):
                if number(x[k]) != number(y[k]):
                    faults.append("%s of %s after %d: %s here and %s there" % (k, call[1], at, x[k], y[k]))
            out["accounts with the root of all their slots"] += 1
            for p, q in zip(x["storageProof"], y["storageProof"]):
                if number(p["value"]) != number(q["value"]) or p["proof"] != q["proof"]:
                    faults.append("slot %s of %s after %d: %s here and %s there" % (p["key"], call[1], at, p["value"], q["value"]))
                out["slots with proofs"] += 1
    return {"at": at, "from": low, "same": dict(out), "faults": faults}


BAD = re.compile(r"is invalid|isn't checked|can't be added|is wrong|has a fault|GUARD|the head can't|so all of it goes|broke the rules|other nodes has ended|panic|ERRO|CRIT")


class Watch:
    def __init__(self, node, a):
        self.node, self.a, self.dice = node, a, random.Random(a.seed)
        self.since, self.rows, self.words = int(time.time()), [], collections.Counter()
        self.compared, self.faults, self.compared_at, self.is_over = collections.Counter(), [], 0, False
        self.asked, self.calls = collections.defaultdict(list), collections.Counter()
        self.other = Stranger(a.other) if a.other and a.strangers else a.other
        self.other_at, self.other_every = 0, 300 if a.strangers else 0
        if a.strangers:
            a.compare_every, a.blocks = max(a.compare_every, 1800), min(a.blocks, 6)

    def read_logs(self):
        """What the clients and the listener have written since the last look"""
        now, news = int(time.time()), []
        for part in ("el", "cl", "calls"):
            done = subprocess.run(["docker", "logs", "--timestamps", "--since", str(self.since), "--until", str(now), self.node.full(part)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
            for line in done.stdout.splitlines():
                stamp, _, line = line.partition(" ")
                if part == "el":
                    with open(self.node.folder + "/events.log", "a") as f:
                        f.write("%s %s\n" % (stamp[:19], line))
                if part == "calls":
                    for method, n, middle, most in re.findall(r"(\w+):(\d+)/(\d+)/(\d+)", line):
                        if method.startswith("newPayload"):
                            self.asked[now].append((int(n), int(middle), int(most)))
                    status = re.search(r'"status"\s*:\s*"(\w+)"', line)
                    if status:
                        self.calls[status[1]] += 1
                    if status and status[1] == "INVALID" or "error" in line:
                        news.append("engine: " + line[:300])
                        self.alert("engine: " + line)
                elif BAD.search(line):
                    news.append("%s: %s" % (part, line[:300]))
                    if part == "el":
                        self.alert("ethblood: " + line)
                elif part == "el" and re.search(r"whole|old blocks|goes on from|fetching the state|snap/", line):
                    news.append("%s: %s" % (part, line[:200]))
        self.since = now
        # The same words again and again are worth one line.
        out = []
        for line in news:
            key = re.sub(r"0x\w+|\d+", "#", line)
            self.words[key] += 1
            if self.words[key] in (1, 2, 5, 10, 100, 1000) or not BAD.search(line):
                out.append(line)
        return out

    def alert(self, text):
        with open(self.node.folder + "/alerts.log", "a") as f:
            f.write("%s %s\n" % (time.strftime("%FT%T", time.gmtime()), text[:600]))

    def sockets(self):
        """How many connections both clients have or try to have: open, and begun without an answer so far"""
        out = docker("exec", self.node.full("box"), "cat", "/proc/net/tcp", check=False)
        states = [x.split()[3] for x in out.splitlines()[1:] if len(x.split()) > 3 and not x.split()[2].startswith("0100007F")]
        return states.count("01"), states.count("02")

    def look(self):
        row = {"time": int(time.time())}
        try:
            row["head"], row["hash"], stamp = head_of(self.node.rpc)
            row["age"] = row["time"] - stamp
            final, _ = ask(self.node.rpc, ("eth_getBlockByNumber", "finalized", False))[0]
            row["final"] = number(final["number"]) if final else 0
            peers = one(self.node.rpc, "admin_peers")
            row["peers"] = len(peers)
            row["clients"] = dict(collections.Counter(re.split(r"[/ ]", p.get("name") or "?")[0].lower() for p in peers))
        except (OSError, TypeError, KeyError, ValueError) as why:
            row["el"] = "%s: %s" % (type(why).__name__, str(why)[:120])
        try:
            it = fetch(self.node.api + "/eth/v1/node/syncing")["data"]
            row.update(slot=int(it["head_slot"]), behind=int(it["sync_distance"]), optimistic=it.get("is_optimistic"), offline=it.get("el_offline"))
            row["cl_peers"] = int(fetch(self.node.api + "/eth/v1/node/peer_count")["data"]["connected"])
        except (OSError, KeyError, ValueError) as why:
            row["cl"] = "%s: %s" % (type(why).__name__, str(why)[:120])
        row["sockets"] = self.sockets()
        if self.other and "head" in row and time.time() >= self.other_at + self.other_every and not getattr(self.other, "is_over", False):
            self.other_at = time.time()
            try:
                theirs = head_of(self.other)
                row["other"] = theirs[0]
                at = min(row["head"], theirs[0])
                # Around the head two nodes may be on different branches for a moment. That is another thing than a block that differs further back.
                row["branch"] = 0
                for back in (0, 1, 2, 4, 8):
                    x, y = (one(url, "eth_getBlockByNumber", hex(max(at - back, 0)), False) for url in (self.node.rpc, self.other))
                    row["same"] = bool(x and y and x["hash"] == y["hash"])
                    if row["same"]:
                        break
                    row["branch"] = back + 1
                if not row["same"]:
                    self.alert("the blocks up to %d aren't those of the other node: %s and %s" % (at, x and x["hash"], y and y["hash"]))
            except (OSError, TypeError, ValueError) as why:
                row["other_fault"] = str(why)[:120]
        for part in ("el", "cl"):
            row["memory_" + part] = self.node.memory(part)
            it = self.node.state(part)
            row["runs_" + part] = bool(it and it["runs"])
            if it and not it["runs"]:
                row["ended_" + part] = "code %d%s" % (it["code"], ", for its memory" if it["oom"] else "")
                self.alert("%s has ended: %s" % (part, row["ended_" + part]))
        for part in ("el", "cl"):
            used = subprocess.run(["du", "-sB1", self.node.folder + "/" + part], capture_output=True, text=True).stdout.split()
            row["disk_" + part] = int(used[0]) if used else 0
        disk = os.statvfs(self.node.folder)
        row["free"] = disk.f_bavail * disk.f_frsize
        return row

    def say(self, row):
        g = lambda x: "%.1f" % (x / GB)
        line = time.strftime("%H:%M:%S ", time.gmtime(row["time"]))
        line += "head %d, %d s old, final %d, %d nodes" % (row["head"], row["age"], row["final"], row["peers"]) if "peers" in row else "ethblood: " + row.get("el", "?")
        if "other" in row:
            line += " | other %d%s" % (row["other"], " WITH OTHER BLOCKS" if not row["same"] else " on a branch of up to %d" % row["branch"] if row["branch"] else "")
        line += " | other: " + row["other_fault"] if "other_fault" in row else ""
        line += " | consensus: slot %d, %d behind%s%s, %d nodes" % (row["slot"], row["behind"], ", optimistic" if row["optimistic"] else "", ", EL OFFLINE" if row["offline"] else "", row["cl_peers"]) \
            if "cl_peers" in row else " | consensus: " + row.get("cl", "?")
        for part in ("el", "cl"):
            m = row["memory_" + part]
            line += " | %s %s GB of memory (%s with files), %s of disk" % (part, *([g(m[0]), g(m[1])] if m else ["no", "no"]), g(row["disk_" + part]))
            line += ", ENDED: " + row["ended_" + part] if "ended_" + part in row else ""
        line += " | %d connections, %d begun" % tuple(row["sockets"])
        took = [x for v in self.asked.values() for x in v][-1:]
        line += " | %s GB free" % g(row["free"]) + (" | newPayload: %d, %d ms, %d at most" % took[0] if took else "")
        print(line, flush=True)

    def run(self):
        end = time.time() + self.a.seconds
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "is_over", True))
        try:
            while time.time() < end and not self.is_over:
                begun = time.time()
                for line in self.read_logs():
                    print("         " + line, flush=True)
                row = self.look()
                row["took"] = [x for v in self.asked.values() for x in v][-1:]
                self.rows.append(row)
                self.say(row)
                with open(self.node.folder + "/watch.jsonl", "a") as f:
                    f.write(json.dumps(row) + "\n")
                # At the head only, since before that nobody else has the same state
                is_there = "other" in row and row["final"] and abs(row["other"] - row["head"]) < 3 and row["head"] > 3
                if is_there and time.time() > self.compared_at + self.a.compare_every:
                    self.compared_at = time.time()
                    self.weigh()
                while time.time() < min(end, begun + self.a.every) and not self.is_over:
                    time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        return self.report()

    def weigh(self):
        try:
            got = compare(self.node.rpc, self.other, self.a.blocks, self.dice, *((25, 4) if self.a.strangers else ()))
        except (OSError, TypeError, KeyError, ValueError) as why:
            print("         comparison: not done, %s: %s" % (type(why).__name__, str(why)[:200]), flush=True)
            return
        self.compared.update(got["same"])
        self.compared["DIFFERENT"] += len(got["faults"])
        self.faults += got["faults"]
        print("         after block %d, with accounts and slots of random blocks since %d: %s, %d different" % (got["at"], got.get("from", 0), got["same"], len(got["faults"])), flush=True)
        for line in got["faults"][:10]:
            print("         DIFFERENT " + line, flush=True)
            self.alert("DIFFERENT " + line)

    def report(self):
        rows = self.rows
        got = [r for r in rows if "head" in r]
        ages = sorted(r["age"] for r in got if not r.get("optimistic"))
        took = [x for v in self.asked.values() for x in v]
        most = lambda key: max((r[key] for r in rows if r.get(key)), default=0)
        print("\nIn short, from %s to %s UTC, %d looks" % (*(time.strftime("%F %T", time.gmtime(r["time"])) for r in (rows[0], rows[-1])), len(rows)))
        print("  no answer of ethblood %d times, of Lighthouse %d times" % (len(rows) - len(got), sum("cl" in r for r in rows)))
        if ages:
            print("  head: from %d to %d, and while not optimistic %d s old at the median, %d at most" % (got[0]["head"], got[-1]["head"], ages[len(ages) // 2], ages[-1]))
        others = [r for r in got if "same" in r]
        print("  other node: %d looks, %d with the same block, %d on a short branch, %d with other blocks, behind it by %d blocks at most in the last half" % (
            len(others), sum(r["same"] and not r["branch"] for r in others), sum(r["same"] and r["branch"] > 0 for r in others), sum(not r["same"] for r in others), max((r["other"] - r["head"] for r in others[len(others) // 2:]), default=0)))
        print("  answers to the consensus client that weren't VALID: %s" % (dict(self.calls) or "none"))
        if took:
            print("  newPayload: %d calls, medians of a minute from %d to %d ms, %d ms at most" % (sum(x[0] for x in took), min(x[1] for x in took), max(x[1] for x in took), max(x[2] for x in took)))
        for part in ("el", "cl"):
            memory = [r["memory_" + part] for r in rows if r["memory_" + part]]
            if memory:
                print("  %s: own memory %.2f GB at most and %.2f at the end, disk %.1f GB at most" % (part, max(m[0] for m in memory) / GB, memory[-1][0] / GB, most("disk_" + part) / GB))
        print("  connected nodes: %s to %s, and at the end %s" % (min((r["peers"] for r in got if "peers" in r), default="?"), most("peers"), got[-1].get("clients") if got else "?"))
        print("  least room on the disk: %.0f GB" % (min(r["free"] for r in rows) / GB))
        print("  compared: %s" % (dict(self.compared) or "nothing"))
        for line, n in self.words.most_common():
            if BAD.search(line):
                print("  %5d times: %s" % (n, line[:250]))
        is_bad = self.faults or any(not r["same"] for r in others) or self.calls["INVALID"] or any("is invalid" in w or "ERRO" not in w and "is wrong" in w for w in self.words)
        print("  " + ("SOMETHING IS WRONG" if is_bad else "nothing invalid, nothing different"))
        return 1 if is_bad else 0


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("what", choices=["make", "start", "watch", "compare", "stop", "kill", "examine", "status", "remove"])
    p.add_argument("folder")
    p.add_argument("part", nargs="?", choices=["el", "cl"])
    p.add_argument("--network")
    p.add_argument("--private", metavar="NETFOLDER")
    p.add_argument("--ethblood", default="ethblood")
    p.add_argument("--public", metavar="ADDRESS")
    p.add_argument("--checkpoints")
    p.add_argument("--witness", default="", help="a JSON-RPC node of somebody else that confirms the final block in place of a second checkpoint server")
    p.add_argument("--peers")
    p.add_argument("--bootnodes")
    p.add_argument("--name", default="eb-join")
    p.add_argument("--port", type=int, default=26545)
    p.add_argument("--p2p", type=int, default=26303, help="for ethblood. Lighthouse has the next two")
    p.add_argument("--open", action="store_true")
    p.add_argument("--memory-el", type=float, default=6)
    p.add_argument("--memory-cl", type=float, default=9)
    p.add_argument("--cores-el", type=float, default=8)
    p.add_argument("--cores-cl", type=float, default=6)
    p.add_argument("--keep-free", type=float, default=150)
    p.add_argument("--most-disk", type=float, default=250)
    p.add_argument("--guard-every", type=int, default=5)
    p.add_argument("--more", action="append", help="one more option for ethblood, as --more=--sync --more=snap/1")
    p.add_argument("--go-public", action="store_true")
    p.add_argument("--hours", type=float, default=0, help="stops both clients after that time, whatever happens to this machine's terminals")
    p.add_argument("--other", metavar="URL")
    p.add_argument("--strangers", action="store_true", help="--other belongs to somebody else")
    p.add_argument("--seconds", type=int, default=3600)
    p.add_argument("--every", type=int, default=60)
    p.add_argument("--compare-every", type=int, default=600)
    p.add_argument("--blocks", type=int, default=40)
    p.add_argument("--seed", type=int)
    a = p.parse_args()
    if a.what == "make":
        return make(a)
    node = Node(a.folder)
    parts = [a.part] if a.part else ["el", "cl"]
    if a.what == "start":
        if a.hours and node.is_public and not a.go_public:
            sys.exit("--hours needs --go-public here")
        if a.hours and any((node.state(p) or {}).get("runs") for p in ("el", "cl")):
            sys.exit("stop both clients first: one that runs keeps its end")
        if a.hours:
            node.end_after(a.hours)
        node.up(parts, a.go_public)
    elif a.what in ("stop", "kill"):
        # The consensus client first, so that it doesn't miss the other one
        node.down(parts[::-1], a.what)
    elif a.what == "watch":
        return Watch(node, a).run()
    elif a.what == "compare":
        got = compare(node.rpc, Stranger(a.other) if a.strangers else a.other, a.blocks, random.Random(a.seed), *((25, 4) if a.strangers else ()))
        print(json.dumps(got, indent=2))
        return 1 if got["faults"] else 0
    elif a.what == "examine":
        return node.examine()
    elif a.what == "status":
        w = Watch(node, a)
        w.say(w.look())
    else:
        node.remove()


if __name__ == "__main__":
    sys.exit(main())
