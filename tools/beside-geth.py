#!/usr/bin/env python3
"""Asks ethblood and Geth the same about the same random chain: traces, access lists, simulated blocks, calls.

    tools/beside-geth.py ETHBLOOD [--amsterdam] [--seed 1] [--blocks 40] [--questions 400] [--examples FOLDER] [--folder FOLDER] [--name NAME]

Geth runs in a container of its official image, in a network NAME of its own, with its ports on 127.0.0.1 only. ethblood builds a chain that both then have: random
programs, the workers of `tools/random-chains.py`, and transactions of all types to them. The two answers have to be the same in every
field, and errors in their numbers too. Where only the words of an error differ, that is counted apart.
Both answers to each such question are in FOLDER/different.jsonl.

With `--amsterdam` that fork comes after about a third of the blocks, so that the questions go to both sides of it. Messages have more gas then.

`--examples` is the folder `tests` of execution-apis: its accounts are in the first block as well, and the requests of its examples go
to both. Their own answers follow the rules of later forks, so only the two clients are compared.
"""
import argparse
import collections
import importlib.util
import json
import os
import random
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive  # noqa: E402
from drive import CHAIN, ZERO, Port, hexed, keccak, rewards, rlp, sign  # noqa: E402

spec = importlib.util.spec_from_file_location("random_chains", os.path.join(os.path.dirname(os.path.abspath(__file__)), "random-chains.py"))
chains = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chains)

# A trace can have 1,024 calls inside each other, and each takes two levels here.
sys.setrecursionlimit(20_000)

IMAGE = "ethereum/client-go:v1.17.12"
PROGRAMS = 48
# How much gas transactions and calls have. In Amsterdam a new slot takes 100,000, and what is over 16,777,216 is for new state only.
GAS, CALL_GAS = [100_000, 500_000, 2_000_000], [21_000, 30_000, 100_000, 1_000_000, 10_000_000]
# What ethblood gives a call for anything but new state. In Osaka that is all. In Amsterdam it has 150 million more for new state, while Geth
# gives a call its 200 million for everything. So there each call names its gas, and all calls of a simulation have no more than this together.
WORK = 50_000_000
PROGRAM = 0xD00D000000000000000000000000000000000000
# The deposit contract of the main network, and another one that a network may name instead. Both write logs of deposits.
DEPOSITS = ["0x00000000219ab540356cbb839cbe05303d7705fa", "0x7f02c3e3c98b133055b8b348b2ac625669ed295d"]
CREATED = 0xC0DE


# Random programs. What an opcode takes is mostly pushed first, so that many of them get far, and some fail in every way there is.


def push(n):
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x5F + len(b)]) + b


def small(dice):
    return dice.choice([0, 0, 1, 31, 32, 33, 64, 100, dice.randrange(300), dice.randrange(5000)])


def any_word(dice):
    return dice.choice([0, 1, 2, 7, 2**255, 2**256 - 1, dice.randrange(2**64), dice.randrange(2**256), dice.randrange(100)])


def some_address(dice):
    return dice.choice(
        [PROGRAM | dice.randrange(PROGRAMS)] * 4
        + [chains.WORKER | dice.randrange(4), chains.PLAIN | dice.randrange(8), dice.randrange(1, 0x13), 0x100, dice.randrange(2**160)]
        + [int(chains.address_of(dice.choice(chains.AUTHORITIES + chains.SENDERS)), 16)]
    )


def program(dice, size, deep=0):
    out = b""
    for _ in range(size):
        out += piece(dice, deep)
    return out + dice.choice([b"", b"\x00", push(small(dice)) + push(small(dice)) + b"\xf3", push(small(dice)) + push(small(dice)) + b"\xfd", b"\xfe"])


