#!/usr/bin/env python3
"""A small private network of real consensus clients, each with ethblood or another execution client behind it.

    tools/network.py make FOLDER NODE... [--slot-ms 3000] [--ethblood PROGRAM] [--rattle PROGRAM] [--amsterdam EPOCH] [--gas-limit 60000000]
                               [--cores 3] [--early] [--find] [--name NAME] [--own-keys] [--on 16-31] [--memory 4,3] [--el-cores 2]
    tools/network.py start FOLDER [NUMBER...]        # all of a node, or of all nodes
    tools/network.py stop | kill | go FOLDER NUMBER PART [--checkpoint]      # PART is el, cl or vc
    tools/network.py wipe FOLDER NUMBER PART          # stops it and deletes its data
    tools/network.py split FOLDER NUMBER...           # cuts these nodes off from all others, but not from each other
    tools/network.py join FOLDER                      # ends all cuts
    tools/network.py status FOLDER
    tools/network.py remove FOLDER

A NODE is EXECUTION/CONSENSUS/VALIDATORS, such as ethblood/lighthouse/32 or geth/teku/96, or with 0 for a node that only follows. The
execution client is ethblood, geth, nethermind, reth or rattle (eth-rattle's client). Behind that can come how it gets to the head, `blocks` or `snap`, and how
many KB in a second it gets from other nodes at most: ethblood/lighthouse/0/snap/20. Others don't know the address of such a slow node, so it
connects to them, through a relay in its own box. Its consensus client isn't slowed down. The network begins 45 s after `make`, with Osaka and Fulu from its
first block, and two changes of the number of blobs in epochs 1 and 6. With --amsterdam, Amsterdam and Gloas come in that epoch, and the
two changes are there from the first block. With --early it begins with Cancun, as Hoodi did: Prague comes in epoch 1, and Osaka with both
changes in epoch 3. ethblood can't run such blocks, so all nodes have to be Geth, and tools/join.py brings one that begins later. The genesis and the keys come from ethpandaops' tools, and the settings of the clients from
their ethereum-package.

Each consensus client gets up to 3 processor cores. With one, Teku and Lighthouse stay behind for minutes after a cut, since they check the
columns of blobs of all blocks that they have missed, and that looks like a fault of the execution client. `make` says so if the machine
has fewer than all of them may want together.

A consensus client with an empty folder begins with the first block, and checks the columns of all blobs since then. With --checkpoint it
begins with the final state of another node, as most people have it, and its execution client gets the older blocks from other nodes.

With --find, Geth looks for other nodes with discovery v4, only at private addresses, and node 1 is the first one that all ask. Otherwise
each has the names of all others.

It needs Docker. Every container and the network have names that begin with "ebl-", and ports are open on 127.0.0.1 only. The parts of a
node share the network of a small container (`box`), since ethblood listens on 127.0.0.1 only. So each part can be stopped by itself.
Node N has JSON-RPC on port 2N545, the Engine API on 2N551 and the API of its consensus client on 2N052. With --name, the names begin with
that one instead, and the ports with 1.

The keys of the validators and of the accounts with money are the same ones in each such network, and everybody knows them. With --own-keys,
this network gets new ones, which are in its net.json only. --on names the cores of the machine that all containers together may use, and
--memory how many GB each execution client and each consensus client gets, so that a network leaves room for others on the same machine.
"""
import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

IMAGES = {
    "genesis": "ethpandaops/ethereum-genesis-generator:6.2.15",
    "keys": "ethpandaops/eth2-val-tools:latest",
    "box": "python:3.14-alpine",
    "ethblood": "ubuntu:24.04",
    "rattle": "ubuntu:24.04",
    "geth": "ethereum/client-go:v1.17.12",
    "nethermind": "nethermindeth/nethermind:master",
    "reth": "ghcr.io/paradigmxyz/reth:latest",
    "lighthouse": "sigp/lighthouse:v9.0.0",
    "teku": "consensys/teku:26.12.1",
    "lodestar": "chainsafe/lodestar:v2.1.1",
}
MNEMONIC = "sleep moment list remain like wall lake industry canvas wonder ecology elite duck salad naive syrup frame brass utility club odor country obey pudding"
# Cores for a consensus client, see above
CORES = 3
# Accounts with money: those of the private keys 1 to 80, or this many after the first one with --own-keys
RICH = 80

