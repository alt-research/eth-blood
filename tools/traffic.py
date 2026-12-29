#!/usr/bin/env python3
"""Transactions of every type for a test network, and a comparison of what two clients make of them.

    tools/traffic.py send URL FIRST_KEY SETUP [--seconds 60] [--pause 0.5] [--amsterdam]
    tools/traffic.py compare URL URL [--from NUMBER] [--to NUMBER] [--states 100]

`send` signs with the private keys FIRST_KEY to FIRST_KEY + 9, which `tools/network.py` gives money, and says at the end what became of
each transaction. Use other keys for each client. SETUP is the file trusted_setup.txt of c-kzg-4844: the blobs have true commitments and
proofs. With `--amsterdam`, one of three transactions does what is new in that fork, once the chain has come to it: contracts as long as
the gas of a block allows, up to 65,536 bytes, many new slots, more than 2^24 gas, the new opcodes, requests of builders, and creations
that fail. All others get more gas then, since new accounts and slots cost much more. `compare` asks both for each block with its transactions, receipts, logs and bytes, for accounts, proofs and calls, and for traces of
the last blocks.
"""
import argparse
import collections
import hashlib
import json
import os
import random
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from drive import hexed, keccak, rewards, rlp, sign, times  # noqa: E402

CHAIN = 3151908
GWEI = 10**9
dice = random.Random()


def ask(url, *calls):
    body = json.dumps([{"jsonrpc": "2.0", "id": i, "method": m, "params": list(p)} for i, (m, *p) in enumerate(calls)])
    q = urllib.request.Request(url, body.encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=60) as answer:
        out = {x["id"]: x for x in json.load(answer)}
    return [out[i] for i in range(len(calls))]


def one(url, *call):
    out = ask(url, call)[0]
    if "error" in out:
        raise RuntimeError("%s: %s" % (call[0], out["error"]))
    return out["result"]


# Points of BLS12-381's first group, for blobs

Q = 0x1A0111EA397FE69A4B1BA7B6434BACD764774B84F38512BF6730D2A0F6B0F6241EABFFFEB153FFFFB9FEFFFFFFFFAAAB
R = 0x73EDA753299D7D483339D80809A1D80553BDA402FFFE5BFEFFFFFFFF00000001
G1 = (
    0x17F1D3A73197D7942695638C4FA9AC0FC3688C4F9774B905A14E3A3F171BAC586C55E83FF97A1AEFFB3AF00ADB22C6BB,
    0x08B3F481E3AAA0F1A09E30ED741D8AE4FCF5E095D5D00AF600DB18CB2C04B3EDD03CC744A2888AE40CAA232946C5E7E1,
)


def add(a, b):
    if a is None or b is None:
        return b if a is None else a
    if a[0] == b[0]:
        if (a[1] + b[1]) % Q == 0:
            return None
        slope = 3 * a[0] * a[0] * pow(2 * a[1], -1, Q) % Q
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, Q) % Q
    x = (slope * slope - a[0] - b[0]) % Q
    return x, (slope * (a[0] - x) - a[1]) % Q


def mul(k, point):
    out = None
    while k:
        if k & 1:
            out = add(out, point)
        point, k = add(point, point), k >> 1
    return out