def piece(dice, deep):
    what = dice.randrange(100)
    p = lambda *words: b"".join(push(w) for w in reversed(words))
    if what < 14:
        op = dice.choice([1, 2, 3, 4, 5, 6, 7, 10, 11, 0x10, 0x11, 0x12, 0x13, 0x14, 0x16, 0x17, 0x18, 0x1A, 0x1B, 0x1C, 0x1D])
        return p(any_word(dice), any_word(dice)) + bytes([op, 0x50])
    if what < 18:
        return p(any_word(dice), any_word(dice), any_word(dice)) + bytes([dice.choice([8, 9]), 0x50])
    if what < 23:
        return p(any_word(dice)) + bytes([dice.choice([0x15, 0x19, 0x1E, 0x35, 0x40, 0x49]), dice.choice([0x50, 0x50, 0x55])])
    if what < 30:
        op = dice.choice([0x30, 0x32, 0x33, 0x34, 0x36, 0x38, 0x3A, 0x3D, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x4A, 0x58, 0x59, 0x5A])
        return bytes([op]) + push(dice.randrange(12)) + b"\x55" if dice.random() < 0.5 else bytes([op, 0x50])
    if what < 36:
        return p(small(dice), small(dice)) + b"\x20" + push(dice.randrange(12)) + b"\x55"
    if what < 44:
        return p(dice.randrange(12)) + b"\x54" + (b"\x50" if dice.random() < 0.6 else push(1) + b"\x01" + push(dice.randrange(12)) + b"\x55")
    if what < 51:
        return p(dice.randrange(12), dice.choice([0, 0, 1, any_word(dice)])) + b"\x55"
    if what < 54:
        return p(dice.randrange(6), any_word(dice)) + b"\x5d" + push(dice.randrange(6)) + b"\x5c\x50"
    if what < 60:
        return p(small(dice), any_word(dice)) + bytes([dice.choice([0x52, 0x53])]) + p(small(dice)) + b"\x51\x50"
    if what < 65:
        op = dice.choice([0x37, 0x39, 0x5E, 0x3E])
        return p(small(dice), small(dice) if op != 0x3E else dice.choice([0, 0, 1]), small(dice) if op != 0x3E else dice.choice([0, 0, 1, 32])) + bytes([op])
    if what < 69:
        op = dice.choice([0x31, 0x3B, 0x3F])
        return p(some_address(dice)) + bytes([op, 0x50])
    if what < 71:
        return p(some_address(dice), small(dice), small(dice), small(dice)) + b"\x3c"
    if what < 76:
        many = dice.randrange(5)
        return p(small(dice), small(dice), *(any_word(dice) for _ in range(many))) + bytes([0xA0 + many])
    if what < 90:
        op = dice.choice([0xF1, 0xF1, 0xF1, 0xF2, 0xF4, 0xF4, 0xFA])
        value = [dice.choice([0, 0, 1, 10**15, 10**30])] if op in (0xF1, 0xF2) else []
        gas = dice.choice([0, 700, 3000, 21000, 100_000, 2**60])
        size = dice.choice([0, 32, 96, 128, 160, 192, 213, 288, small(dice)])
        after = dice.choice([b"\x50", b"\x50\x3d" + push(0) * 2 + b"\x3e", push(dice.randrange(12)) + b"\x55"])
        if dice.random() < 0.2:
            # Much input out of the middle of a memory that has more, and all of that is filled with the code from different places
            size = dice.choice([1024, 1025, 1344, 1536, 3000])
            fill = b"".join(p(at, dice.randrange(40), 200) + b"\x39" for at in range(0, 3400, 200))
            return fill + p(gas, some_address(dice), *value, dice.randrange(300), size, small(dice), dice.choice([0, 64, 2000])) + bytes([op]) + after
        return p(gas, some_address(dice), *value, small(dice), size, small(dice), dice.choice([0, 32, 64])) + bytes([op]) + after
    if what < 94 and deep < 2:
        start = first_code(dice, deep + 1)
        salted = dice.random() < 0.5
        out = b""
        for at in range(0, len(start), 32):
            out += p(at, int.from_bytes(start[at : at + 32].ljust(32, b"\0"), "big")) + b"\x52"
        out += p(dice.choice([0, 0, 1, 10**30]), 0, len(start), *([dice.randrange(2)] if salted else [])) + bytes([0xF5 if salted else 0xF0])
        if dice.random() < 0.5:
            return out + b"\x50"
        return out + push(0) * 5 + b"\x85" + push(dice.choice([5000, 100_000])) + b"\xf1\x50\x50"
    if what < 95:
        return p(some_address(dice)) + b"\xff"
    if what < 97:
        # Jumps over two bytes, mostly to the right place
        return b"\x58" + push(dice.choice([7, 7, 7, 6])) + b"\x01" + b"\x56\xfe\xfe\x5b" if dice.random() < 0.8 else b"\x5b\x5a\x50"
    if what < 98:
        if dice.random() < 0.6:
            # Those of Amsterdam, with something on the stack for them
            op = dice.choice([0x4B, 0xE6, 0xE7, 0xE8])
            return push(1) * dice.choice([3, 17, 20]) + bytes([op] + [dice.choice([0, 1, 0x80, 0x81, 0x5B, 0x8F, dice.randrange(256)])] * (op != 0x4B)) + b"\x50"
        return bytes([dice.choice([0x01, 0x50, 0x80, 0x90, 0x9F, 0x0C, 0x21, 0xEF, 0xFE, 0x5B, 0x4B])])
    if what < 99:
        return b"\x5a" * dice.choice([1, 16, 1025])
    return p(2**64, 1) + dice.choice([b"\x20\x50", b"\x52", b"\x53"])