# Lets the machine reach what listens on 127.0.0.1 in the box
RELAY = """
import asyncio
async def pipe(r, w):
    try:
        while data := await r.read(65536):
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
        await asyncio.gather(pipe(r, w2), pipe(r2, w))
    return serve
async def main():
    for port in (8545, 8551):
        await asyncio.start_server(to(port), "0.0.0.0", port + 10000)
    await asyncio.Event().wait()
asyncio.run(main())
"""

# In the box of a slow node: port 30400 + N there is node N, and all of them together bring only so many bytes in a second.
SLOW = """
import asyncio, sys, time
rate, places = 1000 * int(sys.argv[1]), sys.argv[2:]
free = time.monotonic()
async def pipe(r, w, is_slow):
    global free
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
def to(ip):
    async def serve(r, w):
        try:
            r2, w2 = await asyncio.open_connection(ip, 30303)
        except OSError:
            return w.close()
        await asyncio.gather(pipe(r, w2, False), pipe(r2, w, True))
    return serve
async def main():
    for place in places:
        n, ip = place.split("=")
        await asyncio.start_server(to(ip), "127.0.0.1", 30400 + int(n))
    await asyncio.Event().wait()
asyncio.run(main())
"""


def run(*args, quiet=False, check=True):
    done = subprocess.run(args, capture_output=True, text=True)
    if check and done.returncode:
        sys.exit("%s\n%s%s" % (" ".join(args)[:300], done.stdout[-2000:], done.stderr[-2000:]))
    return done.stdout.strip()


def docker(*args, **more):
    return run("docker", *args, **more)


def name_of(second):
    """What the names of all containers begin with, and that of their network"""
    return {False: "ebl", True: "ebl-b"}.get(second, second)


def me():
    return "%d:%d" % (os.getuid(), os.getgid())


