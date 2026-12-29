#!/usr/bin/env python3
"""The public port at its worst, beside a consensus client: crowd.py PROGRAM [--full 10] [--logs 10] [--slots 320] [--most MS]

One client builds blocks: some with 2,857 transfers, some with logs of 100 KB, and many that write about 2,200 slots. Another one gets them,
and then it is asked for what costs most: all logs, fees over many blocks, proofs in old states, traces, estimates. Prints how long each takes
alone, what a crowd of each does to blocks that come meanwhile, whether somebody else still gets answers after callers have hung up, and how
long newPayload and forkchoiceUpdated take without and with a crowd of all kinds. With --most, it fails if the consensus client waited longer
in the crowd. With --chain FILE, the blocks are kept there for the next time. With --steps 1,2,4,8, only so many callers of each kind come, one
number after the other: if few of them already slow the blocks, it isn't for want of processors."""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
import drive

# i = calldata[0]; loop: sstore(keccak(i), i); i += 1; until gas < 30000
SLOTS = bytes.fromhex("5f35" "5b" "80" "5f52" "80" "60205f20" "55" "600101" "617530" "5a" "11" "6002" "57" "00")
# loop: log0(0, 100000); until gas < 1000000
LOGS = bytes.fromhex("5b" "620186a0" "5f" "a0" "620f4240" "5a" "11" "5f" "57" "00")
# loop: keccak(0, 512); for ever
SPIN = bytes.fromhex("5b" + "6102005f2050" * 16 + "5f56")


def signed(nonce, to, data=b"", gas=21_000, value=1):
    """A signature with the same secret number each time, which is quick, and shows the key. Everybody knows this key."""
    body = [drive.CHAIN, nonce, 10**9, 10**11, gas, to, value, data, []]
    digest = int.from_bytes(drive.keccak(b"\x02" + drive.rlp(body)), "big")
    s, odd = (digest + drive.G[0]) % drive.N, drive.G[1] & 1
    if s > drive.N // 2:
        s, odd = drive.N - s, odd ^ 1
    return drive.hexed(b"\x02" + drive.rlp(body + [odd, drive.G[0], s]))


def made(program, folder, kinds):
    """A block of each kind, as getPayload gives them, and the contracts' addresses"""
    c = drive.Client(program, folder)
    try:
        head, at = c.first()
        out, fee, nonce, seed = [], 0, 0, 0
        me = bytes.fromhex(drive.ME[2:])
        places = [drive.keccak(drive.rlp([me, i]))[12:] for i in range(3)]

        def make(all):
            nonlocal head, at, fee, nonce
            for i in range(0, len(all), 100):
                asked = [{"jsonrpc": "2.0", "id": k, "method": "eth_sendRawTransaction", "params": [raw]} for k, raw in enumerate(all[i : i + 100])]
                status, said = c.public.post(json.dumps(asked))
                assert status == 200 and b'"error"' not in said, said[:300]
            nonce += len(all)
            at += 12
            built = c.make(head, at)
            assert len(built["executionPayload"]["transactions"]) == len(all), (len(built["executionPayload"]["transactions"]), len(all))
            out.append(built)
            head, fee = built["executionPayload"]["blockHash"], int(built["executionPayload"]["baseFeePerGas"], 16)

        make([drive.transaction(i, b"", data=b"\x61" + len(run).to_bytes(2, "big") + b"\x80\x60\x0a\x5f\x39\x5f\xf3" + run, gas=300_000) for i, run in enumerate((SLOTS, LOGS, SPIN))])
        for kind in kinds:
            while fee > 5 * 10**10:
                make([])
            if kind == "full":
                make([signed(nonce + i, b"\x11" * 20) for i in range(2857)])
            elif kind == "logs":
                make([signed(nonce + i, places[1], gas=2**24, value=0) for i in range(3)])
            else:
                make([signed(nonce + i, places[0], data=((seed + i) << 40).to_bytes(32, "big"), gas=2**24, value=0) for i in range(3)])
                seed += 3
        return out, [drive.hexed(p) for p in places]
    finally:
        c.kill()