def first_code(dice, deep=0):
    """What makes a contract, mostly"""
    run = dice.choice([program(dice, dice.randrange(5), deep + 1), b"\x33\xff", b"\xef\x01", b""])
    way = dice.randrange(10)
    if way == 0:
        return program(dice, 5, deep + 1)
    if way == 1:
        return push(dice.choice([24577, 60000])) + b"\x5f\xf3"
    store = b"\x34\x60\x01\x55" if dice.random() < 0.5 else b""
    size = len(run).to_bytes(2, "big")
    return store + b"\x61" + size + b"\x80\x61" + (len(store) + 12).to_bytes(2, "big") + b"\x5f\x39\x5f\xf3" + run


def teller():
    """Writes the log of a deposit, whose amount is what it got."""
    out = b"\x34" + push(328) + b"\x52"
    for at, x in ((0, 160), (32, 256), (64, 320), (96, 384), (128, 512), (160, 48), (256, 32), (320, 8), (384, 96), (512, 8)):
        out += push(x) + push(at) + b"\x52"
    topic = keccak(b"DepositEvent(bytes,bytes,bytes,bytes,bytes)")
    return out + b"\x7f" + topic + push(576) + b"\x5f\xa1\x00"


def genesis(dice, examples, amsterdam):
    out = chains.genesis(dice)
    if amsterdam:
        with open(drive.NEWER) as f:
            newer = json.load(f)
        out["alloc"] = newer["alloc"] | out["alloc"]
        out["config"]["blobSchedule"]["amsterdam"] = newer["config"]["blobSchedule"]["amsterdam"]
        out["config"]["amsterdamTime"] = int(out["timestamp"], 16) + amsterdam
    out["config"] = {k: v for k, v in out["config"].items() if not k.startswith("bpo")}
    if examples:
        with open(examples + "/genesis.json") as f:
            for who, it in json.load(f)["alloc"].items():
                out["alloc"].setdefault(who.removeprefix("0x"), it)
    out["config"]["depositContractAddress"] = dice.choice(DEPOSITS)
    for who in DEPOSITS:
        out["alloc"][who[2:]] = {"nonce": "0x1", "balance": "0x0", "code": hexed(teller())}
    for i in range(PROGRAMS):
        slots = {"0x%064x" % dice.randrange(12): "0x%064x" % dice.randrange(1, 2**32) for _ in range(4)}
        code = program(dice, dice.randrange(1, 30))
        out["alloc"]["%040x" % (PROGRAM | i)] = {"nonce": "0x1", "balance": hex(10**18), "code": hexed(code), "storage": slots}
    return out


def transaction(dice, key, nonce, tried):
    if dice.random() < 0.35:
        return chains.new_transaction(dice, key, nonce, tried)
    to, data = (PROGRAM | dice.randrange(PROGRAMS)).to_bytes(20, "big"), dice.randbytes(dice.choice([0, 4, 32, 100]))
    if dice.random() < 0.15:
        to, data = b"", first_code(dice)
    elif dice.random() < 0.1:
        to = bytes.fromhex(dice.choice(DEPOSITS)[2:])
    body = [CHAIN, nonce, 1, 10**11, dice.choice(GAS), to, dice.choice([0, 0, 1, 10**17]), data, []]
    return chains.signed(2, body, key)


# The clients


class Geth:
    def __init__(self, genesis_file, folder, name, gas_cap=WORK, sockets=False):
        self.name, self.folder = name, folder
        engine, public, self.sockets = drive.free_port(), drive.free_port(), drive.free_port() if sockets else 0
        self.key = b"\x42" * 32
        os.makedirs(folder)
        with open(folder + "/jwt.hex", "w") as f:
            f.write(self.key.hex())
        with open(genesis_file) as f, open(folder + "/genesis.json", "w") as g:
            g.write(f.read())
        me = ["--user", "%d:%d" % (os.getuid(), os.getgid()), "-v", folder + ":/data"]
        subprocess.run(["docker", "run", "--rm", *me, IMAGE, "init", "--datadir", "/data/geth", "--state.scheme", "hash", "/data/genesis.json"], check=True, capture_output=True)
        subprocess.run(["docker", "network", "create", name], check=True, capture_output=True)
        command = ["docker", "run", "-d", "--rm", "--name", name, "--network", name, "--cpus", "4", *me]
        command += ["-p", "127.0.0.1:%d:8546" % self.sockets] if sockets else []
        command += ["-p", "127.0.0.1:%d:8551" % engine, "-p", "127.0.0.1:%d:8545" % public, IMAGE, "--datadir", "/data/geth"]
        command += ["--ws", "--ws.addr", "0.0.0.0", "--ws.api", "eth"] if sockets else []
        command += ["--networkid", str(CHAIN), "--nodiscover", "--maxpeers", "0", "--nat", "none", "--syncmode", "full", "--gcmode", "archive"]
        command += ["--state.scheme", "hash", "--http", "--http.addr", "0.0.0.0", "--http.vhosts", "*", "--http.api", "eth,debug,net,web3,txpool"]
        command += ["--authrpc.addr", "0.0.0.0", "--authrpc.vhosts", "*", "--authrpc.jwtsecret", "/data/jwt.hex", "--rpc.txfeecap", "0", "--rpc.gascap", str(gas_cap)]
        subprocess.run(command, check=True, capture_output=True)
        for _ in range(100):
            self.engine, self.public = Port(engine, self.key), Port(public)
            try:
                self.public("eth_chainId")
                self.engine("eth_chainId")
                return
            except (OSError, AssertionError, drive.http.client.HTTPException):
                time.sleep(0.2)
        raise SystemExit("Geth doesn't answer")

    def stop(self):
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        subprocess.run(["docker", "network", "rm", self.name], capture_output=True)