def packed(p):
    if p is None:
        return b"\xc0" + b"\0" * 47
    out = bytearray(p[0].to_bytes(48, "big"))
    out[0] |= 0x80 | (0x20 if p[1] > Q // 2 else 0)
    return bytes(out)


def unpacked(b):
    x = int.from_bytes(bytes([b[0] & 0x1F]) + b[1:], "big")
    y = pow((x**3 + 4) % Q, (Q + 1) // 4, Q)
    return x, y if (y > Q // 2) == bool(b[0] & 0x20) else Q - y


def reverse(i, bits):
    return int(format(i, "0%db" % bits)[::-1], 2)


def make_blob(setup):
    """A blob whose polynomial is a + b x + c x^64 + d x^128: enough for proofs that all differ, and simple to prove by hand."""
    a, b, c, d = (dice.randrange(R) for _ in range(4))
    root = pow(7, (R - 1) // 4096, R)
    blob = b""
    for i in range(4096):
        x = pow(root, reverse(i, 12), R)
        y = pow(x, 64, R)
        blob += ((a + b * x + c * y + d * y * y) % R).to_bytes(32, "big")
    commitment = add(add(mul(a, G1), mul(b, setup[1])), add(mul(c, setup[64]), mul(d, setup[128])))
    # The proof of a cell is the quotient by x^64 - z.
    turn, high = pow(7, (R - 1) // 128, R), mul(d, setup[64])
    proofs = [packed(add(mul((c + d * pow(turn, reverse(i, 7), R)) % R, G1), high)) for i in range(128)]
    return blob, packed(commitment), proofs


def read_setup(path):
    lines = open(path).read().split()
    first = 2 + int(lines[0]) + int(lines[1])
    return {i: unpacked(bytes.fromhex(lines[first + i])) for i in (0, 1, 64, 128)}


# Contracts

CODES = {
    "STOP": 0x00, "ADD": 0x01, "SUB": 0x03, "CLZ": 0x1E, "KECCAK256": 0x20, "ADDRESS": 0x30, "BALANCE": 0x31, "ORIGIN": 0x32, "CALLER": 0x33,
    "CALLVALUE": 0x34, "CALLDATALOAD": 0x35, "CALLDATASIZE": 0x36, "CALLDATACOPY": 0x37, "CODESIZE": 0x38, "CODECOPY": 0x39, "GASPRICE": 0x3A,
    "RETURNDATASIZE": 0x3D, "RETURNDATACOPY": 0x3E, "EXTCODEHASH": 0x3F, "BLOCKHASH": 0x40, "COINBASE": 0x41, "TIMESTAMP": 0x42, "NUMBER": 0x43,
    "PREVRANDAO": 0x44, "GASLIMIT": 0x45, "CHAINID": 0x46, "SELFBALANCE": 0x47, "BASEFEE": 0x48, "BLOBHASH": 0x49, "BLOBBASEFEE": 0x4A, "SLOTNUM": 0x4B,
    "POP": 0x50, "MSTORE": 0x52, "SLOAD": 0x54, "SSTORE": 0x55, "JUMPI": 0x57, "PC": 0x58, "GAS": 0x5A, "JUMPDEST": 0x5B, "TLOAD": 0x5C,
    "TSTORE": 0x5D, "DUP1": 0x80, "DUP3": 0x82, "DUP6": 0x85, "SWAP1": 0x90, "DUPN": 0xE6, "SWAPN": 0xE7, "EXCHANGE": 0xE8, "LOG0": 0xA0,
    "LOG1": 0xA1, "LOG2": 0xA2, "LOG3": 0xA3, "LOG4": 0xA4, "CALL": 0xF1, "RETURN": 0xF3, "CREATE2": 0xF5, "REVERT": 0xFD, "SELFDESTRUCT": 0xFF,
}


def code(text):
    """Bytes of a program. A number is pushed, and `w` with a number is that word of the input."""
    out = b""
    for x in text.split():
        if x in CODES:
            out += bytes([CODES[x]])
        elif x[0] == "w":
            out += code(str(32 * int(x[1:]))) + code("CALLDATALOAD")
        else:
            n = int(x)
            b = n.to_bytes((n.bit_length() + 7) // 8, "big")
            out += bytes([0x5F + len(b)]) + b
    return out


def with_start(run):
    """What makes a contract with this code"""
    if len(run) > 0xFFFF:
        return b"\x62" + len(run).to_bytes(3, "big") + b"\x80\x60\x0b\x5f\x39\x5f\xf3" + run
    return b"\x61" + len(run).to_bytes(2, "big") + b"\x80\x60\x0a\x5f\x39\x5f\xf3" + run


# Puts what it can know about its block and itself into slots, and gives back the hash of the block before
FACTS = "COINBASE TIMESTAMP NUMBER PREVRANDAO GASLIMIT CHAINID SELFBALANCE BASEFEE BLOBBASEFEE ORIGIN CALLER CALLVALUE GASPRICE PC CODESIZE CALLDATASIZE".split()
FACTS += ["0 BLOBHASH", "1 NUMBER SUB BLOCKHASH", "GAS CLZ", "ADDRESS EXTCODEHASH", "ADDRESS BALANCE"]
KNOWS = code(" ".join("%s %d SSTORE" % (fact, i) for i, fact in enumerate(FACTS)) + " 1 NUMBER SUB BLOCKHASH 0 MSTORE 32 0 RETURN")
# Adds the second word of the input to the slot named by the first, and logs the input with none to four subjects
WRITES = code(
    "w1 w0 SLOAD ADD w0 SSTORE w2 w0 TSTORE w0 TLOAD POP CALLDATASIZE 0 0 CALLDATACOPY CALLDATASIZE 0 LOG0 w0 CALLDATASIZE 0 LOG1"
    " 1 w0 CALLDATASIZE 0 LOG2 NUMBER w1 w0 CALLDATASIZE 0 LOG3 CALLER w1 1 NUMBER CALLDATASIZE 0 LOG4 STOP"
)
# Always fails, with its input as the reason
FAILS = code("1 0 SSTORE CALLDATASIZE 0 0 CALLDATACOPY CALLDATASIZE 0 REVERT")
# Calls the contract named by the first word with the rest, and keeps whether that went well, and the hash of the answer
CALLS = code(
    "32 CALLDATASIZE SUB 32 0 CALLDATACOPY 0 0 32 CALLDATASIZE SUB 0 0 w0 GAS CALL 0 SSTORE RETURNDATASIZE 0 0 RETURNDATACOPY"
    " RETURNDATASIZE 0 KECCAK256 1 SSTORE RETURNDATASIZE 0 RETURN"
)
# Makes a contract with the input as its first code, the block's number as salt and all the money, then calls it
MAKES = code("CALLDATASIZE 0 0 CALLDATACOPY NUMBER CALLDATASIZE 0 CALLVALUE CREATE2 DUP1 0 SSTORE 0 0 0 0 0 DUP6 GAS CALL 1 SSTORE STOP")
# Is gone after the transaction that made it
GOES = code("CALLER SELFDESTRUCT")

# What is new in Amsterdam: DUPN and SWAPN with the 17th word, and EXCHANGE of the 9th and the 16th. A byte behind each says which.
NEWS = code(" ".join(map(str, range(1, 17))) + " SLOTNUM DUPN 17 SWAPN 17 EXCHANGE 17" + " SWAP1 POP" * 17 + " 0 SSTORE SLOTNUM 1 SSTORE STOP")
NEWS = NEWS.replace(b"\xe6\x60\x11", b"\xe6\x80").replace(b"\xe7\x60\x11", b"\xe7\x80").replace(b"\xe8\x60\x11", b"\xe8\x00")
# Fills as many slots as the second word of the input says, from the first word on
FILLS = code("w0 w1 JUMPDEST DUP1 DUP3 ADD NUMBER 1 ADD SWAP1 SSTORE 1 SWAP1 SUB DUP1 5 JUMPI STOP")

DEPOSIT = bytes.fromhex("00000000219ab540356cbb839cbe05303d7705fa")
LEAVE = bytes.fromhex("00000961ef480eb55e80d19ad83579a64c007002")
MERGE = bytes.fromhex("0000bbddc7ce488642fb579f8b00f3a590007251")
BUILDER = bytes.fromhex("0000bff46984e3725691fa540a8c7589300d8282")
BUILDER_LEAVES = bytes.fromhex("000064d678505ad48f8ccb093bc65613800e8282")


def word(n):
    return (n if isinstance(n, int) else int.from_bytes(n, "big")).to_bytes(32, "big")


def deposit_input():
    """A deposit that the contract takes, and the consensus client then drops, since nobody signed it"""
    sha = lambda b: hashlib.sha256(b).digest()
    key, target, signature, amount = dice.randbytes(48), b"\x01" + b"\0" * 11 + dice.randbytes(20), dice.randbytes(96), 10**9
    root = sha(sha(sha(key + b"\0" * 16) + target) + sha(amount.to_bytes(8, "little") + b"\0" * 24 + sha(sha(signature[:64]) + sha(signature[64:] + b"\0" * 32))))
    head = keccak(b"deposit(bytes,bytes,bytes,bytes32)")[:4] + word(0x80) + word(0xE0) + word(0x120) + root
    return head + word(48) + key + b"\0" * 16 + word(32) + target + word(96) + signature


def address(key):
    return keccak(b"".join(x.to_bytes(32, "big") for x in times(key)))[12:]


class Account:
    def __init__(self, url, key):
        self.key, self.address = key, address(key)
        self.nonce = int(one(url, "eth_getTransactionCount", hexed(self.address), "pending"), 16)


def signed(kind, account, to, value=0, data=b"", gas=100_000, tip=GWEI, fee=100 * GWEI, access=(), blobs=(), names=()):
    nonce = account.nonce
    if kind in (-1, 0):
        # Without (-1) or with the number of the network
        body = [nonce, fee, gas, to, value, data]
        v, r, s = sign(account.key, keccak(rlp(body + ([CHAIN, 0, 0] if kind == 0 else []))))
        return rlp(body + [v + (35 + 2 * CHAIN if kind == 0 else 27), r, s])
    access = [[a, [word(k) for k in keys]] for a, keys in access]
    if kind == 1:
        body = [CHAIN, nonce, fee, gas, to, value, data, access]
    else:
        body = [CHAIN, nonce, tip, fee, gas, to, value, data, access]
    if kind == 3:
        body += [100 * GWEI, [b"\x01" + hashlib.sha256(b[1]).digest()[1:] for b in blobs]]
    if kind == 4:
        own = []
        for signer, target, number in names:
            it = [CHAIN, target, number]
            own.append(it + sign(signer, keccak(b"\x05" + rlp(it))))
        body += [own]
    body += sign(account.key, keccak(bytes([kind]) + rlp(body)))
    if kind == 3:
        body = [body, 1, [b[0] for b in blobs], [b[1] for b in blobs], [p for b in blobs for p in b[2]]]
    return bytes([kind]) + rlp(body)


def send(url, first, setup, seconds, pause, may_be_new):
    accounts = [Account(url, first + i) for i in range(4)]
    blobs_of = Account(url, first + 4)
    blobs = [make_blob(setup) for _ in range(6)]
    sent, refused = {}, collections.Counter()
    # Since Amsterdam, how much gas a block has
    room = 0

    def give(what, account, kind, to, **more):
        if room and what not in ("too little gas", "0 without the network's number") and not what.startswith("Amsterdam"):
            more["gas"] = min(8 * more.get("gas", 100_000), room // 4)
        raw = signed(kind, account, to, **more)
        out = ask(url, ("eth_sendRawTransaction", hexed(raw)))[0]
        if "error" in out:
            refused["%s: %s" % (what, out["error"]["message"])] += 1
            return
        account.nonce += 1
        sent[out["result"]] = what

    places = {}
    for name, run in (("knows", KNOWS), ("writes", WRITES), ("fails", FAILS), ("calls", CALLS), ("makes", MAKES)):
        account = accounts[0]
        places[name] = keccak(rlp([account.address, account.nonce]))[12:]
        give("new contract", account, 2, b"", data=with_start(run), gas=1_000_000)
    generator = b"\0" * 16 + G1[0].to_bytes(48, "big") + b"\0" * 16 + G1[1].to_bytes(48, "big")
    # A constant polynomial: its proof is the point at infinity.
    c = dice.randrange(R)
    commitment = packed(mul(c, G1))
    point = b"\x01" + hashlib.sha256(commitment).digest()[1:] + word(dice.randrange(R)) + word(c) + commitment + packed(None)
    contracts = {
        1: b"\x11" * 128, 2: b"abc", 3: b"abc", 4: b"abc", 5: word(3) + word(2) + word(3) + b"\x05\x07\x02" + b"\x01\x00\x01",
        6: word(1) + word(2) + word(1) + word(2), 7: word(1) + word(2) + word(9), 8: b"", 9: b"\0\0\0\x0c" + b"\0" * 209, 10: point,
        11: generator + generator, 12: generator + word(7), 13: b"\0" * 512, 14: b"\0" * 288, 15: generator[:128] + b"\0" * 256, 16: b"\0" * 64, 17: b"\0" * 128,
        256: b"\0" * 160,
    }

    def give_new(turn, a):
        """What no fork before Amsterdam does. Code costs 1,530 gas for each byte."""
        most = min(65_536, (room - 3_000_000) // 1530)
        make = lambda what, run, gas: give("Amsterdam: " + what, a, 2, b"", data=run, gas=gas)
        for name, run in (("news", NEWS), ("fills", FILLS)):
            if name not in places:
                places[name] = keccak(rlp([a.address, a.nonce]))[12:]
                return make("new contract", with_start(run), 2_000_000)
        throw = turn // 3 % 12
        if throw == 0:
            give("Amsterdam: opcodes", a, 2, places["news"], gas=500_000)
        elif throw == 1:
            give("Amsterdam: many slots", a, 2, places["fills"], data=word(turn << 16) + word(dice.randrange(1, 60)), gas=8_000_000)
        elif throw == 2:
            give("Amsterdam: more than 2^24 gas", a, 2, places["fills"], data=word(turn << 16) + word(dice.randrange(170, 250)), gas=min(30_000_000, room))
        elif throw == 3:
            give("Amsterdam: too little gas for slots", a, 2, places["fills"], data=word(turn << 16) + word(20), gas=1_000_000)
        elif throw == 4:
            amount = dice.choice([10**9, 10**9 + turn])
            give("Amsterdam: builder", a, 2, BUILDER, data=dice.randbytes(80) + amount.to_bytes(8, "big") + dice.randbytes(96), value=amount * 10**9 + 10**6, gas=2_000_000)
        elif throw == 5:
            give("Amsterdam: a builder leaves", a, 2, BUILDER_LEAVES, data=dice.randbytes(48), value=10**6, gas=2_000_000)
        elif throw == 6 and turn // 36 % 4 == 0:
            # It takes most of what a block has for new state.
            places["long"] = keccak(rlp([a.address, a.nonce]))[12:]
            make("the longest code", with_start(KNOWS + dice.randbytes(most - len(KNOWS))), room)
        elif throw == 7 and "long" in places:
            give("Amsterdam: into the longest code", a, 2, places["long"], gas=4_000_000)
        elif throw == 8:
            make("code that is too long", b"\x62\x01\0\x01\x5f\xf3", 4_000_000)
        elif throw == 9:
            make("a creation that fails after a slot", code("1 0 SSTORE ") + dice.choice([b"\xfe", b"\x5f\x5f\xfd", b"\x60\xef\x5f\x53\x60\x01\x5f\xf3"]), 1_000_000)
        elif throw == 10:
            make("too little gas for the code", with_start(KNOWS + dice.randbytes(3000)), 2_000_000)
        else:
            give("Amsterdam: somebody new", a, 2, dice.randbytes(20), value=turn, gas=dice.choice([21_000, 204_599, 204_600, 300_000]))

    end = time.time() + seconds
    turn = 0
    while time.time() < end:
        turn += 1
        a = accounts[turn % len(accounts)]
        other = dice.randbytes(20)
        if may_be_new and not room and turn % 10 == 1:
            head = one(url, "eth_getBlockByNumber", "latest", False)
            room = int(head["gasLimit"], 16) if head.get("blockAccessListHash") else 0
        if room and turn % 3 == 0:
            give_new(turn, a)
            time.sleep(pause)
            continue
        throw = turn % 18
        if throw == 0:
            give("0 with the network's number", a, 0, other, value=turn)
        elif throw == 1:
            give("0 without the network's number", a, -1, other, value=turn, gas=21_000)
        elif throw == 2:
            give("1 with a list", a, 1, places["writes"], data=word(turn % 5) + word(turn) + word(turn), access=[(places["writes"], [turn % 5]), (other, [])], gas=200_000)
        elif throw == 3:
            give("2 with 1 wei", a, 2, other, value=1, tip=dice.randrange(10**10))
        elif throw in (4, 9):
            give("writes and logs", a, 2, places["writes"], data=word(turn) + word(turn) + word(1) + dice.randbytes(turn % 90), gas=200_000)
        elif throw == 5:
            give("fails with a reason", a, 2, places["fails"], data=dice.randbytes(40))
        elif throw == 6:
            give("too little gas", a, 2, places["knows"], gas=60_000)
        elif throw in (7, 12):
            what = dice.choice(list(contracts))
            give("precompiled contract", a, 2, places["calls"], data=word(what) + contracts[what], gas=500_000)
        elif throw == 8:
            give("block and self", a, 2, places["knows"], gas=700_000, value=3)
        elif throw == 10:
            child = dice.choice([with_start(KNOWS), GOES, with_start(GOES), b"\xfe", b"\x5f\x5f\xfd"])
            give("a contract makes one", a, 2, places["makes"], data=child, value=5, gas=1_000_000)
        elif throw == 11:
            give("deposit", a, 2, DEPOSIT, data=deposit_input(), value=10**18, gas=300_000)
        elif throw == 13:
            give("a validator leaves", a, 2, LEAVE, data=dice.randbytes(48) + (0).to_bytes(8, "big"), value=10**6, gas=300_000)
        elif throw == 14:
            give("validators merge", a, 2, MERGE, data=dice.randbytes(96), value=10**6, gas=300_000)
        elif throw == 15:
            # Of two others and of itself, to a contract, to nothing, and one with a wrong number
            free = [first + 5, first + 6]
            numbers = [int(one(url, "eth_getTransactionCount", hexed(address(k)), "latest"), 16) for k in free]
            names = [(free[0], places["writes"], numbers[0]), (free[1], dice.choice([b"\0" * 20, places["knows"]]), numbers[1]), (free[1], other, 99)]
            give("4 with names", a, 4, address(free[0]), data=word(1) + word(turn) + word(2), names=names, gas=400_000)
        elif throw == 16:
            give("3 with blobs", blobs_of, 3, other, blobs=dice.sample(blobs, dice.choice([1, 1, 2, 3, 6])))
        else:
            give("new contract", a, 2, b"", data=with_start(code(str(turn + 1) + " POP") + KNOWS), gas=1_000_000)
        time.sleep(pause)

    left, ends = dict(sent), {}
    wait = time.time() + 90
    while left and time.time() < wait:
        for h in list(left):
            got = one(url, "eth_getTransactionReceipt", h)
            if got:
                ends[h] = got
                del left[h]
        time.sleep(1)
    table = collections.defaultdict(collections.Counter)
    for h, what in sent.items():
        table[what][{"0x1": "worked", "0x0": "failed"}[ends[h]["status"]] if h in ends else "never came into a block"] += 1
    for what in sorted(table):
        print("  %-32s %s" % (what, dict(table[what])))
    for what, n in refused.items():
        print("  refused %d: %s" % (n, what))
    print("%d sent, %d in a block, %d refused" % (len(sent), len(ends), sum(refused.values())))


def compare(one_url, other_url, start, last, states):
    urls = (one_url, other_url)
    names = [one(u, "web3_clientVersion").split("/")[0] for u in urls]
    last = min([int(one(u, "eth_blockNumber"), 16) for u in urls] + ([last] if last else []))
    counts, faults, seen = collections.Counter(), collections.Counter(), {}

    def same_numbers(x):
        """0.0 is 0"""
        if isinstance(x, list):
            return [same_numbers(y) for y in x]
        if isinstance(x, dict):
            return {k: same_numbers(y) for k, y in x.items()}
        return int(x) if isinstance(x, float) and x.is_integer() else x

    def both(what, *call, key=lambda x: x):
        a, b = (ask(u, call)[0] for u in urls)
        counts[what] += 1
        x, y = (json.dumps(same_numbers(key(r["result"])) if "result" in r else ["error", r["error"]["code"]], sort_keys=True) for r in (a, b))
        if x != y:
            faults[what] += 1
            if what not in seen:
                seen[what] = "%s\n    %s: %s\n    %s: %s" % (json.dumps(call)[:200], names[0], x[:1500], names[1], y[:1500])
        return a.get("result"), x == y

    types, builders, accounts, places = collections.Counter(), collections.Counter(), collections.Counter(), {}
    transactions, blobs, requests, logs = 0, 0, 0, 0
    missing = collections.Counter()
    for n in range(start, last + 1):
        # A node that began with the state of others may not have the old blocks yet.
        without = [i for i, u in enumerate(urls) if ask(u, ("eth_getBlockReceipts", hex(n)))[0].get("result") is None]
        if without:
            missing.update(without)
            continue
        block, _ = both("blocks", "eth_getBlockByNumber", hex(n), True)
        for what, method in (("blocks as bytes", "debug_getRawBlock"), ("headers as bytes", "debug_getRawHeader"), ("receipts as bytes", "debug_getRawReceipts")):
            both(what, method, hex(n))
        receipts, _ = both("receipts", "eth_getBlockReceipts", hex(n))
        got, _ = both("logs", "eth_getLogs", {"fromBlock": hex(n), "toBlock": hex(n)})
        logs += len(got or [])
        builders[block["miner"][-4:]] += 1
        blobs += int(block["blobGasUsed"], 16) // 131072
        requests += block["requestsHash"] != "0xe3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        accounts[block["miner"]] += 1
        for t, r in zip(block["transactions"], receipts):
            transactions += 1
            types[int(t["type"], 16)] += 1
            for x in (t["from"], t["to"], r["contractAddress"]):
                if x:
                    accounts[x] += 1
            if t["to"] and t["input"] != "0x" and r["status"] == "0x1":
                places[t["to"]] = t["input"]
            if dice.random() < 0.1:
                both("transactions", "eth_getTransactionByHash", t["hash"])
                both("single receipts", "eth_getTransactionReceipt", t["hash"])
    for i, many in sorted(missing.items()):
        print("NOT COMPARED: %d blocks that %s doesn't have" % (many, names[i]))
    some = [a for a, _ in accounts.most_common(60)] + dice.sample(list(accounts), min(states, len(accounts)))

    def lately():
        """A block whose state both still have, also when this takes long"""
        head = int(one(urls[0], "eth_blockNumber"), 16)
        return hex(dice.randrange(max(start, head - 100), min(last, head) + 1)) if head - 100 <= last else None

    for n in range(max(start, last - 40), last + 1):
        if lately():
            for name, settings in (("calls", {"tracer": "callTracer", "tracerConfig": {"withLog": True}}), ("states before", {"tracer": "prestateTracer"}), ("steps", {})):
                both("traces of blocks: " + name, "debug_traceBlockByNumber", hex(n), settings)
    if not lately():
        some, places = [], {}
        print("neither has the states of these blocks any more, so accounts, calls and traces weren't compared")
    for a in some:
        n = lately()
        slots = [hex(i) for i in range(22)] if a in places else ["0x0"]
        both("accounts and slots with proofs", "eth_getProof", a, slots, n, key=lambda p: {**p, "accountProof": sorted(p["accountProof"])})
        both("codes", "eth_getCode", a, n)
        both("balances", "eth_getBalance", a, n)
        both("numbers of transactions", "eth_getTransactionCount", a, n)
    rich = hexed(address(1))
    for a, data in places.items():
        n = lately()
        both("calls", "eth_call", {"from": rich, "to": a, "input": data}, n)
        both("estimates of gas", "eth_estimateGas", {"from": rich, "to": a, "input": data}, n)
        # Each client has its own limit if nobody names one, and some of these use up all that they get.
        both("access lists", "eth_createAccessList", {"from": rich, "to": a, "input": data, "gas": "0x1c9c380"}, n)
    for n in (last, last - 7):
        # Geth has its own rule for the rewards, so they are compared with what the receipts say.
        wanted = [10, 50, 90, 100]
        said, _ = both("history of fees", "eth_feeHistory", "0x40", hex(n), wanted, key=lambda x: {k: v for k, v in x.items() if k != "reward"})
        for i, got in enumerate(said["reward"]):
            here = hex(int(said["oldestBlock"], 16) + i)
            right = rewards(one(urls[1], "eth_getBlockByNumber", here, False), one(urls[1], "eth_getBlockReceipts", here), wanted)
            counts["rewards against the receipts"] += 1
            if got != right:
                faults["rewards against the receipts"] += 1
                seen.setdefault("rewards against the receipts", "block %s\n    %s: %s\n    by the rule: %s" % (here, names[0], got, right))
    logs_of = [{"fromBlock": hex(start), "toBlock": hex(last), "address": a} for a in list(places)[:20]]
    for f in logs_of + [{"fromBlock": hex(start), "toBlock": hex(last), "topics": [None, "0x" + "%064x" % 1]}]:
        both("logs of all blocks", "eth_getLogs", f)
    print("%s against %s, blocks %d to %d: %d transactions %s, %d blobs, %d logs, %d blocks with requests, built by %s" % (
        *names, start, last, transactions, dict(sorted(types.items())), blobs, logs, requests, dict(builders)))
    for what in counts:
        print("  %-32s %5d compared, %d differ" % (what, counts[what], faults[what]))
    for what, text in seen.items():
        print("DIFFERENT %s: %s" % (what, text))
    return not faults


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("what", choices=["send", "compare"])
    p.add_argument("rest", nargs="+")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--pause", type=float, default=0.5)
    p.add_argument("--amsterdam", action="store_true")
    p.add_argument("--from", dest="start", type=int, default=1)
    p.add_argument("--to", dest="last", type=int)
    p.add_argument("--states", type=int, default=100)
    p.add_argument("--seed", type=int, default=None)
    a = p.parse_args()
    dice.seed(a.seed)
    if a.what == "send":
        send(a.rest[0], int(a.rest[1]), read_setup(a.rest[2]), a.seconds, a.pause, a.amsterdam)
    else:
        sys.exit(not compare(*a.rest, a.start, a.last, a.states))


if __name__ == "__main__":
    main()
