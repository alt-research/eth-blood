#!/usr/bin/env python3
"""Whether the client needs more memory the longer it runs: memory.py PROGRAM [--blocks 10000] [--each 500] [--node] [--same]
                                                                       [--transactions 12]

Has the client build one block after the other as fast as it can, with a dozen transactions each or as many as it is told: transfers to new
accounts, contracts, new slots, logs. Each block becomes the head, 32 blocks later safe and 64 blocks later final, and one of 50 gets a
sibling that stays outside. Meanwhile somebody asks for blocks, receipts, logs, fees, calls, proofs and the newest state. So a day of blocks
takes a few minutes. Prints memory and disk after each EACH blocks. With --node, the client listens for other nodes, and keeps more states
for them then. The client has the hashes of the newest state's trie in memory, so it needs more with each new account and slot. And the
database holds what is new until that is 128 MB, and then writes a file. With --same, all blocks use the
same thousand of them, and then nothing may grow. It fails if the last third needs more than a tenth above the most of the second third."""
import argparse
import os
import random
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
import crowd
import drive

# sstore(calldata[0], 1), and a log with 64 bytes of memory
RUN = bytes.fromhex("60015f3555" "60405fa0" "00")


def memory(pid):
    """What the process has for itself, in MB, without what it reads from files"""
    try:
        with open("/proc/%d/status" % pid) as f:
            return next(int(line.split()[1]) for line in f if line.startswith("RssAnon")) / 1024
    except FileNotFoundError:
        return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout) / 1024


def disk(folder):
    return sum(os.path.getsize(os.path.join(d, name)) for d, _, names in os.walk(folder) for name in names) / 1e6


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("program")
    p.add_argument("--blocks", type=int, default=10_000)
    p.add_argument("--each", type=int, default=500)
    p.add_argument("--node", action="store_true")
    p.add_argument("--same", action="store_true")
    p.add_argument("--transactions", type=int, default=12)
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    dice = random.Random(a.seed)
    # One of a thousand numbers, or a new one
    some = lambda size: drive.keccak(dice.randrange(1000).to_bytes(2, "big"))[:size] if a.same else dice.randbytes(size)
    if a.node:
        drive.Client.more = ["--listen", "127.0.0.1:%d" % drive.free_port(), "--discovery", "off"]
    with tempfile.TemporaryDirectory(prefix="ethblood-memory-") as folder:
        c = drive.Client(a.program, folder)
        try:
            head, at = c.first()
            me = bytes.fromhex(drive.ME[2:])
            place = drive.keccak(drive.rlp([me, 0]))[12:]
            create = b"\x60" + bytes([len(RUN)]) + b"\x80\x60\x09\x5f\x39\x5f\xf3" + RUN
            c.public("eth_sendRawTransaction", drive.transaction(0, b"", data=create, gas=300_000))
            nonce, chain, seen, begin, last = 1, [head], [], time.time(), time.time()
            at += 12
            head = c.make(head, at)["executionPayload"]["blockHash"]
            chain.append(head)
            assert c.public("eth_getCode", drive.hexed(place), "latest") == drive.hexed(RUN)
            print("  blocks  memory    disk  a block")
            for number in range(2, a.blocks + 1):
                sent = []
                for _ in range(dice.randint(a.transactions * 2 // 3, a.transactions * 4 // 3)):
                    if dice.random() < 0.4:
                        sent.append(crowd.signed(nonce, some(20)))
                    else:
                        sent.append(crowd.signed(nonce, place, data=some(32), gas=100_000, value=0))
                    nonce += 1
                for raw in sent:
                    hash = c.public("eth_sendRawTransaction", raw)
                at += 12
                if number % 50 == 0:
                    c.unchosen(head, at + 1)
                built = c.build(head, at)["executionPayload"]
                assert len(built["transactions"]) == len(sent), (number, len(built["transactions"]), len(sent))
                head = built["blockHash"]
                chain.append(head)
                chain = chain[-65:]
                c.choose(head, safe=chain[-33] if len(chain) > 32 else drive.ZERO, finalized=chain[0] if len(chain) > 64 else drive.ZERO)
                c.public("eth_getBlockByNumber", "latest", True)
                if sent:
                    assert c.public("eth_getTransactionReceipt", hash)["blockHash"] == head
                c.public("eth_getBalance", drive.ME, "latest")
                c.public("eth_call", {"to": drive.hexed(place), "input": drive.hexed(dice.randbytes(32))}, "latest")
                c.engine("eth_syncing")
                if number % 10 == 0:
                    c.public("eth_getLogs", {"fromBlock": hex(max(0, number - 20)), "toBlock": hex(number), "address": drive.hexed(place)})
                    c.public("eth_feeHistory", "0x14", "latest", [10, 50, 90])
                    c.public("eth_getProof", drive.hexed(place), [drive.hexed(dice.randbytes(32))], "latest")
                if number % a.each == 0:
                    seen.append(memory(c.process.pid))
                    print("%8d %5.0f MB %4.0f MB  %4.1f ms" % (number, seen[-1], disk(folder), 1000 * (time.time() - last) / a.each), flush=True)
                    last = time.time()
        finally:
            c.kill()
        third = len(seen) // 3
        if not third:
            print("too few blocks to say anything about the memory")
            return
        before, after = max(seen[third : 2 * third]), max(seen[2 * third :])
        print("%d blocks in %.0f s. The most memory in the second third %.0f MB, in the last third %.0f MB" % (a.blocks, time.time() - begin, before, after))
        sys.exit(after > 1.1 * before)


if __name__ == "__main__":
    main()