def grow(blood, geth, q, dice, many):
    """Has ethblood build blocks, and gives them to Geth."""
    nonces, tried = collections.Counter(), collections.Counter()
    head, at = blood.first()
    calls = []
    for _ in range(many):
        q.ask("rules of the network", "eth_config")
        for _ in range(dice.randrange(1, 12)):
            key = dice.choice(chains.SENDERS)
            raw = transaction(dice, key, nonces[key], tried)
            if raw[0] == 3:
                continue
            answer = blood.public.full("eth_sendRawTransaction", hexed(raw))
            nonces[key] += "result" in answer
        for who in chains.AUTHORITIES:
            tried[who] = int(blood.public("eth_getTransactionCount", chains.address_of(who), "latest"), 16)
        at += dice.choice([1, 12, 12, 24])
        gifts = [{"index": hex(at), "validatorIndex": "0x1", "address": "0x%040x" % (chains.PLAIN | dice.randrange(8)), "amount": hex(dice.randrange(10**9))}]
        built = blood.make(head, at, gifts if dice.random() < 0.5 else [])
        payload = built["executionPayload"]
        head = payload["blockHash"]
        status = geth.engine("engine_newPayloadV5" if "slotNumber" in payload else "engine_newPayloadV4", payload, built["hashes"], built["root"], built["executionRequests"])
        assert status["status"] == "VALID", status
        out = geth.engine("engine_forkchoiceUpdatedV3", {"headBlockHash": head, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}, None)
        assert out["payloadStatus"]["status"] == "VALID", out
        for who in chains.SENDERS:
            nonces[who] = int(blood.public("eth_getTransactionCount", chains.address_of(who), "latest"), 16)
        calls += payload["transactions"]
        q.deposits += built["executionRequests"][:1] != [] and built["executionRequests"][0].startswith("0x00")
    q.ask("rules of the network", "eth_config")
    return calls


def ask_pools(q, dice):
    """Sends both the same transactions, some of which others have to come before, and asks what waits."""
    ask = lambda method, *params: q.ask("transactions that wait", method, *params)
    ask("txpool_content")
    ask("txpool_inspect")
    for key in chains.SENDERS:
        who = chains.address_of(key)
        first = int(q.blood.public("eth_getTransactionCount", who, "latest"), 16)
        for i in dice.sample(range(6), 4):
            body = [CHAIN, first + i, dice.randrange(1, 9), 10**11, 100_000, dice.randbytes(20), 1, dice.randbytes(dice.randrange(40)), []]
            raw = hexed(chains.signed(2, body, key))
            assert q.blood.public("eth_sendRawTransaction", raw) == q.geth.public("eth_sendRawTransaction", raw)
        ask("txpool_contentFrom", who)
    # Geth moves them to those that a block can take a little later.
    time.sleep(1)
    for who in [*map(chains.address_of, chains.SENDERS), "0x" + "77" * 20]:
        ask("txpool_contentFrom", who)
    for method in ("txpool_status", "txpool_content", "txpool_inspect"):
        ask(method)
    ask("txpool_contentFrom")
    ask("txpool_contentFrom", "0x12")


# What is asked


DERIVED = ("hash", "blockHash", "parentHash", "stateRoot", "receiptsRoot", "transactionsRoot", "transactionHash", "size")