def shown(times):
    times = sorted(1000 * t for t in times)
    return "half under %.1f ms, longest %.1f ms (%d)" % (times[len(times) // 2], times[-1], len(times))


def memory(c):
    """In MB, now, with that of the process for the public port"""
    pids = ",".join(map(str, [c.process.pid] + drive.children(c.process.pid)))
    return sum(map(int, subprocess.run(["ps", "-o", "rss=", "-p", pids], capture_output=True, text=True).stdout.split())) / 1024


class Peak(threading.Thread):
    """The most memory that the client has while something runs"""

    def __init__(self, c):
        super().__init__()
        self.c, self.most, self.is_over = c, memory(c), False

    def run(self):
        while not self.is_over:
            self.most = max(self.most, memory(self.c))
            time.sleep(0.02)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.is_over = True
        self.join()


def give(c, blocks, pause=0.0):
    """Gives blocks to the client, and how long it took for each of the two calls"""
    given, chosen = [], []
    for it in blocks:
        t = time.time()
        said = c.engine("engine_newPayloadV4", it["executionPayload"], it["hashes"], it["root"], it["executionRequests"])
        given.append(time.time() - t)
        assert said["status"] == "VALID", said
        t = time.time()
        c.choose(it["executionPayload"]["blockHash"])
        chosen.append(time.time() - t)
        time.sleep(pause)
    return given, chosen


def ask(port, method, params):
    """What a new connection gets: how long it took, and "ok" or the error"""
    t = time.time()
    try:
        # Not read as JSON, since that would take this program longer than the client needs to write it
        status, body = drive.Port(port).post(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
        said = "ok" if status == 200 and b'"error":{' not in body[:200] else "%d %s" % (status, body[:200].decode(errors="replace"))
        if said != "ok" and status == 200:
            said = "%(code)d: %(message)s" % json.loads(body)["error"]
    except Exception as e:
        said = type(e).__name__
    return time.time() - t, said


class Crowd:
    """Callers who never stop asking. `questions` gives the method and what it needs, for the newest block's number."""

    def __init__(self, c, questions, callers):
        self.c, self.questions, self.is_over, self.said, self.light = c, questions, threading.Event(), [], []
        self.newest = int(c.public("eth_blockNumber"), 16)
        self.threads = [threading.Thread(target=self.much, args=(i,)) for i in range(callers)] + [threading.Thread(target=self.little)]

    def much(self, i):
        while not self.is_over.is_set():
            method, params = self.questions[i % len(self.questions)](self.newest)
            self.said.append((method, ask(self.c.public.number, method, params)[1]))
            i += 1

    def little(self):
        while not self.is_over.is_set():
            took, said = ask(self.c.public.number, "eth_blockNumber", [])
            self.light.append(took if said == "ok" else float("inf"))
            time.sleep(0.01)

    def __enter__(self):
        for it in self.threads:
            it.start()
        return self

    def __exit__(self, *_):
        self.is_over.set()
        for it in self.threads:
            it.join()


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("program")
    p.add_argument("--full", type=int, default=10, help="blocks with 2,857 transfers")
    p.add_argument("--logs", type=int, default=10, help="blocks with 6 MB of logs")
    p.add_argument("--slots", type=int, default=320, help="blocks that write 2,200 slots")
    p.add_argument("--chain", help="a file for the blocks")
    p.add_argument("--before", default="", help="what stands before the client's command, such as taskset -c 0-7")
    p.add_argument("--callers", type=int, default=24)
    p.add_argument("--steps", help="numbers of callers, with commas")
    p.add_argument("--only", help="kinds of calls, with commas")
    p.add_argument("--together", action="store_true", help="only all kinds together")
    p.add_argument("--pause", type=float, default=0.1, help="seconds between two blocks when all kinds are together")
    p.add_argument("--turns", type=int, default=5, help="how often the crowd comes and goes, for 10 blocks each")
    p.add_argument("--most", type=float)
    a = p.parse_args()
    program = os.path.abspath(a.program)
    with tempfile.TemporaryDirectory() as folder:
        for name in ("builder", "node"):
            os.mkdir(os.path.join(folder, name))
        begun = time.time()
        if a.chain and os.path.exists(a.chain):
            blocks, places = json.load(open(a.chain))
        else:
            blocks, places = made(program, folder + "/builder", ["full"] * a.full + ["logs"] * a.logs + ["slots"] * a.slots)
            if a.chain:
                json.dump([blocks, places], open(a.chain, "w"))
        print("%d blocks built in %.0f s" % (len(blocks), time.time() - begun))
        if a.before:
            with open(folder + "/run", "w") as f:
                f.write('#!/bin/sh\nexec %s %s "$@"\n' % (a.before, program))
            os.chmod(folder + "/run", 0o755)
            program = folder + "/run"
        c = drive.Client(program, folder + "/node")
        try:
            last = len(blocks) - 20 * a.turns - 8 * 12
            give(c, blocks[:last])
            everything = {"fromBlock": "0x1", "toBlock": "latest"}
            spin = {"from": drive.ME, "to": places[2], "gas": hex(2**24)}
            questions = {
                "logs that nobody has": lambda n: ("eth_getLogs", [everything | {"address": "0x" + "22" * 20}]),
                "all logs": lambda n: ("eth_getLogs", [everything]),
                "a few blocks' logs": lambda n: ("eth_getLogs", [{"fromBlock": hex(a.full + 2), "toBlock": hex(a.full + 3)}]),
                "gas price": lambda n: ("eth_gasPrice", []),
                "fees with percentiles": lambda n: ("eth_feeHistory", [hex(min(n, 1024)), "latest", [10, 50, 90]]),
                "a full block": lambda n: ("eth_getBlockByNumber", ["0x2", True]),
                "a full block's receipts": lambda n: ("eth_getBlockReceipts", ["0x2"]),
                "a proof 120 blocks back": lambda n: ("eth_getProof", [places[0], ["0x0"], hex(max(1, n - 120))]),
                "a call without an end": lambda n: ("eth_call", [spin, "latest"]),
                "an estimate": lambda n: ("eth_estimateGas", [{"from": drive.ME, "to": places[0], "data": "0x" + "33" * 32}]),
                "a block's traces": lambda n: ("debug_traceBlockByNumber", [hex(n), {"tracer": "callTracer"}]),
            }
            method, params = questions["logs that nobody has"](last)
            if a.only:
                questions = {name: questions[name] for name in a.only.split(",")}
            if a.steps:
                for name, question in questions.items():
                    c.kill()
                    c.start()
                    for callers in [0] + [int(n) for n in a.steps.split(",")]:
                        begun = time.time()
                        with Crowd(c, [question], callers) as crowd:
                            time.sleep(0.2)
                            took = []
                            for it in blocks[last : last + 5]:
                                took += give(c, [it], 0.05)[0]
                                crowd.newest += 1
                        last += 5
                        print("  %-24s %2d callers, %5.0f a second, newPayload %s" % (name, callers, len(crowd.said) / (time.time() - begun), shown(took)), flush=True)
                return
            print("%.0f MB of memory with %d blocks. Each call alone, and then %d callers of it while 8 blocks come:" % (memory(c), last, a.callers))
            took = give(c, blocks[last : last + 8], 0.1)[0]
            last += 8
            print("  %-24s %s newPayload %s" % ("nobody", " " * 60, shown(took)))
            for name, question in ({} if a.together else questions).items():
                # Anew, so that the memory is this call's
                c.kill()
                c.start()
                all = [ask(c.public.number, *question(last)) for _ in range(3)]
                before = memory(c)
                begun = time.time()
                with Peak(c) as peak, Crowd(c, [question], a.callers) as crowd:
                    time.sleep(0.3)
                    took = []
                    for it in blocks[last : last + 8]:
                        took += give(c, [it], 0.1)[0]
                        crowd.newest += 1
                last += 8
                print("  %-24s %7.1f ms, %-6s %5.0f a second, memory %4.0f to %4.0f MB, others at most %6.1f ms, newPayload %s" % (
                    name, 1000 * sorted(t for t, _ in all)[1], all[0][1][:6], len(crowd.said) / (time.time() - begun), before, peak.most, 1000 * max(crowd.light), shown(took)))
            # Callers that hang up
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
            for _ in range(a.callers):
                with socket.create_connection(("127.0.0.1", c.public.number)) as s:
                    s.sendall(b"POST / HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                    time.sleep(0.005)
            print("%d callers asked and hung up; the next one waited %.1f ms for the chain ID" % (a.callers, 1000 * ask(c.public.number, "eth_chainId", [])[0]))
            alone, beside, said, light, most, crowded = ([], []), ([], []), [], [], 0, 0
            for turn in range(a.turns):
                one, two = give(c, blocks[last : last + 10], a.pause)
                alone[0].extend(one), alone[1].extend(two)
                with Peak(c) as peak, Crowd(c, list(questions.values()), a.callers) as crowd:
                    begun = time.time()
                    time.sleep(0.5)
                    for it in blocks[last + 10 : last + 20]:
                        one, two = give(c, [it], a.pause)
                        beside[0].extend(one), beside[1].extend(two)
                        crowd.newest += 1
                crowded += time.time() - begun
                last += 20
                said, light, most = said + crowd.said, light + crowd.light, max(most, peak.most)
            for name, took in (("alone", alone), ("beside %d callers who never stop" % a.callers, beside)):
                print("the consensus client %s:\n  newPayload        %s\n  forkchoiceUpdated %s" % (name, *map(shown, took)))
            print("  a block number for somebody else: %s\n  memory at most %.0f MB" % (shown(light), most))
            print("  the crowd got %.1f answers a second, of them %.1f without an error" % (len(said) / crowded, sum(what == "ok" for _, what in said) / crowded))
            count = {}
            for it in said:
                count[it] = count.get(it, 0) + 1
            for (method, what), n in sorted(count.items()):
                print("  %5d %s: %s" % (n, method, what[:120]))
            longest = 1000 * max(beside[0] + beside[1])
            if a.most is not None and longest > a.most:
                sys.exit("the consensus client waited %.0f ms, more than %.0f" % (longest, a.most))
        finally:
            c.kill()


if __name__ == "__main__":
    main()