def fetch(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as answer:
        return json.load(answer)


def rich_addresses(before=0):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from drive import keccak, times

    return ["0x" + keccak(b"".join(x.to_bytes(32, "big") for x in times(before + k)))[12:].hex() for k in range(1, RICH + 1)]


def enode(i, ip, port=30303):
    """The name of node i's execution client. The key behind it is just the number 0xEB00 + i."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from drive import times

    return "enode://%s@%s:%d" % (b"".join(x.to_bytes(32, "big") for x in times(0xEB00 + i)).hex(), ip, port)


def cores_for_each(nodes, wanted):
    """How many cores a consensus client gets, with a warning if this machine doesn't have them"""
    have = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    if have < wanted * nodes or wanted < CORES:
        print("WARNING: %d cores for %d consensus clients that get up to %g each. With fewer than %d, a node that was cut off may need minutes to "
              "come back, and its execution client isn't the reason." % (have, nodes, min(wanted, have), CORES), file=sys.stderr)
    return min(wanted, have)


def make(folder, nodes, slot_ms, programs, alone, scores, amsterdam, second, gas_limit, cores, early, find, own_keys=False, limits=None):
    cores = cores_for_each(len(nodes), cores)
    os.makedirs(folder + "/config")
    os.makedirs(folder + "/genesis")
    parts = [{"way": "", "slow": 0, **dict(zip(("el", "cl", "validators", "way", "slow"), n.split("/")))} for n in nodes]
    count = sum(int(p["validators"]) for p in parts)
    mnemonic, before = MNEMONIC, 0
    if own_keys:
        mnemonic, before = docker("run", "--rm", "--network", "none", "--entrypoint", "/app/eth2-val-tools", IMAGES["keys"], "mnemonic").split("\n")[-1], secrets.randbits(200)
    begin = int(time.time()) + 45
    values = {
        "CHAIN_ID": 3151908,
        "EL_AND_CL_MNEMONIC": mnemonic,
        "SLOT_DURATION_MS": slot_ms,
        "NUMBER_OF_VALIDATORS": count,
        "GENESIS_TIMESTAMP": begin,
        "GENESIS_DELAY": 0,
        "GENESIS_GASLIMIT": gas_limit,
        # So that withdrawals happen: what is above 32 ETH goes out
        "WITHDRAWAL_TYPE": "0x01",
        "WITHDRAWAL_ADDRESS": "0x8943545177806ED17B9F23F0a21ee5948eCaa776",
        # Epoch 6, and not earlier: Lighthouse has the topics of a fork from one epoch before it to two epochs after it is over. With three
        # forks at once it asks for more topics than another Lighthouse takes from a node that connects again ("too many subscriptions per
        # request"). Both then look connected, but never hear each other's blocks.
        "BPO_1_EPOCH": 0 if amsterdam else 1,
        "BPO_2_EPOCH": 0 if amsterdam else 6,
        "BPO_1_BASE_FEE_UPDATE_FRACTION": 8346193,
        "BPO_2_BASE_FEE_UPDATE_FRACTION": 11684671,
        **({"GLOAS_FORK_EPOCH": amsterdam} if amsterdam else {}),
        **({"ELECTRA_FORK_EPOCH": 1, "FULU_FORK_EPOCH": 3, "BPO_1_EPOCH": 3, "BPO_2_EPOCH": 3} if early else {}),
        "EL_PREMINE_ADDRS": json.dumps({a: {"balance": "1000000ETH"} for a in rich_addresses(before)}),
    }
    with open(folder + "/config/values.env", "w") as f:
        f.writelines("export %s='%s'\n" % it for it in values.items())
    mount = lambda a, b: "%s/%s:%s" % (folder, a, b)
    docker("run", "--rm", "--name", name_of(second) + "-genesis", "--network", "none", "--user", me(), "-e", "HOME=/tmp", "-v", mount("genesis", "/data"),
           "-v", mount("config/values.env", "/config/values.env:ro"), IMAGES["genesis"], "all")
    first = 0
    for i, p in enumerate(parts, 1):
        # Docker would make a folder that isn't there as root.
        for part in ("el", "cl", "vc") + (() if int(p["validators"]) else ("keys",)):
            os.makedirs("%s/%d/%s" % (folder, i, part))
        p["validators"], p["slow"] = int(p["validators"]), int(p["slow"])
        if p["validators"]:
            docker("run", "--rm", "--name", name_of(second) + "-keys", "--network", "none", "--user", me(), "-v", mount(str(i), "/out"), "--entrypoint",
                   "/app/eth2-val-tools", IMAGES["keys"], "keystores", "--insecure", "--prysm-pass", "x", "--out-loc", "/out/keys",
                   "--source-mnemonic", mnemonic, "--source-min", str(first), "--source-max", str(first + p["validators"]))
        first += p["validators"]
    with open(folder + "/jwt.hex", "w") as f:
        f.write("0x" + secrets.token_hex(32))
    for name, program in programs.items():
        if any(p["el"] == name for p in parts):
            shutil.copy(program, folder + "/" + name)
    with open(folder + "/net.json", "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        json.dump({"nodes": parts, "begin": begin, "slot_ms": slot_ms, "alone": alone, "scores": scores, "second": second, "amsterdam": amsterdam,
                   "gas_limit": gas_limit, "cores": cores, "early": early, "find": find, "before": before, "limits": limits or {}}, f)
    docker("network", "create", name_of(second) + "-net")
    print("begins in %d s" % (begin - time.time()))