def first_difference(a, b, at=""):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a == b:
        return None
    if type(a) is not type(b):
        return "%s: %s against %s" % (at, json.dumps(a)[:200], json.dumps(b)[:200])
    if isinstance(a, dict):
        # What is only a hash of the rest says least.
        for k in sorted(set(a) | set(b), key=lambda k: (k in DERIVED, k)):
            if k not in a or k not in b:
                return "%s.%s: %s" % (at, k, "missing here: " + json.dumps(b[k])[:200] if k not in a else "too much here: " + json.dumps(a[k])[:200])
            found = first_difference(a[k], b[k], "%s.%s" % (at, k))
            if found:
                return found
        return None
    if isinstance(a, list):
        for i in range(min(len(a), len(b))):
            found = first_difference(a[i], b[i], "%s[%d]" % (at, i))
            if found:
                return found
        return None if len(a) == len(b) else "%s: %d items against %d" % (at, len(a), len(b))
    return None if a == b else "%s: %s against %s" % (at, json.dumps(a)[:200], json.dumps(b)[:200])


def parts_of(v, at=()):
    """The ways to all parts of a value, but not to those at the top"""
    for k, x in v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ():
        if at:
            yield at + (k,)
        yield from parts_of(x, at + (k,))


def without(v, way):
    if len(way) == 1:
        return {k: x for k, x in v.items() if k != way[0]} if isinstance(v, dict) else v[: way[0]] + v[way[0] + 1 :]
    if isinstance(v, dict):
        return {k: without(x, way[1:]) if k == way[0] else x for k, x in v.items()}
    return [without(x, way[1:]) if i == way[0] else x for i, x in enumerate(v)]


def much_input(v):
    """How many calls within others are in a trace with more than 1 KiB of input, which ethblood reads in their caller's memory"""
    if isinstance(v, list):
        return sum(map(much_input, v))
    if not isinstance(v, dict):
        return 0
    inner = v.get("calls", [])
    return sum(len(it.get("input", "")) > 2050 and it.get("type") not in ("CREATE", "CREATE2") for it in inner) + much_input(inner) + much_input(v.get("result"))


class Questions:
    def __init__(self, blood, geth, shown, folder):
        self.blood, self.geth, self.shown, self.folder = blood, geth, shown, folder
        self.counts = collections.defaultdict(collections.Counter)
        self.printed = collections.Counter()
        self.nobody = self.endless = self.much = self.deposits = 0

    def both(self, method, *params):
        """The answers of both, of what kind they are, and what is different"""
        try:
            a = self.blood.public.full(method, *params)
        except (OSError, drive.http.client.HTTPException):
            raise SystemExit("ethblood hung up at %s %s" % (method, json.dumps(params)))
        if "still changes after" in a.get("error", {}).get("message", ""):
            # Geth goes on with such a one until its time is up. Two of them are enough to see that.
            self.endless += 1
            if self.endless > 2:
                return a, None, "not asked", None
        b = self.geth.public.full(method, *params)
        self.leave_out_nobody(b.get("result"))
        if method == "txpool_content" and "result" in b:
            # Geth writes the accounts with capitals here, and nowhere else.
            b["result"] = {name: {who.lower(): it for who, it in all.items()} for name, all in b["result"].items()}
        if method == "eth_feeHistory" and "result" in b:
            first = int(b["result"]["oldestBlock"], 16)
            b["result"]["reward"] = [
                rewards(self.geth.public("eth_getBlockByNumber", hex(first + i), False), self.geth.public("eth_getBlockReceipts", hex(first + i)), params[2])
                for i in range(len(b["result"]["gasUsedRatio"]))
            ]
        found, kind = None, "same"
        if ("error" in a) != ("error" in b):
            kind, found = "different", "%s against %s" % (json.dumps(a.get("error", "an answer"))[:300], json.dumps(b.get("error", "an answer"))[:300])
        elif "error" in a:
            kind = "same error"
            x, y = a["error"], b["error"]
            if y["message"] == "request timed out":
                kind, found = "other words", "%s against %s" % (x, y)
            elif x["code"] != y["code"] or x.get("data") != y.get("data"):
                kind, found = "different", "%s against %s" % (x, y)
            elif x["message"] != y["message"]:
                kind, found = "other words", "%s against %s" % (x["message"], y["message"])
        else:
            found = first_difference(a["result"], b["result"])
            if found:
                kind = "different"
        return a, b, kind, found

    def ask(self, what, method, *params):
        a, b, kind, found = self.both(method, *params)
        self.counts[what][kind] += 1
        self.much += much_input(b.get("result")) if b else 0
        if found:
            self.printed[what, kind] += 1
            with open(self.folder + "/different.jsonl", "a") as f:
                f.write(json.dumps({"what": what, "kind": kind, "method": method, "params": params, "ethblood": a, "geth": b}) + "\n")
            if self.printed[what, kind] <= self.shown:
                if kind == "different":
                    params, found = self.smaller(method, params, found)
                print("%s %s: %s\n    %s %s" % (kind.upper(), what, found, method, json.dumps(params)[:2000]), flush=True)
        return b

    def smaller(self, method, params, found, seconds=8):
        """Leaves out parts of a question as long as the answers differ in the same way."""
        end, params, moved = time.time() + seconds, list(params), True
        is_same_kind = lambda other: (" against {" in other) == (" against {" in found)
        while moved and time.time() < end:
            moved = False
            for path in list(parts_of(params)):
                less = without(params, path)
                _, _, kind, other = self.both(method, *less)
                if kind == "different" and is_same_kind(other) and time.time() < end:
                    params, found, moved = less, other, True
                    break
        return params, found

    def leave_out_nobody(self, x):
        """Geth has an entry with a code hash of 0 for each account that a transaction names and that exists neither before nor after it.
        Nothing has changed there, so ethblood has none."""
        if isinstance(x, list):
            for one in x:
                self.leave_out_nobody(one)
        elif isinstance(x, dict) and "result" in x:
            self.leave_out_nobody(x["result"])
        elif isinstance(x, dict) and isinstance(x.get("post"), dict):
            for who in [k for k, v in x["post"].items() if v == {"codeHash": ZERO} and k not in x["pre"]]:
                del x["post"][who]
                self.nobody += 1

    def show(self):
        bad = 0
        for what in self.counts:
            c = self.counts[what]
            bad += c["different"]
            print("  %-44s %6d the same, %5d the same error, %4d errors in other words, %4d different" % (what, c["same"], c["same error"], c["other words"], c["different"]))
        print("  %d blocks have deposits" % self.deposits)
        print("  %d calls in these traces have more than 1 KiB of input" % self.much)
        print("  %d access lists never settle; only the first two of them went to Geth" % self.endless)
        print("  %d entries of Geth for accounts that don't exist were left out" % self.nobody)
        return bad


