#!/usr/bin/env python3
"""A block that calls as many accounts with long codes as fit into it. Only Linux tells how much memory it takes:

    tools/many-codes.py FOLDER NAME=KIND:PROGRAM... [--accounts 22500] [--size 24576] [--same] [--blocks 5] [--cpus FIRST-LAST]
        [--new] [--cold]

KIND is ethblood or rattle. The first program builds the blocks and has to be ethblood. Each block calls all accounts once, with the least
that a call costs, so 22,500 of them need 60 million gas. With --new the blocks are of Amsterdam, where it is 19,500, and come with their lists of
accesses. Every account has a code of its own, or all have the same with --same. A program
that keeps some in memory between two calls has them after the first block. With --cold the system forgets the program's files before each block (Linux). This prints for each block how long `newPayload` took, and how much
memory the process had before it and at most while it ran, with the pages of files that it has mapped, and without them after it. The first state is a file of 50 KB for each account."""
import argparse
import glob
import importlib.util
import json
import os
import shutil
import signal
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("chains", HERE + "/random-chains.py")
chains = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chains)
import drive

CALLER, FIRST = 0xCA11, 0xC0DE << 32
# The methods of the Engine API for a payload to build, to get and to run
OLD = "engine_forkchoiceUpdatedV3", "engine_getPayloadV5", "engine_newPayloadV4"
NEW = "engine_forkchoiceUpdatedV4", "engine_getPayloadV6", "engine_newPayloadV5"
# to = calldata[0], count = calldata[1]; loop: call(gas, to, 0, 0, 0, 0, 0); to += 1; count -= 1; until count = 0
CALLS = "5f356020355b5f5f5f5f5f865af1509060010190600190038060055700"
ZERO = "0x" + "00" * 32
MOST_GAS = 1 << 24