class Network:
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.scores, self.second, self.gas_limit, self.cores = False, False, 60_000_000, CORES
        self.early = self.find = False
        self.limits, self.before = {}, 0
        self.__dict__.update(json.load(open(folder + "/net.json")))
        self.name, self.from_checkpoint = name_of(self.second), False
        self.net = self.name + "-net"

    def port(self, i, own):
        """The port of 127.0.0.1 for one of node i's, which are 545, 551 and 52"""
        return {False: 20000, True: 30000}.get(self.second, 10000) + 1000 * i + own

    def on(self):
        return ["--cpuset-cpus", self.limits["on"]] if self.limits.get("on") else []

    def ip(self, i):
        return docker("inspect", "-f", '{{(index .NetworkSettings.Networks "%s").IPAddress}}' % self.net, "%s-%d-box" % (self.name, i))

    def checkpoint(self, i, option):
        """The option for a start with the final state of another node, if somebody has one"""
        for k in range(1, len(self.nodes) + 1) if self.from_checkpoint else ():
            try:
                if k != i and int(fetch("http://127.0.0.1:%d/eth/v1/beacon/states/head/finality_checkpoints" % self.port(k, 52))["data"]["finalized"]["epoch"]):
                    return ["%s=http://%s:5052" % (option, self.ip(k))]
            except (OSError, ValueError):
                pass
        return []

    def box(self, i):
        if docker("ps", "-aq", "-f", "name=^%s-%d-box$" % (self.name, i)):
            return
        ports = [(self.port(i, own), inside) for own, inside in ((545, 18545), (551, 18551), (52, 5052))]
        docker("run", "-d", "--name", "%s-%d-box" % (self.name, i), *self.on(), "--network", self.net, "--cpus", "0.5", "--memory", "256m", "--user", me(),
               # For `cut`, which changes the routes of this small network only
               "--cap-add", "NET_ADMIN",
               *[x for out, own in ports for x in ("-p", "127.0.0.1:%d:%d" % (out, own))], IMAGES["box"], "python3", "-c", RELAY)

    def cut(self, some):
        """Cuts these nodes off from all others, or ends all cuts if there are none. What is cut hears nothing, as if a cable were gone."""
        all = range(1, len(self.nodes) + 1)
        ips = {i: self.ip(i) for i in all}
        for a in all:
            for b in all:
                if a != b:
                    is_cut = (a in some) != (b in some)
                    docker("exec", "--user", "0", "%s-%d-box" % (self.name, a), "ip", "route", "add" if is_cut else "del", "blackhole", ips[b] + "/32", check=False)

    def enrs(self, i):
        """The addresses of the other consensus clients that run already"""
        out = []
        for k in range(1, len(self.nodes) + 1):
            if k != i:
                try:
                    out.append(fetch("http://127.0.0.1:%d/eth/v1/node/identity" % self.port(k, 52))["data"]["enr"])
                except OSError:
                    pass
        return out

    def befriend(self):
        """Makes all others fixed peers of each Lighthouse, Teku and Lodestar. Lighthouse connects to those again by itself. Any others it only finds with
        a search every 30 s, which for a minute or two finds nobody after a longer cut. Teku bans any other peer for 12 hours for one large
        fault, such as columns that it didn't have in time, and then may be left with one peer, or with none."""
        for i, node in enumerate(self.nodes, 1):
            for k in range(1, len(self.nodes) + 1):
                if k == i or node["cl"] not in ("teku", "lighthouse", "lodestar"):
                    continue
                for _ in range(60):
                    try:
                        it = fetch("http://127.0.0.1:%d/eth/v1/node/identity" % self.port(k, 52))["data"]
                        place = "/ip4/%s/tcp/9000/p2p/%s" % (self.ip(k), it["peer_id"])
                        path, what = {
                            "teku": ("teku/v1/admin/add_peer", place),
                            "lighthouse": ("lighthouse/add_peer", {"enr": it["enr"]}),
                            "lodestar": ("eth/v1/lodestar/direct_peers?" + urllib.parse.urlencode({"peer": place}), {}),
                        }[node["cl"]]
                        q = urllib.request.Request("http://127.0.0.1:%d/%s" % (self.port(i, 52), path), json.dumps(what).encode(), {"Content-Type": "application/json"})
                        urllib.request.urlopen(q, timeout=5).close()
                        break
                    except (OSError, ValueError):
                        time.sleep(0.5)
                else:
                    print("node %d isn't a fixed peer of node %d" % (k, i))

    def command(self, i, part):
        node, fee = self.nodes[i - 1], "0x" + "%040x" % (0xEB00 + i)
        kind = node["el"] if part == "el" else node["cl"]
        if part == "el":
            others = [] if self.alone else [k for k in range(1, len(self.nodes) + 1) if k != i and not self.nodes[k - 1].get("slow")]
            others = [enode(k, "127.0.0.1", 30400 + k) if node.get("slow") else enode(k, self.ip(k)) for k in others]
            way = node.get("way") or "blocks"
        if kind == "ethblood":
            os.makedirs("%s/%d/el/data" % (self.folder, i), exist_ok=True)
            with open("%s/%d/el/data/node.key" % (self.folder, i), "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
                f.write("%064x" % (0xEB00 + i))
            return kind, [
                "/net/ethblood", "--genesis", "/net/genesis/metadata/genesis.json", "--folder", "/own/data", "--jwt-secret", "/net/jwt.hex",
                "--discovery", "off", "--listen", "0.0.0.0:30303", "--public", self.ip(i), "--sync", way, "--gas-limit", str(self.gas_limit),
            ] + (["--peers", ",".join(others)] if others else [])
        if kind == "rattle":
            os.makedirs("%s/%d/el/data" % (self.folder, i), exist_ok=True)
            with open("%s/%d/el/data/nodekey.hex" % (self.folder, i), "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
                f.write("%064x" % (0xEB00 + i))
            return kind, [
                "/net/rattle", "--genesis", "/net/genesis/metadata/genesis.json", "--data", "/own/data", "--jwt", "/net/jwt.hex",
                "--engine", "127.0.0.1:8551", "--rpc", "127.0.0.1:8545", "--sync", "snap" if way == "snap" else "full", "--listen", "0.0.0.0:30303", "--public", self.ip(i),
            ] + (["--peers", ",".join(others)] if others else [])
        if kind == "nethermind":
            return kind, [
                "--config=none", "--Init.ChainSpecPath=/net/genesis/metadata/genesis.json", "--datadir=/own/data", "--Init.LogDirectory=/own/logs",
                "--KeyStore.KeyStoreDirectory=/own/keystore", "--KeyStore.TestNodeKey=%064x" % (0xEB00 + i), "--Init.DiscoveryEnabled=false",
                "--Network.StaticPeers=" + ",".join(others), "--Network.ExternalIp=" + self.ip(i), "--Network.P2PPort=30303", "--JsonRpc.Enabled=true", "--JsonRpc.Host=127.0.0.1",
                "--JsonRpc.Port=8545", "--JsonRpc.EngineHost=127.0.0.1", "--JsonRpc.EnginePort=8551", "--JsonRpc.JwtSecretFile=/net/jwt.hex",
                "--JsonRpc.EnabledModules=net,eth,web3,debug,txpool,admin,trace", "--Blocks.TargetBlockGasLimit=%d" % self.gas_limit, "--Blocks.MinGasPrice=1",
                "--Sync.SnapSync=%s" % ("true" if way == "snap" else "false"), "--Sync.FastSync=%s" % ("true" if way == "snap" else "false"),
            ]
        if kind == "reth":
            return kind, [
                "node", "--chain=/net/genesis/metadata/genesis.json", "--datadir=/own/data", "--http", "--http.port=8545", "--http.api=admin,net,eth,web3,debug,txpool,trace",
                "--authrpc.jwtsecret=/net/jwt.hex", "--disable-discovery", "--p2p-secret-key-hex=%064x" % (0xEB00 + i), "--nat=extip:" + self.ip(i),
                "--builder.gaslimit=%d" % self.gas_limit, "--ipcdisable", "--log.file.max-files=0", "--color=never",
            ] + (["--trusted-peers=" + ",".join(others)] if others else [])
        if kind == "geth":
            with open("%s/%d/el/geth.toml" % (self.folder, i), "w") as f:
                f.write("[Node.P2P]\nStaticNodes = %s\n" % json.dumps([] if self.find else others))
            mode = "full" if way == "snap" or self.early else "archive"
            finds = ["--nodiscover", "--bootnodes="]
            if self.find:
                finds = ["--discovery.v4", "--discovery.v5=false", "--netrestrict=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16", "--bootnodes=" + ("" if i == 1 else enode(1, self.ip(1)))]
            return kind, [
                "--override.genesis=/net/genesis/metadata/genesis.json", "--datadir=/own/data", "--syncmode=" + ("snap" if way == "snap" else "full"), "--gcmode=" + mode, "--http",
                "--http.api=admin,net,eth,web3,debug,txpool", "--authrpc.jwtsecret=/net/jwt.hex", *finds, "--config=/own/geth.toml",
                "--nodekeyhex=%064x" % (0xEB00 + i), "--maxpeers=%d" % (0 if self.alone else 25), "--miner.gasprice=1", "--miner.gaslimit=%d" % self.gas_limit, "--rpc.allow-unprotected-txs", "--nat=" + ("extip:" + self.ip(i) if self.find else "none"),
            ]
        if kind == "lighthouse" and part == "cl":
            ip, enrs = self.ip(i), self.enrs(i)
            return kind, [
                "lighthouse", "beacon_node", "--debug-level=info", "--datadir=/own/data", "--testnet-dir=/net/genesis/metadata",
                "--listen-address=0.0.0.0", "--port=9000", "--quic-port=9001", "--http", "--http-address=0.0.0.0", "--http-port=5052",
                "--disable-packet-filter", "--disable-enr-auto-update", "--enr-address=" + ip, "--enr-tcp-port=9000", "--enr-udp-port=9000",
                "--enr-quic-port=9001", "--enable-private-discovery", "--execution-endpoints=http://127.0.0.1:8551", "--jwt-secrets=/net/jwt.hex",
                "--suggested-fee-recipient=" + fee, "--supernode", "--ignore-ws-check",
                # After a cut Lighthouse bans a client for what it sent from its own branch. With so few nodes, that would be another cut.
                *([] if self.scores else ["--disable-peer-scoring"]),
                # Without this, Lighthouse gives no block up to the finalized one to its execution client, which should get those by itself.
                *(["--disable-optimistic-finalized-sync"] if self.alone else []),
                *(self.checkpoint(i, "--checkpoint-sync-url") or ["--allow-insecure-genesis-sync"]),
            ] + (["--boot-nodes=" + ",".join(enrs)] if enrs else [])
        if kind == "lighthouse":
            return kind, [
                "lighthouse", "vc", "--debug-level=info", "--testnet-dir=/net/genesis/metadata", "--validators-dir=/keys/keys",
                "--secrets-dir=/keys/secrets", "--init-slashing-protection", "--gas-limit=%d" % self.gas_limit, "--beacon-nodes=http://127.0.0.1:5052", "--suggested-fee-recipient=" + fee,
            ]
        if kind == "teku" and part == "cl":
            ip, enrs = self.ip(i), self.enrs(i)
            keys = ["--validator-keys=/keys/teku-keys:/keys/teku-secrets", "--validators-proposer-default-fee-recipient=" + fee, "--validators-keystore-locking-enabled=false"]
            return kind, [
                "--network=/net/genesis/metadata/config.yaml", "--genesis-state=/net/genesis/metadata/genesis.ssz", "--data-path=/own/data",
                "--data-storage-mode=PRUNE", "--p2p-enabled=true", "--p2p-peer-lower-bound=1", "--p2p-advertised-ip=" + ip,
                "--p2p-discovery-site-local-addresses-enabled=true", "--p2p-port=9000", "--p2p-quic-port=9001", "--rest-api-enabled=true",
                "--rest-api-interface=0.0.0.0", "--rest-api-port=5052", "--rest-api-host-allowlist=*", "--ee-jwt-secret-file=/net/jwt.hex",
                "--ee-endpoint=http://127.0.0.1:8551", "--logging=INFO", "--log-destination=CONSOLE", "--p2p-subscribe-all-custody-subnets-enabled=true",
                "--ignore-weak-subjectivity-period-enabled=true",
                # Teku doesn't listen to a node below 0, and after a cut each has too few points for what it couldn't pass on. It hears no
                # blocks from it for minutes then, until the bad points have faded.
                *([] if self.scores else ["--Xp2p-gossip-scoring-enabled=false"]),
                *self.checkpoint(i, "--checkpoint-sync-url"),
            ] + (keys if node["validators"] else []) + (["--p2p-discovery-bootnodes=" + ",".join(enrs)] if enrs else [])
        if kind == "lodestar" and part == "cl":
            ip, enrs = self.ip(i), self.enrs(i)
            return kind, [
                "beacon", "--logLevel=info", "--dataDir=/own/data", "--paramsFile=/net/genesis/metadata/config.yaml",
                "--genesisStateFile=/net/genesis/metadata/genesis.ssz", "--port=9000", "--discoveryPort=9000", "--quicPort=9001", "--discv5=true",
                "--network.connectToDiscv5Bootnodes=true", "--nat=true", "--enr.ip=" + ip, "--enr.tcp=9000", "--enr.udp=9000", "--enr.quic=9001",
                "--rest=true", "--rest.address=0.0.0.0", "--rest.namespace=*", "--rest.port=5052", "--execution.urls=http://127.0.0.1:8551",
                "--jwt-secret=/net/jwt.hex", "--suggestedFeeRecipient=" + fee, "--supernode",
                *([] if self.scores else ["--disablePeerScoring"]),
                *self.checkpoint(i, "--checkpointSyncUrl"),
            ] + (["--bootnodes=" + ",".join(enrs)] if enrs else [])
        if kind == "lodestar":
            return kind, [
                "validator", "--logLevel=info", "--dataDir=/own/data", "--paramsFile=/net/genesis/metadata/config.yaml",
                "--beaconNodes=http://127.0.0.1:5052", "--keystoresDir=/keys/keys", "--secretsDir=/keys/secrets", "--disableKeystoresThreadPool",
                "--suggestedFeeRecipient=" + fee,
            ]
        return kind, None

    def start(self, i, part):
        name = "%s-%d-%s" % (self.name, i, part)
        if part == "vc" and not self.nodes[i - 1]["validators"]:
            return
        slow = self.nodes[i - 1].get("slow")
        if part == "el" and slow and "30400" not in docker("top", "%s-%d-box" % (self.name, i), "-eo", "pid,args"):
            places = ["%d=%s" % (k, self.ip(k)) for k in range(1, len(self.nodes) + 1) if k != i and not self.nodes[k - 1].get("slow")]
            docker("exec", "-d", "%s-%d-box" % (self.name, i), "python3", "-c", SLOW, str(slow), *places)
        if docker("ps", "-aq", "-f", "name=^%s$" % name):
            docker("start", name)
            return
        kind, command = self.command(i, part)
        if command is None:
            return
        # Seldom more than 6 cores together. With one core for each consensus client, Teku fell further behind after a cut and said
        # DATA_NOT_AVAILABLE for minutes, and Lighthouse needed minutes for 60 blocks.
        cores = "%.1f" % (self.limits.get("el_cores") or min(2, 4.5 / len(self.nodes)))
        el_memory, cl_memory = ("%gg" % x for x in self.limits.get("memory") or (6, 4))
        limits = {"el": (cores, el_memory), "cl": ("%g" % self.cores, cl_memory), "vc": ("0.5", "1g")}[part]
        docker("run", "-d", "--name", name, *self.on(), "--network", "container:%s-%d-box" % (self.name, i), "--user", me(), "--cpus", limits[0], "--memory", limits[1],
               "-e", "HOME=/own", "-e", "JAVA_OPTS=-Xmx2g", "-v", self.folder + ":/net:ro", "-v", "%s/%d/%s:/own" % (self.folder, i, part),
               "-v", "%s/%d/keys:/keys" % (self.folder, i), "--log-opt", "max-size=50m", IMAGES[kind], *command)

    def status(self):
        slot = (time.time() - self.begin) * 1000 / self.slot_ms
        print("slot %.1f, epoch %.2f" % (slot, slot / 32))
        for i, node in enumerate(self.nodes, 1):
            up = docker("ps", "--format", "{{.Names}}", "-f", "name=^%s-%d-" % (self.name, i)).split()
            line = "%d %s/%s: %s" % (i, node["el"], node["cl"], " ".join(sorted(x.rsplit("-", 1)[1] for x in up)))
            base = self.port(i, 0)
            try:
                ask = json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "eth_getBlockByNumber", "params": [w, False]} for w in ("latest", "safe", "finalized")]
                                 + [{"jsonrpc": "2.0", "id": 1, "method": "net_peerCount", "params": []}])
                q = urllib.request.Request("http://127.0.0.1:%d" % (base + 545), ask.encode(), {"Content-Type": "application/json"})
                *got, peers = fetch(q)
                got = [(b.get("result") or {}).get("number", "0x0") for b in got] + [peers["result"]]
                line += " | blocks: head %d, safe %d, finalized %d, peers %d" % tuple(int(x, 16) for x in got)
            except OSError as why:
                line += " | no JSON-RPC (%s)" % why
            try:
                it = fetch("http://127.0.0.1:%d/eth/v1/node/syncing" % (base + 52))["data"]
                peers = fetch("http://127.0.0.1:%d/eth/v1/node/peer_count" % (base + 52))["data"]["connected"]
                line += " | consensus: slot %s, behind %s, optimistic %s, el_offline %s, peers %s" % (
                    it["head_slot"], it["sync_distance"], it.get("is_optimistic"), it.get("el_offline"), peers)
            except OSError as why:
                line += " | no consensus client (%s)" % why
            print(line)

    def remove(self):
        names = docker("ps", "-a", "--format", "{{.Names}}", "-f", "name=^%s-[0-9]" % self.name).split()
        if names:
            docker("rm", "-f", *names)
        docker("network", "rm", self.net, check=False)


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("what", choices=["make", "start", "stop", "kill", "go", "wipe", "split", "join", "status", "remove"])
    p.add_argument("folder")
    p.add_argument("rest", nargs="*")
    p.add_argument("--slot-ms", type=int, default=3000)
    p.add_argument("--ethblood", default="ethblood")
    p.add_argument("--rattle", default="rattle")
    p.add_argument("--amsterdam", type=int, default=0, metavar="EPOCH")
    p.add_argument("--gas-limit", type=int, default=60_000_000)
    p.add_argument("--cores", type=float, default=CORES, help="for each consensus client at most")
    p.add_argument("--alone", action="store_true", help="the execution clients don't know each other")
    p.add_argument("--checkpoint", action="store_true", help="with `go`: a new consensus client begins with the final state of another node")
    p.add_argument("--scores", action="store_true", help="Lighthouse and Teku have no fixed peers and ban others for what they find wrong with them, as they do by themselves")
    p.add_argument("--second", action="store_true", help="another name and ports 3N545, 3N551 and 3N052, so that it can run beside a first one")
    p.add_argument("--name", help="another name, and ports 1N545, 1N551 and 1N052")
    p.add_argument("--early", action="store_true", help="the network begins with Cancun")
    p.add_argument("--find", action="store_true", help="Geth finds the others by discovery")
    p.add_argument("--own-keys", action="store_true", help="new keys that nobody else knows")
    p.add_argument("--on", metavar="CORES", help="only these cores of the machine, such as 16-31")
    p.add_argument("--memory", metavar="GB,GB", type=lambda x: [float(y) for y in x.split(",")], help="for each execution client and each consensus client at most")
    p.add_argument("--el-cores", type=float, help="for each execution client at most")
    a = p.parse_args()
    if a.early and any(not it.startswith("geth/") for it in a.rest) and a.what == "make":
        sys.exit("only Geth can run the first blocks of such a network")
    folder = os.path.abspath(a.folder)
    if a.what == "make":
        return make(folder, a.rest, a.slot_ms, {"ethblood": a.ethblood, "rattle": a.rattle}, a.alone, a.scores, a.amsterdam, a.name or a.second, a.gas_limit, a.cores, a.early, a.find, a.own_keys,
                    {"on": a.on, "memory": a.memory, "el_cores": a.el_cores})
    net = Network(folder)
    net.from_checkpoint = a.checkpoint
    if a.what == "start":
        for i in range(1, len(net.nodes) + 1):
            net.box(i)
        for i in [int(x) for x in a.rest] or range(1, len(net.nodes) + 1):
            for part in ("el", "cl", "vc"):
                net.start(i, part)
                # The next node wants to know the address of this one's consensus client.
                for _ in range(60 if part == "cl" and i < len(net.nodes) else 0):
                    try:
                        fetch("http://127.0.0.1:%d/eth/v1/node/identity" % net.port(i, 52))
                        break
                    except OSError:
                        time.sleep(0.5)
        if not net.scores:
            net.befriend()
    elif a.what in ("stop", "kill", "go", "wipe"):
        i, part = int(a.rest[0]), a.rest[1]
        name = "%s-%d-%s" % (net.name, i, part)
        if a.what == "go":
            net.start(i, part)
            if part == "cl" and not net.scores:
                net.befriend()
        else:
            docker("kill" if a.what == "kill" else "stop", name)
        if a.what == "wipe":
            docker("rm", name)
            shutil.rmtree("%s/%d/%s" % (net.folder, i, part))
            os.makedirs("%s/%d/%s" % (net.folder, i, part))
    elif a.what in ("split", "join"):
        net.cut([int(x) for x in a.rest])
    elif a.what == "status":
        net.status()
    else:
        net.remove()


if __name__ == "__main__":
    main()