CALLS = {"tracer": "callTracer"}
STATE = {"tracer": "prestateTracer"}
TRACERS = {
    "steps": {},
    "steps with memory and answers": {"enableMemory": True, "enableReturnData": True},
    "steps without stack and slots": {"disableStack": True, "disableStorage": True},
    "steps with a limit": {"limit": 700},
    "calls": CALLS,
    "calls with logs": CALLS | {"tracerConfig": {"withLog": True}},
    "first call only": CALLS | {"tracerConfig": {"onlyTopCall": True, "withLog": True}},
    "state before": STATE,
    "state before without codes and slots": STATE | {"tracerConfig": {"disableCode": True, "disableStorage": True}},
    "state before with empty ones": STATE | {"tracerConfig": {"includeEmpty": True}},
    "state before and after": STATE | {"tracerConfig": {"diffMode": True}},
}


def message(dice, block):
    """A random call"""
    to = dice.choice(["0x%040x" % (PROGRAM | dice.randrange(PROGRAMS)), "0x%040x" % (chains.WORKER | dice.randrange(4)), "0x%040x" % some_address(dice), None])
    out = {"from": chains.address_of(dice.choice(chains.SENDERS))}
    if dice.random() < 0.1:
        out["from"] = "0x%040x" % some_address(dice)
    if to:
        out["to"] = to
        out["input"] = hexed(chains.orders(dice, dice.choice([1, 3, 8])) if to.startswith("0xc0de") else dice.randbytes(dice.choice([0, 4, 32, 100])))
    else:
        out["input"] = hexed(first_code(dice))
    if dice.random() < 0.4:
        out["value"] = hex(dice.choice([0, 1, 1, 10**17, 10**17, 10**17, 10**18, 10**30]))
    if dice.random() < 0.6:
        out["gas"] = hex(dice.choice(CALL_GAS))
    if dice.random() < 0.3:
        good = [{"gasPrice": hex(10**10)}, {"maxFeePerGas": hex(10**11), "maxPriorityFeePerGas": "0x1"}, {"maxFeePerGas": hex(10**11)}]
        out |= dice.choice(good * 4 + [{"maxFeePerGas": "0x1"}, {"maxPriorityFeePerGas": hex(10**9)}])
    if dice.random() < 0.2:
        slots = ["0x%064x" % dice.randrange(12) for _ in range(dice.randrange(3))]
        out["accessList"] = [{"address": "0x%040x" % some_address(dice), "storageKeys": slots}]
    if dice.random() < (0.1 if to else 0.02):
        out["authorizationList"] = [authorization(dice) for _ in range(dice.randrange(1, 3))]
    elif dice.random() < (0.05 if to else 0.02):
        out |= {"blobVersionedHashes": ["0x01" + "11" * 31], "maxFeePerBlobGas": hex(10**9)}
    if dice.random() < 0.05:
        out["nonce"] = hex(dice.choice([0, 5, 10**6]))
    return out


