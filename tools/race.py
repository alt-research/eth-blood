#!/usr/bin/env python3
"""How long clients take for the same blocks, asked over the Engine API as a consensus client would, in turns on the same machine.

    tools/race.py FOLDER ROUNDS NAME=KIND:PROGRAM... [settings]

    settings: --cpus FIRST-LAST (all), --pause MS (0), --cold, --blocks N (all), --warm N (0) first blocks that don't count,
              --wait S (5) after the start, --work FOLDER, --more "NAME=OPTIONS", --final, --quiet CORES

FOLDER has `genesis.json` and `blocks.jsonl`, as `tools/real-blocks.sh` makes them. KIND is ethblood, rattle, geth, reth, nethermind or ethrex.
Use FROM_ZERO=1 with the last four. For a race including Nethermind add NO_GENESIS_BLOBS=1 when making the chain for all clients.
They have the settings that they come with, but for what `Other` below adds: no other
nodes, ports on this machine only, and blocks that are run and not fetched. Each program first makes its files from the genesis, once.
Each turn then starts from a copy of these: either the system has just read all of it (the usual way), or it has forgotten it (`--cold`).
The program gets each block with `engine_newPayloadV4`, which has to say VALID, and is then told that this is the head. After each block
there is a pause, in which it can do what it has put off. With --final each choice also names a safe and a final block as a consensus client
does: the first blocks of the last epoch and of the one before it, with 32 blocks in each, or the first one of all. Otherwise it names none.

With --quiet, a turn begins only once all other programs together keep fewer CORES than that busy, and if they kept more busy during the turn,
it doesn't count and is run again.

What it says is the time until the answer, as the one who asks sees it: for the block, for the choice of the head, and for both. For each
block the middle one of its turns counts. The last lines have the middle block of each round, which shows how much rounds differ.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("chains", HERE + "/random-chains.py")
chains = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chains)
from drive import token

NAMES = "parentHash _ feeRecipient stateRoot _ receiptsRoot logsBloom _ blockNumber gasLimit gasUsed timestamp extraData prevRandao _ baseFeePerGas _ blobGasUsed excessBlobGas parentBeaconBlockRoot _".split()
NUMBERS = {"blockNumber", "gasLimit", "gasUsed", "timestamp", "baseFeePerGas", "blobGasUsed", "excessBlobGas"}


class Other(chains.Client):
    """Geth, Nethermind, Reth or ethrex, which see nobody else"""

    def command(self, engine, public):
        here, ports = "127.0.0.1", (str(engine), str(public))
        jwt = ["--authrpc.jwtsecret", self.jwt, "--authrpc.addr", here, "--authrpc.port", ports[0], "--http.addr", here, "--http.port", ports[1]]
        if self.kind == "geth":
            if not os.path.exists(self.folder):
                with open(self.log, "ab") as log:
                    subprocess.run([self.program, "init", "--datadir", self.folder, self.genesis], stdout=log, stderr=log, check=True)
            alone = ["--nodiscover", "--maxpeers", "0", "--port", "0", "--nat", "none", "--ipcdisable", "--syncmode", "full"]
            return [self.program, "--datadir", self.folder, "--http"] + jwt + alone
        if self.kind == "reth":
            alone = ["--disable-discovery", "--max-outbound-peers", "0", "--max-inbound-peers", "0", "--addr", here, "--port", "0", "--nat", "none"]
            logs = ["--ipcdisable", "--log.file.directory", self.folder + "/logs"]
            return [self.program, "node", "--chain", self.genesis, "--datadir", self.folder, "--http"] + jwt + alone + logs
        if self.kind == "nethermind":
            folder = os.path.abspath(self.folder)
            return [
                self.program, "--config=none", "--Init.ChainSpecPath=" + os.path.abspath(self.genesis), "--datadir=" + folder,
                "--Init.LogDirectory=" + folder + "/logs", "--KeyStore.KeyStoreDirectory=" + folder + "/keystore",
                "--Init.DiscoveryEnabled=false", "--Init.PeerManagerEnabled=false", "--Sync.NetworkingEnabled=false",
                "--Network.LocalIp=" + here, "--Network.ExternalIp=" + here, "--Sync.SnapSync=false", "--Sync.FastSync=false",
                "--JsonRpc.Enabled=true", "--JsonRpc.Host=" + here, "--JsonRpc.Port=" + ports[1],
                "--JsonRpc.EngineHost=" + here, "--JsonRpc.EnginePort=" + ports[0], "--JsonRpc.JwtSecretFile=" + os.path.abspath(self.jwt),
            ]
        return [self.program, "--network", self.genesis, "--datadir", self.folder, "--p2p.disabled", "--syncmode", "full"] + jwt


def client_of(kind, *rest):
    return (Other if kind in ("geth", "reth", "nethermind", "ethrex") else chains.Client)(kind, *rest)


def stop(client):
    """Nethermind on .NET can exit with 128 + SIGTERM after closing its databases."""
    begin = os.path.getsize(client.log)
    running = client.process.poll() is None
    code = client.end(signal.SIGTERM)
    if client.kind == "nethermind":
        log = re.sub(r"\x1b\[[0-9;]*m", "", client.tail(begin))
        assert running and code in (0, 128 + signal.SIGTERM) and "All DBs closed" in log and "Nethermind is shut down" in log, (code, log)
    else:
        assert running and code in (0, -signal.SIGTERM), (code, client.tail())
    return code


def items(data, at):
    """What a list has inside, each as its bytes in there and whether it is a list"""
    begin, end, _ = chains.split_rlp(data, at)
    out = []
    while begin < end:
        inside, after, is_list = chains.split_rlp(data, begin)
        out.append((data[begin:after] if is_list else data[inside:after], is_list))
        begin = after
    return out


def quantity(raw):
    return hex(int.from_bytes(raw, "big"))


def call_of(line):
    """The parameters of `engine_newPayloadV4` for a block"""
    block = bytes.fromhex(line["block"][2:])
    head, transactions, _, withdrawals = (raw for raw, _ in items(block, 0))
    payload = {"blockHash": line["hash"]}
    for name, (raw, _) in zip(NAMES, items(head, 0)):
        if name != "_":
            payload[name] = quantity(raw) if name in NUMBERS else "0x" + raw.hex()
    root = payload.pop("parentBeaconBlockRoot")
    all_of_them = [raw for raw, _ in items(transactions, 0)]
    payload["transactions"] = ["0x" + raw.hex() for raw in all_of_them]
    fields = [[raw for raw, _ in items(raw, 0)] for raw, _ in items(withdrawals, 0)]
    names = ["index", "validatorIndex", "address", "amount"]
    payload["withdrawals"] = [{n: "0x" + raw.hex() if n == "address" else quantity(raw) for n, raw in zip(names, one)} for one in fields]
    hashes = []
    for raw in all_of_them:
        if raw[0] == 3:
            hashes += ["0x" + one.hex() for one, _ in items(items(raw, 1)[10][0], 0)]
    return [payload, hashes, root, line["requests"]]


def files(folder):
    return [os.path.join(where, name) for where, _, names in os.walk(folder) for name in names]


def get_ready(folder, is_cold):
    for path in files(folder):
        fd = os.open(path, os.O_RDONLY)
        if is_cold:
            os.fsync(fd)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        else:
            while os.read(fd, 1 << 24):
                pass
        os.close(fd)


def of_process(pid, name):
    for part in ("io", "status"):
        with open("/proc/%d/%s" % (pid, part)) as f:
            for line in f:
                if line.startswith(name):
                    return int(line.split()[1])


def used(pid=None):
    """The seconds that all processors have worked so far (Linux), or that one program has"""
    with open("/proc/%d/stat" % pid if pid else "/proc/stat") as f:
        if pid:
            fields = f.read().rsplit(")", 1)[1].split()
            return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        fields = [int(x) for x in f.readline().split()[1:9]]
        return (sum(fields) - fields[3] - fields[4]) / os.sysconf("SC_CLK_TCK")


def wait_for_quiet(most):
    """Until less than so many cores work, all in all, for a second"""
    is_said = False
    while True:
        before, begin = used(), time.time()
        time.sleep(1)
        busy = (used() - before) / (time.time() - begin)
        if busy < most:
            return
        if not is_said:
            print("%13swaits, since others keep %.1f cores busy" % ("", busy), flush=True)
        is_said = True
        time.sleep(4)


def run(client, bodies, pause):
    """The times of all blocks in milliseconds, for the block and for the head"""
    port, out = client.engine, []
    for number, body, choice in bodies:
        head = {"Authorization": "Bearer " + token(client.secret)}
        begin = time.perf_counter()
        status, answer = port.post(body)
        middle = time.perf_counter()
        said = json.loads(answer)
        assert status == 200 and said.get("result", {}).get("status") == "VALID", (number, answer[:400])
        again = time.perf_counter()
        status, answer = port.post(choice)
        end = time.perf_counter()
        assert status == 200 and json.loads(answer)["result"]["payloadStatus"]["status"] == "VALID", (number, answer[:400])
        out.append(((middle - begin) * 1000, (end - again) * 1000))
        time.sleep(pause)
    return out


def say(name, times):
    whole, heads, both = sorted(a for a, _ in times), [b for _, b in times], sorted(a + b for a, b in times)
    print(
        "%-12s block: mean %.1f ms, half under %.1f, 95 of 100 under %.1f, longest %.1f; the head: mean %.1f, half under %.1f; both: mean %.1f, half under %.1f, 95 of 100 under %.1f"
        % (
            name, statistics.mean(whole), statistics.median(whole), whole[len(whole) * 95 // 100], whole[-1],
            statistics.mean(heads), statistics.median(heads), statistics.mean(both), statistics.median(both), both[len(both) * 95 // 100],
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("rounds", type=int)
    parser.add_argument("programs", nargs="+")
    parser.add_argument("--cpus")
    parser.add_argument("--pause", type=float, default=0)
    parser.add_argument("--cold", action="store_true")
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--blocks", type=int)
    parser.add_argument("--warm", type=int, default=0)
    parser.add_argument("--wait", type=float, default=5)
    parser.add_argument("--work", default="race")
    parser.add_argument("--more", action="append", default=[])
    parser.add_argument("--quiet", type=float, default=0)
    s = parser.parse_args()
    if s.cpus:
        first, _, last = s.cpus.partition("-")
        os.sched_setaffinity(0, range(int(first), int(last or first) + 1))
        os.environ["BLOOD_THREADS"] = str(len(os.sched_getaffinity(0)))
    more = {one.split("=", 1)[0]: one.split("=", 1)[1].split() for one in s.more}
    genesis = s.folder + "/genesis.json"
    with open(s.folder + "/blocks.jsonl") as f:
        lines = [json.loads(line) for line in f][: s.blocks]
    bodies, none = [], "0x" + 64 * "0"
    for i, line in enumerate(lines):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "engine_newPayloadV4", "params": call_of(line)})
        safe, final = (lines[max(i // 32 - back, 0) * 32]["hash"] if s.final else none for back in (1, 2))
        state = {"headBlockHash": line["hash"], "safeBlockHash": safe, "finalizedBlockHash": final}
        bodies.append((line["number"], body, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "engine_forkchoiceUpdatedV3", "params": [state, None]})))
    print("%d blocks with %.1f million gas each" % (len(lines), sum(line["gas"] for line in lines) / len(lines) / 1e6), flush=True)
    os.makedirs(s.work, exist_ok=True)
    programs = []
    for one in s.programs:
        name, rest = one.split("=", 1)
        kind, program = rest.split(":", 1)
        base = "%s/%s-first" % (s.work, name)
        shutil.rmtree(base, ignore_errors=True)
        client = client_of(kind, program, genesis, base, more.get(name, ()))
        begin = time.time()
        assert client.start(1800), client.said
        took = time.time() - begin
        stop(client)
        size = sum(os.path.getsize(path) for path in files(base))
        print("%s: its first files have %d MB, after %.1f s" % (name, size // 1_000_000, took), flush=True)
        programs.append((name, kind, program, base))
    times = {name: [] for name, *_ in programs}
    for turn in range(s.rounds):
        for k in range(len(programs)):
            name, kind, program, base = programs[(turn + k) % len(programs)]
            folder = "%s/%s-now" % (s.work, name)
            while True:
                shutil.rmtree(folder, ignore_errors=True)
                shutil.copytree(base, folder, ignore=shutil.ignore_patterns("*.sock"))
                client = client_of(kind, program, genesis, folder, more.get(name, ()))
                get_ready(folder, s.cold)
                if s.quiet:
                    wait_for_quiet(s.quiet)
                assert client.start(1800), client.said
                time.sleep(s.wait)
                if s.cold:
                    get_ready(folder, True)
                pid = client.process.pid
                before = [of_process(pid, what) for what in ("read_bytes:", "write_bytes:")]
                try:
                    began, busy = time.time(), used() - used(pid) - time.process_time()
                    found = run(client, bodies, s.pause / 1000)[s.warm :]
                    others = (used() - used(pid) - time.process_time() - busy) / (time.time() - began)
                    after = [of_process(pid, what) for what in ("read_bytes:", "write_bytes:")]
                    peak = of_process(pid, "VmHWM:")
                finally:
                    stop(client)
                shutil.rmtree(folder)
                if s.quiet and others >= s.quiet:
                    print("%-12s doesn't count, since others kept %.1f cores busy" % (name, others), flush=True)
                    continue
                times[name].append(found)
                say(name, found)
                print("%13s%d MB read, %d MB written, at most %d MB of memory; others kept %.2f cores busy" % ("", *((b - a) // 1_000_000 for a, b in zip(before, after)), peak // 1000, others), flush=True)
                break
    print("The middle one of the turns for each block:")
    for name, *_ in programs:
        turns = times[name]
        say(name, [tuple(statistics.median(turn[i][part] for turn in turns) for part in (0, 1)) for i in range(len(turns[0]))])
    print("Half of the blocks of each round took less than so many ms, for the block and for both:")
    for name, *_ in programs:
        rounds = [(statistics.median(a for a, _ in turn), statistics.median(a + b for a, b in turn)) for turn in times[name]]
        print("%-12s %s | %s" % (name, *(" ".join("%.1f" % one[part] for one in rounds) for part in (0, 1))), flush=True)


if __name__ == "__main__":
    main()