def write_genesis(path, accounts, size, is_same, is_new):
    with open(drive.NEWER if is_new else drive.GENESIS) as f:
        genesis = json.load(f)
    genesis["alloc"]["%040x" % CALLER] = {"balance": "0x0", "nonce": "0x1", "code": "0x" + CALLS}
    text = json.dumps(genesis)
    cut = text.index('"alloc": {') + len('"alloc": {')
    with open(path, "w") as f:
        f.write(text[:cut])
        for i in range(accounts):
            # The first byte is a STOP, and the next ones say whose code it is.
            code = b"\0" + (0 if is_same else i).to_bytes(4, "big") + bytes([0x5B, 0x60, 0x01]) * ((size - 5) // 3)
            f.write('"%040x":{"balance":"0x0","nonce":"0x1","code":"0x%s"},' % (FIRST + i, code.ljust(size, b"\0").hex()))
        f.write(text[cut:])


def memory(pid):
    """What the process has now and had at most, in MB, with the pages of its files, and what is its own of that now"""
    if not os.path.exists("/proc/self/status"):
        return [0, 0, 0]
    with open("/proc/%d/status" % pid) as f:
        all = dict(line.split(":", 1) for line in f)
    return [int(all[name].split()[0]) / 1024 for name in ("VmRSS", "VmHWM", "RssAnon")]


def forget(folder):
    """Takes all files of a folder out of the system's memory, but for what is mapped"""
    for name in glob.glob(folder + "/**", recursive=True):
        if os.path.isfile(name):
            with open(name, "rb") as f:
                os.fsync(f.fileno())
                os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def head_of(hash):
    return {"headBlockHash": hash, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}


def build(client, accounts, blocks, is_new):
    choose, get, _ = NEW if is_new else OLD
    each, start = (3056, 2000) if is_new else (2655, 1)
    head, out, nonce = client.public("eth_getBlockByNumber", "0x0", False)["hash"], [], 0
    for number in range(1, blocks + 1):
        calls, at, last = [], 0, nonce
        while at < accounts:
            count = min(accounts - at, (MOST_GAS - 30_000) // each)
            data = (FIRST + at).to_bytes(32, "big") + count.to_bytes(32, "big")
            calls.append(("eth_sendRawTransaction", drive.transaction(nonce, CALLER.to_bytes(20, "big"), 0, data, min(MOST_GAS, 30_000 + count * each))))
            at, nonce = at + count, nonce + 1
        for said in client.many(calls):
            assert not isinstance(said, chains.Error), said
        want = {"timestamp": hex(start + 12 * number), "prevRandao": ZERO, "suggestedFeeRecipient": "0x" + "44" * 20, "withdrawals": [], "parentBeaconBlockRoot": ZERO}
        if is_new:
            want |= {"slotNumber": hex(number), "targetGasLimit": hex(60_000_000)}
        got = client.engine(get, client.engine(choose, head_of(head), want)["payloadId"])
        payload = got["executionPayload"]
        assert len(payload["transactions"]) == nonce - last, (len(payload["transactions"]), "of", nonce - last)
        assert int(payload["gasUsed"], 16) > accounts * 2600, payload["gasUsed"]
        out.append((payload["blockHash"], [payload, [], ZERO, got["executionRequests"]]))
        head = give(client, *out[-1], is_new)[0]
    return out


def give(client, hash, params, is_new):
    choose, _, run = NEW if is_new else OLD
    begin = time.perf_counter()
    said = client.engine(run, *params)
    took = 1000 * (time.perf_counter() - begin)
    assert said["status"] == "VALID", said
    said = client.engine(choose, head_of(hash), None)
    assert said["payloadStatus"]["status"] == "VALID", said
    return hash, took


def main():
    parser = argparse.ArgumentParser(usage=__doc__)
    parser.add_argument("folder")
    parser.add_argument("programs", nargs="+")
    parser.add_argument("--accounts", type=int)
    parser.add_argument("--size", type=int, default=24_576)
    parser.add_argument("--same", action="store_true")
    parser.add_argument("--blocks", type=int, default=5)
    parser.add_argument("--cpus")
    parser.add_argument("--new", action="store_true")
    parser.add_argument("--cold", action="store_true")
    s = parser.parse_args()
    s.accounts = s.accounts or (19_500 if s.new else 22_500)
    if s.cpus:
        first, _, last = s.cpus.partition("-")
        os.sched_setaffinity(0, range(int(first), int(last or first) + 1))
    os.makedirs(s.folder, exist_ok=True)
    genesis = s.folder + "/genesis.json"
    write_genesis(genesis, s.accounts, s.size, s.same, s.new)
    blocks = None
    for one in s.programs:
        name, rest = one.split("=", 1)
        for turn in ("build", "measure") if blocks is None else ("measure",):
            folder = "%s/%s-%s" % (s.folder, name, turn)
            shutil.rmtree(folder, ignore_errors=True)
            client = chains.Client(*rest.split(":", 1), genesis, folder)
            try:
                assert client.start(1800), client.said
                if turn == "build":
                    blocks = build(client, s.accounts, s.blocks, s.new)
                    gas = int(blocks[0][1][0]["gasUsed"], 16)
                    print("%d accounts with %s of %d bytes, %.1f million gas" % (s.accounts, "the same code" if s.same else "codes", s.size, gas / 1e6), flush=True)
                    continue
                time.sleep(3)
                for number, block in enumerate(blocks, 1):
                    if s.cold:
                        forget(folder)
                    if os.path.exists("/proc/self/clear_refs"):
                        with open("/proc/%d/clear_refs" % client.process.pid, "w") as f:
                            f.write("5")
                    before = memory(client.process.pid)[0]
                    took = give(client, *block, s.new)[1]
                    print("%-10s block %d: %7.1f ms, %6.0f MB before, %6.0f at most, %6.0f of its own now" % (name, number, took, before, *memory(client.process.pid)[1:]), flush=True)
                    time.sleep(1)
            finally:
                client.end(signal.SIGKILL)
                shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