def authorization(dice):
    body = [dice.choice([0, CHAIN, 5]), (PROGRAM | dice.randrange(PROGRAMS)).to_bytes(20, "big"), dice.randrange(3)]
    odd, r, s = sign(dice.choice(chains.AUTHORITIES), keccak(b"\x05" + rlp(body)))
    return {"chainId": hex(body[0]), "address": hexed(body[1]), "nonce": hex(body[2]), "yParity": hex(odd), "r": hex(r), "s": hex(s)}


def changes(dice):
    """Random changes of the state"""
    out = {}
    for _ in range(dice.randrange(1, 4)):
        it = {}
        if dice.random() < 0.4:
            it["balance"] = hex(dice.choice([0, 1, 10**20]))
        if dice.random() < 0.3:
            it["nonce"] = hex(dice.randrange(50))
        if dice.random() < 0.4:
            it["code"] = hexed(dice.choice([b"", program(dice, 6), b"\xef\x01\x00" + (PROGRAM | dice.randrange(PROGRAMS)).to_bytes(20, "big")]))
        if dice.random() < 0.4:
            it[dice.choice(["state", "stateDiff"])] = {"0x%064x" % dice.randrange(12): "0x%064x" % dice.choice([0, dice.randrange(2**64)]) for _ in range(3)}
        out["0x%040x" % some_address(dice)] = it
    if dice.random() < 0.15:
        out["0x%040x" % dice.randrange(1, 0x12)] = {"movePrecompileToAddress": "0x%040x" % (0x123456 + dice.randrange(9))}
    return out


def block_changes(dice, number, time, is_strict):
    out = {}
    if dice.random() < 0.3:
        out["feeRecipient"] = "0x%040x" % some_address(dice)
    if dice.random() < 0.3:
        out["prevRandao"] = "0x%064x" % dice.randrange(2**256)
    if dice.random() < 0.3:
        out["gasLimit"] = hex(dice.choice([30_000_000, 60_000_000]))
    if dice.random() < 0.2:
        out["baseFeePerGas"] = hex(dice.choice([0, 7, 10**9]))
    if dice.random() < 0.2:
        out["blobBaseFee"] = hex(dice.choice([1, 100]))
    if dice.random() < 0.3:
        out["time"] = hex(time + dice.randrange(1, 100))
    if dice.random() < 0.2:
        out["number"] = hex(number + dice.randrange(1, 4))
    return out


def simulation(dice, block):
    strict = dice.random() < 0.3
    out = {"blockStateCalls": [], "traceTransfers": dice.random() < 0.5, "validation": strict, "returnFullTransactions": dice.random() < 0.5}
    number, time = int(block["number"], 16), int(block["timestamp"], 16)
    for i in range(dice.randrange(1, 4)):
        one = {"calls": [message(dice, block) for _ in range(dice.randrange(4))]}
        if strict:
            for it in one["calls"]:
                it.pop("nonce", None)
                it.setdefault("maxFeePerGas", hex(10**11))
                if "gasPrice" in it or "blobVersionedHashes" in it:
                    it.pop("maxFeePerGas")
        if dice.random() < 0.4:
            one["stateOverrides"] = changes(dice)
        if dice.random() < 0.4:
            one["blockOverrides"] = block_changes(dice, number + 4 * i, time + 200 * i, strict)
            if dice.random() < 0.3:
                one["blockOverrides"]["withdrawals"] = [{"index": "0x1", "validatorIndex": "0x2", "address": "0x%040x" % some_address(dice), "amount": "0x5"}]
        out["blockStateCalls"].append(one)
    return out


def with_gas(m, most):
    return m | {"gas": hex(min(int(m.get("gas", hex(most)), 16), most))}


def ask_all(q, dice, head, many, amsterdam):
    named = (lambda m: with_gas(m, WORK)) if amsterdam else (lambda m: m)
    for n in range(1, head + 1):
        for name, config in TRACERS.items():
            q.ask("blocks: " + name, "debug_traceBlockByNumber", hex(n), config)
        block = q.geth.public("eth_getBlockByNumber", hex(n), False)
        for tx in dice.sample(block["transactions"], min(2, len(block["transactions"]))):
            name = dice.choice(list(TRACERS))
            q.ask("transactions", "debug_traceTransaction", tx, TRACERS[name])
    q.ask("transactions", "debug_traceTransaction", "0x" + "12" * 32)
    q.ask("blocks: none", "debug_traceBlockByNumber", "0x0", {})
    q.ask("blocks: none", "debug_traceBlockByNumber", hex(head + 5), {})
    q.ask("blocks: none", "debug_traceBlockByHash", "0x" + "12" * 32, {})
    q.ask("blocks: none", "debug_traceBlockByNumber", "0x1", STATE | {"tracerConfig": {"diffMode": True, "includeEmpty": True}})
    q.ask("blocks as bytes", "debug_traceBlock", q.geth.public("debug_getRawBlock", hex(head)), CALLS)
    for method in ("eth_gasPrice", "eth_maxPriorityFeePerGas", "eth_blobBaseFee", "eth_baseFee"):
        q.ask("fees", method)
    q.ask("fees", "eth_feeHistory", "0x20", "latest", [0, 25, 50, 75, 100])
    for _ in range(many):
        n = dice.randrange(max(1, head - 100), head + 1)
        block = q.geth.public("eth_getBlockByNumber", hex(n), False)
        m = message(dice, block)
        q.ask("calls", "eth_call", named(m), hex(n))
        q.ask("access lists", "eth_createAccessList", named(m), hex(n))
        q.ask("estimates", "eth_estimateGas", m, hex(n))
        name = dice.choice(list(TRACERS))
        config = dict(TRACERS[name])
        q.ask("traced calls: " + name, "debug_traceCall", named(m), hex(n), config)
        over = changes(dice)
        q.ask("calls with changes", "eth_call", named(m), hex(n), over)
        # Geth takes a changed precompiled contract away for calls, but estimates and access lists run with it nevertheless.
        plain = {who: it for who, it in over.items() if int(who, 16) not in BUILTINS}
        q.ask("estimates with changes", "eth_estimateGas", m, hex(n), plain)
        q.ask("access lists with changes", "eth_createAccessList", named(m), hex(n), plain)
        own = block_changes(dice, n, int(block["timestamp"], 16), False)
        own.pop("withdrawals", None)
        q.ask("calls with changes of the block", "eth_call", named(m), hex(n), over, own)
        config["stateOverrides"] = over
        if dice.random() < 0.5:
            config["blockOverrides"] = own
        if dice.random() < 0.3 and n > 1:
            config["txIndex"] = hex(dice.randrange(len(block["transactions"]) + 1))
        q.ask("traced calls with changes: " + name, "debug_traceCall", named(m), hex(n), config)
        # The root of a simulated state needs all of its nodes, which ethblood has for its last blocks only.
        n = dice.randrange(max(1, head - 2), head + 1)
        plan = simulation(dice, q.geth.public("eth_getBlockByNumber", hex(n), False))
        if amsterdam:
            many_calls = sum(len(it["calls"]) for it in plan["blockStateCalls"])
            for it in plan["blockStateCalls"]:
                it["calls"] = [with_gas(m, WORK // many_calls) for m in it["calls"]]
        q.ask("simulated blocks", "eth_simulateV1", plan, hex(n))


BUILTINS = {*range(1, 0x12), 0x100}
NAMES = ["eth_simulateV1", "eth_createAccessList", "debug_traceCall", "eth_call", "eth_estimateGas"]


def ask_examples(q, folder):
    for name in NAMES:
        for file in sorted(os.listdir("%s/%s" % (folder, name))):
            with open("%s/%s/%s" % (folder, name, file)) as f:
                for line in f:
                    if line.startswith(">> "):
                        it = json.loads(line[3:])
                        q.ask("examples of " + name, it["method"], *it.get("params", []))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("ethblood")
    p.add_argument("--amsterdam", action="store_true")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--blocks", type=int, default=40)
    p.add_argument("--questions", type=int, default=400)
    p.add_argument("--examples", default=None)
    p.add_argument("--folder", default=None)
    p.add_argument("--name", default="beside-geth")
    p.add_argument("--shown", type=int, default=3)
    a = p.parse_args()
    dice = random.Random(a.seed)
    if a.amsterdam:
        GAS.extend([5_000_000, 20_000_000])
        CALL_GAS.extend([300_000, 17_000_000, 20_000_000, 45_000_000])
    folder = os.path.abspath(a.folder or tempfile.mkdtemp(prefix="beside-geth-"))
    os.makedirs(folder, exist_ok=True)
    with open(folder + "/genesis.json", "w") as f:
        json.dump(genesis(dice, a.examples, 4 * a.blocks if a.amsterdam else 0), f)
    drive.GENESIS = folder + "/genesis.json"
    os.makedirs(folder + "/ethblood")
    blood = drive.Client(a.ethblood, folder + "/ethblood")
    geth = None
    try:
        geth = Geth(folder + "/genesis.json", folder + "/geth", a.name, 200_000_000 if a.amsterdam else WORK)
        q = Questions(blood, geth, a.shown, folder)
        sent = grow(blood, geth, q, dice, a.blocks)
        print("seed %d: %d blocks with %d transactions" % (a.seed, a.blocks, len(sent)))
        if a.examples:
            ask_examples(q, a.examples)
        ask_all(q, dice, a.blocks, a.questions, a.amsterdam)
        ask_pools(q, dice)
        bad = q.show()
    finally:
        blood.kill()
        if geth:
            geth.stop()
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
