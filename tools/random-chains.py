#!/usr/bin/env python3
"""Random chains with branches, for ethblood and beside it another client.

    tools/random-chains.py make RATTLE SEED FILE
    tools/random-chains.py play ETHBLOOD SEED FILE... [settings]
    tools/random-chains.py run ETHBLOOD RATTLE FIRST_SEED COUNT [--trees FOLDER] [settings]

    settings: --kills N (6), --damage N (0), --beside CLIENT, --at-once N (4), --folder FOLDER, --keep, --amsterdam (for make and run)

`make` has eth-rattle's client build a tree of blocks on random parents, with random transactions, two changes of the number of blobs,
and among them blocks that break a rule, and their children. It writes them to FILE, with what is true after each block: accounts,
slots, receipts and logs, as that client gives them. With `--amsterdam` the chains also go through that fork, with its access lists,
opcodes and requests, and with access lists that are wrong.

`play` gives the tree to a client over the Engine API in a random order: children before their parents, blocks twice, heads that go
back, sideways and forward, unknown and invalid ones, and safe and finalized blocks that move along. A model of a few lines, written
after the specification, says which answers are right, and FILE what the client has to say about each block to all who ask, also while
others are imported. With `--kills`, the client is stopped that often on the way, half of the time by SIGKILL in the middle of
something, and goes on with the same files. With `--damage`, the files that it leaves are changed that often, and it has to notice that
or to answer rightly. With `--beside`, another client gets the same calls, and the answers of both are compared.

`run` does both for many seeds, and keeps the trees in `--trees`. The same seeds give the same blocks and the same calls, but for the
moments in which the client is killed. It needs nothing but Python. `tools/chains` has a few trees for those who don't have eth-rattle.
"""
import argparse
import hashlib
import json
import lzma
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive
from drive import G, N, ZERO, Port, add, free_port, hexed, rlp

keccak = drive.keccak
CHAIN = 1337
BEACON_ROOTS = "0x000f3df6d732807ef1319fb7b8bb8522d0beac02"
HISTORY = "0x0000f90827f1c53a10cb7a02335b175320002935"
WITHDRAWALS = "0x00000961ef480eb55e80d19ad83579a64c007002"
CONSOLIDATIONS = "0x0000bbddc7ce488642fb579f8b00f3a590007251"
BUILDERS = "0x0000bff46984e3725691fa540a8c7589300d8282"
BUILDER_EXITS = "0x000064d678505ad48f8ccb093bc65613800e8282"
FRACTIONS = {"osaka": (6, 9, 5007716), "bpo1": (10, 15, 8346193), "bpo2": (14, 21, 11684671)}
BLOB_GAS = 131072
NEVER = 2**64


def number(text):
    return int(text, 16)


def raw(text):
    return bytes.fromhex(text[2:])


def wide(x):
    return "0x%064x" % x


# Signatures, with a table so that they take a millisecond

TABLE = []


def sign(key, digest):
    if not TABLE:
        base = G
        for _ in range(64):
            row = [None]
            for _ in range(15):
                row.append(add(row[-1], base))
            TABLE.append(row)
            base = add(row[-1], base)
    k = int.from_bytes(hashlib.sha256(key.to_bytes(32, "big") + digest).digest(), "big") % N
    point = None
    for i in range(64):
        if k >> 4 * i & 15:
            point = add(point, TABLE[i][k >> 4 * i & 15])
    s, odd = pow(k, -1, N) * (int.from_bytes(digest, "big") + point[0] * key) % N, point[1] & 1
    return [odd, point[0], s] if s <= N // 2 else [odd ^ 1, point[0], N - s]


def address_of(key):
    return hexed(keccak(b"".join(x.to_bytes(32, "big") for x in drive.times(key)))[12:])


# The contracts

CODES = {
    name: code
    for code, name in enumerate(
        """stop add mul sub div sdiv mod smod addmod mulmod exp signextend _ _ _ _ lt gt slt sgt eq iszero and or xor not byte shl shr sar
        _ _ keccak""".split()
    )
    if name != "_"
}
CODES |= dict(address=0x30, balance=0x31, callvalue=0x34, calldataload=0x35, calldatasize=0x36, calldatacopy=0x37, codecopy=0x39)
CODES |= dict(extcodehash=0x3F, blockhash=0x40, coinbase=0x41, timestamp=0x42, number=0x43, prevrandao=0x44, selfbalance=0x47)
CODES |= dict(basefee=0x48, slotnum=0x4B, pop=0x50, mload=0x51, mstore=0x52, sload=0x54, sstore=0x55, jump=0x56, jumpi=0x57, gas=0x5A, tload=0x5C)
CODES |= dict(tstore=0x5D, push0=0x5F, dup1=0x80, dup2=0x81, dup3=0x82, dup4=0x83, dup5=0x84, dup6=0x85, dup7=0x86, dup8=0x87)
CODES |= dict(swap1=0x90, swap2=0x91, log2=0xA2, call=0xF1, return_=0xF3, create2=0xF5, staticcall=0xFA, revert=0xFD, selfdestruct=0xFF)


def assemble(text):
    """Words are operations, numbers are pushed, `:x` is a place, `@x` pushes it, and `x"` has bytes as they are."""
    out, places, wanted = bytearray(), {}, []
    for word in text.split():
        if word[0] == ":":
            places[word[1:]] = len(out)
            out.append(0x5B)
        elif word[0] == "=":
            places[word[1:]] = len(out)
        elif word[0] == "@":
            wanted.append((len(out) + 1, word[1:]))
            out += b"\x61\0\0"
        elif word[0] == '"':
            out += bytes.fromhex(word[1:])
        elif word in CODES:
            out.append(CODES[word])
        else:
            value = int(word, 0)
            size = (value.bit_length() + 7) // 8
            out += bytes([0x5F + size]) + value.to_bytes(size, "big")
    for at, name in wanted:
        out[at : at + 2] = places[name].to_bytes(2, "big")
    return bytes(out)


BURNER = 0xBB00000000000000000000000000000000000000
PLAIN = 0xAA00000000000000000000000000000000000000
WORKER = 0xC0DE000000000000000000000000000000000000
SALTS = 4

# A contract that the workers make. It takes money. A word with `b` and `c` as below puts c into slot b, or ends it if b is a multiple of 4.
CHILD = assemble(
    """calldatasize @go jumpi stop
    :go 0 calldataload dup1 0xe0 shr 0xff and dup1 3 and @set jumpi %d add selfdestruct
    :set dup2 0xc0 shr 0xffffffff and swap1 sstore stop"""
    % BURNER
)
CHILD_START = assemble("callvalue 1 sstore number 2 sstore %d @code 0 codecopy %d 0 return_ =code" % (len(CHILD), len(CHILD))) + CHILD


def worker(is_new):
    """A contract that does what the data of its call says: for each 8 bytes an operation, a byte `a`, two bytes `b` and four bytes `c`.
    In a tree with Amsterdam it also does what is new there, which fails before the fork."""
    a = lambda deep: "dup%d 1 byte" % (deep + 1)
    b = lambda deep: "dup%d 0xe0 shr 0xffff and" % (deep + 1)
    c = lambda deep: "dup%d 0xc0 shr 0xffffffff and" % (deep + 1)
    child = "0xff 0xf8 shl address 0x58 shl or 0 mstore %s 21 mstore 0x%s 53 mstore 85 0 keccak" % (a(0), keccak(CHILD_START).hex())
    does = [
        "",
        f"{c(0)} {a(1)} sstore",
        f"{a(0)} sload {c(1)} add {a(1)} sstore",
        f"{c(0)} 0xff and 1 add number sub blockhash {a(1)} sstore",
        f"dup1 0 mstore {c(0)} {a(1)} 32 0 log2",
        f"prevrandao timestamp add basefee add coinbase add {a(1)} sstore",
        f"0 0 0 0 {c(4)} {b(5)} {PLAIN} or gas call pop",
        f"{len(CHILD_START)} @child 0 codecopy {a(0)} {len(CHILD_START)} 0 {c(3)} create2 pop",
        f"{child} dup2 0 mstore 0 0 32 0 0 dup6 gas call pop pop",
        "0 0 revert",
        f"{a(0)} tload {a(1)} sstore {c(0)} {a(1)} tstore",
        f"timestamp 0 mstore 32 0 32 0 {BEACON_ROOTS} gas staticcall pop 0 mload {a(1)} sstore",
        f"{c(0)} 0xff and 1 add number sub 0 mstore 32 0 32 0 {HISTORY} gas staticcall pop 0 mload {a(1)} sstore",
        f"selfbalance {a(1)} sstore",
        # What follows is done once more by another worker, which may take it all back.
        f"dup2 calldatasize sub dup1 dup4 0x100 calldatacopy 0 0 dup3 0x100 0 {b(6)} 3 and {WORKER} or 2 gas div call pop pop",
        f"{a(0)} sload 0 mstore 32 0 return_",
        f"0 0 0 0 0 %s gas call pop" % child.replace("dup1 1 byte", "dup6 1 byte"),
        "selfbalance 0 mstore 32 0 return_",
        f"{c(0)} 1 add number sub blockhash 0 mstore 32 0 return_",
    ]
    if is_new:
        # DUPN and SWAPN with the 17th word, and EXCHANGE of the 9th and the 16th
        deep = " ".join(str(i) for i in range(1, 17)) + ' slotnum "e680 "e780 "e800' + " swap1 pop" * 17
        does += [f"slotnum {a(1)} sstore", f"{deep} {a(1)} sstore"]
    text = "0 :loop dup1 calldatasize gt @more jumpi stop :more dup1 calldataload swap1 8 add swap1 dup1 0xf8 shr "
    text += " ".join("dup1 %d eq @do%d jumpi" % (i, i) for i in range(1, len(does))) + " pop pop @loop jump "
    text += " ".join(":do%d pop %s pop @loop jump" % (i, what) for i, what in enumerate(does) if i)
    return assemble(text + ' =child "' + CHILD_START.hex())


# How often each operation comes. The 17th and the 18th are only for `eth_call`.
OPERATIONS = dict(enumerate([30, 12, 6, 10, 4, 8, 8, 8, 1, 4, 3, 4, 3, 5, 1, 3], 1))
NEW_OPERATIONS = OPERATIONS | {19: 5, 20: 5}

SENDERS = list(range(1, 13))
AUTHORITIES = list(range(101, 105))


def tracked(is_new):
    """The accounts that the chains use, with their slots"""
    out = {address_of(k): [] for k in SENDERS}
    own = ["0x%040x" % (WORKER | i) for i in range(4)] + [address_of(k) for k in AUTHORITIES]
    for one in own:
        out[one] = list(range(16))
        for salt in range(SALTS):
            out[hexed(keccak(b"\xff" + raw(one) + salt.to_bytes(32, "big") + keccak(CHILD_START))[12:])] = list(range(8))
    if is_new:
        out |= {BUILDERS: list(range(12)), BUILDER_EXITS: list(range(8))}
    out |= {"0x%040x" % (PLAIN | i): [] for i in range(24)} | {"0x%040x" % (BURNER | i): [] for i in range(0, 256, 4)}
    return out | {WITHDRAWALS: [0, 1, 2, 3, 4, 5, 6], CONSOLIDATIONS: [0, 1, 2, 3, 4, 5, 6, 7], HISTORY: [], BEACON_ROOTS: []}


def genesis(dice, is_new=False):
    with open(drive.NEWER if is_new else drive.GENESIS) as f:
        out = json.load(f)
    first = 1000
    times = sorted(dice.randrange(first, first + (300 if is_new else 900)) for _ in range(2))
    schedule = {name: {"target": t, "max": m, "baseFeeUpdateFraction": f} for name, (t, m, f) in FRACTIONS.items()}
    out["config"] |= {"bpo1Time": times[0], "bpo2Time": times[1] + 1}
    if is_new:
        out["config"]["amsterdamTime"] = times[1] + 1 + dice.choice([0, dice.randrange(600)])
        # Without numbers of its own, it leaves those for blobs as they are.
        if dice.random() < 0.5:
            out["config"]["blobSchedule"].pop("amsterdam")
    out["config"]["blobSchedule"] |= schedule
    out["timestamp"] = hex(first)
    # Low, so that random balances and fees meet now and then
    out["baseFeePerGas"] = hex(10**9)
    for key in SENDERS:
        out["alloc"][address_of(key)[2:]] = {"balance": hex(10**24)}
    code = worker(is_new)
    for i in range(4):
        slots = {wide(dice.randrange(16)): wide(dice.randrange(1, 2**32)) for _ in range(6)}
        out["alloc"]["%040x" % (WORKER | i)] = {"nonce": "0x1", "balance": hex(10**20), "code": hexed(code), "storage": slots}
    return out


# Transactions and blocks


def orders(dice, count, is_new=False):
    """Data for a worker. Slots are few, so that blocks change what others have changed."""
    out = b""
    for _ in range(count):
        odds = NEW_OPERATIONS if is_new else OPERATIONS
        what = dice.choices(list(odds), list(odds.values()))[0]
        c = dice.choice([0, 0, 1, dice.randrange(12), dice.randrange(2**32)])
        a, b = dice.randrange(16), dice.randrange(24)
        if what in (7, 8, 16):
            a = dice.randrange(SALTS)
        if what == 8:
            b = dice.choice([0, 4, 1, 2, 3, 5, 6, 7])
        out += bytes([what, a]) + b.to_bytes(2, "big") + c.to_bytes(4, "big")
    return out


def signed(kind, body, key):
    return bytes([kind]) + rlp(body + sign(key, keccak(bytes([kind]) + rlp(body))))


def new_transaction(dice, key, nonce, tried, is_new=False):
    """A random transaction. `tried` has the nonces that the accounts with code of their own may have."""
    tip, most = dice.choice([0, 1, 10**9]), 10**11
    kinds = {"work": 50, "plain": 10, "withdraw": 5, "consolidate": 2, "delegate": 8, "blobs": 6, "create": 3, "old": 8}
    if is_new:
        kinds |= {"builder": 4, "exit": 4}
    kind = dice.choices(list(kinds), list(kinds.values()))[0]
    # New state costs much more since Amsterdam. For it, a transaction may have more than 16.7 million.
    gas, value, data = dice.choice([300_000, 1_000_000, 2_000_000] + ([6_000_000, 20_000_000] if is_new else [])), 0, b""
    to = raw("0x%040x" % (WORKER | dice.randrange(4)))
    if dice.random() < 0.3:
        to = raw(address_of(dice.choice(AUTHORITIES)))
    if kind in ("work", "delegate", "blobs", "old"):
        data = orders(dice, dice.choice([0, 1, 3, 10, 25]), is_new)
        value = dice.choice([0, 0, dice.randrange(10**18)])
    if kind == "plain":
        to, value, gas = raw("0x%040x" % (PLAIN | dice.randrange(24))), dice.choice([0, 1, 10**17]), 21_000
        if is_new:
            # A new account takes 183,600 more.
            gas = dice.choice([21_000, 250_000])
    elif kind == "withdraw":
        to, value, data = raw(WITHDRAWALS), dice.randrange(1, 100), dice.randbytes(48) + dice.choice([0, 7]).to_bytes(8, "big")
    elif kind == "builder":
        # A key, whom it pays, at least 10^9 gwei, and a signature
        amount = dice.choice([10**9, 10**9 + 7, 10**9 - 1])
        to, value, data = raw(BUILDERS), amount * 10**9 + dice.randrange(1, 100), dice.randbytes(80) + amount.to_bytes(8, "big") + dice.randbytes(96)
    elif kind == "exit":
        to, value, data = raw(BUILDER_EXITS), dice.randrange(1, 100), dice.randbytes(48)
    elif kind == "consolidate":
        to, value, data = raw(CONSOLIDATIONS), dice.randrange(1, 100), dice.randbytes(96)
    elif kind == "create":
        to, data, value = b"", CHILD_START, dice.randrange(5)
    access = []
    if kind != "plain" and dice.random() < 0.2:
        access = [[raw("0x%040x" % (WORKER | dice.randrange(4))), [dice.randrange(16).to_bytes(32, "big")]]]
    if kind == "delegate":
        lists = []
        for _ in range(dice.randrange(1, 4)):
            who = dice.choice(AUTHORITIES)
            goal = dice.choice([bytes(20), raw("0x%040x" % (WORKER | dice.randrange(4)))])
            body = [dice.choice([0, CHAIN]), goal, dice.randrange(tried[who], tried[who] + 2)]
            lists.append(body + sign(who, keccak(b"\x05" + rlp(body))))
        return signed(4, [CHAIN, nonce, tip, most, gas, to, value, data, access, lists], key)
    if kind == "blobs":
        hashes = [drive.BLOB_HASH] * dice.randrange(1, 4)
        return signed(3, [CHAIN, nonce, tip, most, gas, to, value, data, access, 10**9, hashes], key)
    if kind == "old":
        body = [nonce, most // 10, gas, to, value, data]
        odd, r, s = sign(key, keccak(rlp(body + [CHAIN, 0, 0])))
        return rlp(body + [CHAIN * 2 + 35 + odd, r, s])
    return signed(2, [CHAIN, nonce, tip, most, gas, to, value, data, access], key)


def trie_root(items):
    """The root of a list, as in a header"""

    def path(nibbles, is_leaf):
        nibbles = ([2 * is_leaf + 1] if len(nibbles) % 2 else [2 * is_leaf, 0]) + nibbles
        return bytes(16 * a + b for a, b in zip(nibbles[::2], nibbles[1::2]))

    def named(node):
        return node if len(rlp(node)) < 32 else keccak(rlp(node))

    def build(pairs, deep):
        if len(pairs) == 1:
            return [path(pairs[0][0][deep:], 1), pairs[0][1]]
        same = deep
        while len({tuple(k[same : same + 1]) for k, _ in pairs}) == 1:
            same += 1
        if same > deep:
            return [path(pairs[0][0][deep:same], 0), named(build(pairs, same))]
        out = [b""] * 17
        for x in range(16):
            under = [(k, v) for k, v in pairs if len(k) > deep and k[deep] == x]
            if under:
                out[x] = named(build(under, deep + 1))
        for k, v in pairs:
            if len(k) == deep:
                out[16] = v
        return out

    if not items:
        return keccak(b"\x80")
    pairs = [([x for b in rlp(i) for x in (b >> 4, b & 15)], item) for i, item in enumerate(items)]
    return keccak(rlp(build(pairs, 0)))


EMPTY_UNCLES = keccak(rlp([]))


def hash_of(call):
    """What the hash of a payload has to be. `call` has the four parameters of `engine_newPayloadV4`, or of V5 since Amsterdam."""
    p, _, beacon_root, requests = call
    q = lambda name: number(p[name])
    gifts = [[number(w["index"]), number(w["validatorIndex"]), raw(w["address"]), number(w["amount"])] for w in p["withdrawals"]]
    listed = hashlib.sha256(b"".join(hashlib.sha256(raw(r)).digest() for r in requests)).digest()
    fields = [raw(p["parentHash"]), EMPTY_UNCLES, raw(p["feeRecipient"]), raw(p["stateRoot"]), trie_root([raw(t) for t in p["transactions"]])]
    fields += [raw(p["receiptsRoot"]), raw(p["logsBloom"]), 0, q("blockNumber"), q("gasLimit"), q("gasUsed"), q("timestamp"), raw(p["extraData"])]
    fields += [raw(p["prevRandao"]), bytes(8), q("baseFeePerGas"), trie_root([rlp(g) for g in gifts]), q("blobGasUsed"), q("excessBlobGas")]
    fields += [raw(beacon_root), listed]
    if "blockAccessList" in p:
        fields += [keccak(raw(p["blockAccessList"])), q("slotNumber")]
    return hexed(keccak(rlp(fields)))


def method_of(call):
    """The version of `engine_newPayload` that takes this payload"""
    return "engine_newPayloadV5" if "blockAccessList" in call[0] else "engine_newPayloadV4"


def is_wrong_form(call, new_from):
    """Whether a payload has the fields of one fork and a time of the other. Then no version of `engine_newPayload` takes it."""
    return ("blockAccessList" in call[0]) != (number(call[0]["timestamp"]) >= new_from)


def parts_of(data, at=0):
    """What this RLP stands for: bytes, or a list of such"""
    begin, end, is_list = split_rlp(data, at)
    if not is_list:
        return data[begin:end]
    out = []
    while begin < end:
        out.append(parts_of(data, begin))
        begin = split_rlp(data, begin)[1]
    return out


def another_list(dice, text):
    """An access list of the right form that isn't the one of the block: another order, an account too many or too few, or another number
    in it"""
    accounts = parts_of(raw(text))
    i, j = dice.randrange(len(accounts)), dice.randrange(len(accounts))
    way = dice.choice(["order", "twice", "gone", "more", "index", "value", "reads"])
    # The address, slots with their changes, slots only read, and changes of the balance, the nonce and the code
    one = accounts[i]
    if way == "order":
        accounts[i], accounts[j] = accounts[j], accounts[i]
    elif way == "twice":
        accounts.insert(i, one)
    elif way == "gone":
        accounts.pop(i)
    elif way == "more":
        accounts = sorted(accounts + [[dice.randbytes(20), [], [], [], [], []]])
    elif way in ("index", "value"):
        changes = [c for a in accounts for c in [c for slot in a[1] for c in slot[1]] + a[3] + a[4] + a[5]]
        if not changes:
            return None
        at = 0 if way == "index" else 1
        change = dice.choice(changes)
        change[at] = int.from_bytes(change[at], "big") + 1 if at == 0 or len(change[1]) <= 32 else change[at] + b"\0"
    elif way == "reads":
        if one[2] and dice.random() < 0.5:
            one[2].pop(dice.randrange(len(one[2])))
        else:
            one[2] = sorted(one[2] + [bytes([dice.randrange(17, 256)])])
    out = hexed(rlp(accounts))
    return None if out == text else out


def is_in_order(text):
    """Whether the accounts, slots and parts of an access list rise, and none is there twice. EIP-7928 wants that of every list."""

    def rises(them):
        return all(a < b for a, b in zip(them, them[1:]))

    def numbers(them):
        return [int.from_bytes(it, "big") for it in them]

    accounts = parts_of(raw(text))
    for _, slots, reads, *changes in accounts:
        written, reads = numbers(slot[0] for slot in slots), numbers(reads)
        parts = [slot[1] for slot in slots] + changes
        if not rises(written) or not rises(reads) or set(written) & set(reads) or not all(rises(numbers(c[0] for c in it)) for it in parts):
            return False
    return rises([it[0] for it in accounts])


def no_list(dice, text):
    """Bytes that aren't an access list at all"""
    whole = raw(text)
    accounts = parts_of(whole)
    one = dice.choice(accounts)
    way = dice.choice(["cut", "longer", "nothing", "string", "fields", "address", "zero"])
    if way in ("cut", "longer", "nothing", "string"):
        return hexed({"cut": whole[:-1], "longer": whole + b"\xc0", "nothing": b"", "string": b"\x80"}[way])
    if way == "fields":
        one.pop()
    elif way == "address":
        one[0] = one[0][1:]
    else:
        one[2] = [b"\0\1"] + one[2]
    return hexed(rlp(accounts))


def turned(text, dice):
    """The same bytes with one bit turned"""
    b = bytearray(raw(text))
    b[dice.randrange(len(b))] ^= 1 << dice.randrange(8)
    return hexed(bytes(b))


def spoil(dice, block, parent, uncle, new_from):
    """Another block that breaks a rule, and what is wrong. `is_early` says that it shows without the parent's state."""
    call = json.loads(json.dumps(block["call"]))
    p, is_early, is_named = call[0], False, True
    kinds = ["state", "receipts", "bloom", "gas", "limit", "fee", "time", "blob gas", "requests", "number", "withdrawal", "parent"]
    kinds += ["gone", "twice", "extra", "name", "hashes", "empty"]
    if "blockAccessList" in p:
        kinds += ["list"] * 9 + ["form"] * 2
    kind = dice.choice(kinds)
    if kind == "state":
        p["stateRoot"] = dice.choice([turned(p["stateRoot"], dice), parent["call"][0]["stateRoot"] if parent["call"] else ZERO])
    elif kind == "receipts":
        p["receiptsRoot"] = turned(p["receiptsRoot"], dice)
    elif kind == "bloom":
        p["logsBloom"] = turned(p["logsBloom"], dice)
    elif kind == "gas":
        p["gasUsed"] = hex(number(p["gasUsed"]) + dice.choice([1, 21000]))
    elif kind == "limit":
        before = number(parent["block"]["gasLimit"])
        p["gasLimit"] = hex(before + dice.choice([-1, 1]) * (before // 1024))
    elif kind == "fee":
        p["baseFeePerGas"] = hex(number(p["baseFeePerGas"]) + 1)
    elif kind == "time":
        p["timestamp"] = hex(parent["time"] - dice.choice([0, 1]))
    elif kind == "blob gas":
        p["excessBlobGas"] = hex(number(p["excessBlobGas"]) + BLOB_GAS)
    elif kind == "requests":
        call[3] = call[3][1:] if call[3] else ["0x01" + "00" * 76]
    elif kind == "number":
        p["blockNumber"] = hex(number(p["blockNumber"]) + 1)
    elif kind == "withdrawal":
        p["withdrawals"].append({"index": "0x99", "validatorIndex": "0x1", "address": "0x" + "ee" * 20, "amount": "0x1"})
    elif kind == "parent" and uncle:
        p["parentHash"] = uncle["hash"]
    elif kind in ("gone", "twice") and p["transactions"]:
        at = dice.randrange(len(p["transactions"]))
        p["transactions"][at : at + 1] = [] if kind == "gone" else [p["transactions"][at]] * 2
        call[1] = [hexed(drive.BLOB_HASH)] * sum(blobs_in(raw(t)) for t in p["transactions"])
    elif kind == "extra":
        p["extraData"], is_early = "0x" + "11" * 33, True
    elif kind == "name":
        p["blockHash"], is_early, is_named = turned(p["blockHash"], dice), True, False
    elif kind == "hashes":
        call[1], is_early = call[1] + [wide(1 << 248)], True
        # The hash is that of a valid block. So the client must not keep it as invalid.
        is_named = False
    elif kind == "empty":
        p["transactions"].append("0x")
        is_early = True
    elif kind == "list" and (other := another_list(dice, p["blockAccessList"])):
        p["blockAccessList"] = other
    elif kind == "form":
        p["blockAccessList"], is_early = no_list(dice, p["blockAccessList"]), True
    else:
        return None
    if is_wrong_form(call, new_from):
        return None
    if is_named:
        p["blockHash"] = hash_of(call)
    return {"call": call, "hash": p["blockHash"], "parent": p["parentHash"], "wrong": kind, "is_early": is_early, "is_named": is_named}


def split_rlp(data, at):
    """Where the item at `at` begins inside, where it ends, and whether it is a list"""
    first = data[at]
    if first < 0x80:
        return at, at + 1, False
    is_list, size = first >= 0xC0, first - (0xC0 if first >= 0xC0 else 0x80)
    if size < 56:
        return at + 1, at + 1 + size, is_list
    count = size - 55
    size = int.from_bytes(data[at + 1 : at + 1 + count], "big")
    return at + 1 + count, at + 1 + count + size, is_list


def gas_of(tx):
    is_old = tx[0] >= 0xC0
    fields = parts_of(tx, 0 if is_old else 1)
    return int.from_bytes(fields[2 if is_old else 4], "big")


def blobs_in(tx):
    if tx[0] != 3:
        return 0
    at = split_rlp(tx, 1)[0]
    for _ in range(10):
        at = split_rlp(tx, at)[1]
    begin, end, _ = split_rlp(tx, at)
    return (end - begin) // 33


# The clients


class Client:
    """A running client. `kind` is ethblood or rattle."""

    def __init__(self, kind, program, genesis_file, folder, more=()):
        self.kind, self.program, self.genesis, self.folder, self.more = kind, program, genesis_file, folder, list(more)
        self.process = None
        self.secret = b"\x42" * 32
        self.jwt = folder + ".jwt"
        with open(self.jwt, "w") as f:
            f.write("0x" + self.secret.hex())
        self.log = folder + ".log"

    def command(self, engine, public):
        if self.kind == "ethblood":
            command = [self.program, "--genesis", self.genesis, "--folder", self.folder, "--jwt-secret", self.jwt]
            return command + ["--engine-port", str(engine), "--port", str(public)]
        os.makedirs(self.folder, exist_ok=True)
        command = [self.program, "--genesis", self.genesis, "--data", self.folder, "--jwt", self.jwt, "--testing", "on"]
        return command + ["--engine", "127.0.0.1:%d" % engine, "--rpc", "127.0.0.1:%d" % public]

    def start(self, patience=60):
        """Says whether it runs. If not, its last words are in `said`."""
        engine, public = free_port(), free_port()
        command = self.command(engine, public)
        with open(self.log, "ab") as log:
            begin = log.tell()
            self.process = subprocess.Popen(command + self.more, stdout=log, stderr=log)
        self.engine, self.public = Port(engine, self.secret), Port(public)
        end = time.time() + patience
        while time.time() < end:
            if self.process.poll() is not None:
                break
            try:
                self.ports = engine, public
                self.public("eth_chainId")
                self.engine("eth_chainId")
                self.said = self.tail(begin)
                return True
            except OSError:
                self.engine, self.public = Port(engine, self.secret), Port(public)
                time.sleep(0.01)
        self.end(signal.SIGKILL)
        self.said = self.tail(begin)
        return False

    def tail(self, begin=0):
        """What the program has said since then. The end is enough of a long list, but what is lost stands at its beginning."""
        with open(self.log, "rb") as log:
            log.seek(begin)
            text = log.read().decode(errors="replace").strip()
            return text if len(text) < 6000 else text[:3000] + " ... " + text[-3000:]

    def end(self, how):
        if self.process and self.process.poll() is None:
            self.process.send_signal(how)
            try:
                self.process.wait(30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
                return None
        return self.process.returncode if self.process else None

    def many(self, calls, port=None):
        """The answers to a list of calls, each a result or an `Error`"""
        out = []
        for at in range(0, len(calls), 100):
            body = [{"jsonrpc": "2.0", "id": i, "method": m, "params": list(p)} for i, (m, *p) in enumerate(calls[at : at + 100])]
            status, answer = (port or self.public).post(json.dumps(body))
            assert status == 200, (status, answer[:300])
            found = {one["id"]: one for one in json.loads(answer)}
            out += [Error(found[i]["error"]) if "error" in found[i] else found[i]["result"] for i in range(len(body))]
        return out


class Error(str):
    def __new__(cls, it):
        out = super().__new__(cls, "%s %s" % (it.get("code"), it.get("message")))
        out.code = it.get("code")
        return out

    def is_about_an_old_state(self):
        """Both clients say it like Geth. Any other error is a fault, also for a question that may have no answer."""
        return "missing trie node" in self


# A tree of blocks


def make(program, seed, is_new=False):
    """Has eth-rattle build a tree. Gives the genesis, the blocks by their hashes in the order in which they were made, and the facts."""
    dice = random.Random("tree %d" % seed)
    # A long one goes beyond what the client keeps ready, 128 blocks. In a narrow one, all branches are short.
    shape = dice.choice(["bushy", "bushy", "bushy", "narrow", "long"])
    many = {"bushy": dice.randrange(30, 90), "narrow": dice.randrange(136, 150), "long": dice.randrange(180, 260)}[shape]
    slots = tracked(is_new)
    keys = {who: [wide(x) for x in all] for who, all in slots.items()}
    with tempfile.TemporaryDirectory() as folder:
        with open(folder + "/genesis.json", "w") as f:
            json.dump(start := genesis(dice, is_new), f)
        client = Client("rattle", program, folder + "/genesis.json", folder + "/data")
        assert client.start(), client.said
        try:
            return grow(client, dice, shape, many, keys, seed, start)
        finally:
            client.end(signal.SIGKILL)


def look(client, keys, at):
    """The accounts and slots after a block, each account as [nonce, balance, code hash, root, slots]"""
    calls = [("eth_getProof", who, all, at) for who, all in keys.items()]
    out = {}
    for who, it in zip(keys, client.many(calls)):
        assert not isinstance(it, Error), it
        own = [s["value"] for s in it["storageProof"]]
        out[who] = [it["nonce"], it["balance"], it["codeHash"], it["storageHash"], own]
    return out


def grow(client, dice, shape, many, keys, seed, start):
    ask = client.public
    new_from = start["config"].get("amsterdamTime", NEVER)
    first = ask("eth_getBlockByNumber", "0x0", True)
    root = {"hash": first["hash"], "parent": None, "call": None, "wrong": None, "number": 0, "time": number(first["timestamp"])}
    root |= {"block": first, "receipts": [], "state": look(client, keys, "latest"), "nonces": {k: 0 for k in SENDERS}}
    blocks, valid = {root["hash"]: root}, [root]
    waiting = {}
    tip = root
    while len(valid) <= many:
        # Mostly the present branch goes on. Otherwise a new one leaves from a block near it, or from anywhere.
        near = [b for b in valid if abs(b["number"] - tip["number"]) < (8 if shape != "narrow" else 3)]
        odds = {"bushy": [70, 20, 10], "narrow": [96, 4, 0], "long": [94, 4, 2]}[shape]
        parent = dice.choices([tip, dice.choice(near), dice.choice(valid[-150:])], odds)[0]
        at = parent["time"] + dice.choice([1, 12, 12, 12, dice.randrange(1, 40)])
        root_word = hexed(dice.randbytes(32))
        gifts = [
            {
                "index": hex(parent["number"] * 16 + i),
                "validatorIndex": hex(dice.randrange(100)),
                "address": "0x%040x" % (PLAIN | dice.randrange(24)),
                "amount": hex(dice.choice([0, 1, dice.randrange(10**9)])),
            }
            for i in range(dice.choice([0, 0, 1, 4]))
        ]
        attributes = {"timestamp": hex(at), "prevRandao": hexed(dice.randbytes(32)), "withdrawals": gifts, "parentBeaconBlockRoot": root_word}
        attributes["suggestedFeeRecipient"] = "0x%040x" % (PLAIN | dice.randrange(24))
        if at >= new_from:
            attributes |= {"slotNumber": hex(at // 12), "targetGasLimit": hex(dice.choice([60_000_000, 50_000_000, 70_000_000]))}
        # Some transactions of other branches come again, if their nonces fit.
        nonces, sent, blobs = dict(parent["nonces"]), [], 0
        tried = {k: number(parent["state"][address_of(k)][0]) for k in AUTHORITIES}
        for _ in range(dice.choice([0, 1, 2, 5, 9]) if shape == "bushy" else dice.choice([0, 1, 2])):
            key = dice.choice(SENDERS)
            old = waiting.setdefault((key, nonces[key]), [])
            tx = dice.choice(old) if old and dice.random() < 0.7 else new_transaction(dice, key, nonces[key], tried, new_from != NEVER)
            if blobs + blobs_in(tx) > 9 or at < new_from and gas_of(tx) > 1 << 24:
                continue
            blobs += blobs_in(tx)
            if tx not in old:
                old.append(tx)
            sent.append(tx)
            nonces[key] += 1
        built = client.many([("testing_buildBlockV1", parent["hash"], attributes, [hexed(t) for t in sent], hexed(b"r%d" % len(blocks)))])[0]
        assert not isinstance(built, Error), (seed, built)
        payload = built["executionPayload"]
        if at < new_from:
            payload.pop("blockAccessList", None)
            payload.pop("slotNumber", None)
        call = [payload, [hexed(drive.BLOB_HASH)] * blobs, root_word, built["executionRequests"]]
        name = payload["blockHash"]
        assert name == hash_of(call), "the hash of a payload comes out otherwise here"
        answer = client.engine(method_of(call), *call)
        assert answer["status"] == "VALID", (seed, answer)
        chosen = client.engine("engine_forkchoiceUpdatedV3", {"headBlockHash": name, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}, None)
        assert chosen["payloadStatus"]["status"] == "VALID", (seed, chosen)
        shown, receipts = client.many([("eth_getBlockByHash", name, True), ("eth_getBlockReceipts", name)])
        new = {"hash": name, "parent": parent["hash"], "call": call, "wrong": None, "number": parent["number"] + 1, "time": at}
        new |= {"block": shown, "receipts": receipts, "state": look(client, keys, "latest"), "nonces": nonces}
        blocks[name] = new
        valid.append(new)
        tip = new
        if dice.random() < (0.3 if shape == "bushy" else 0.15):
            uncles = [b for b in valid if b["number"] == parent["number"] and b is not parent]
            bad = spoil(dice, new, parent, dice.choice(uncles) if uncles else None, new_from)
            if bad and bad["hash"] not in blocks or bad and not bad["is_named"]:
                answer = client.engine(method_of(bad["call"]), *bad["call"])
                assert answer["status"] == "INVALID", (seed, bad["wrong"], answer)
                bad["number"] = new["number"]
                # What has another block's name can't be found by it.
                blocks[bad["hash"] if bad["is_named"] else "%s/%d" % (bad["hash"], len(blocks))] = bad
                last = bad
                for _ in range(dice.choice([0, 1, 1, 3]) if bad["is_named"] else 0):
                    call = json.loads(json.dumps(new["call"]))
                    call[0] |= {"parentHash": last["hash"], "blockNumber": hex(last["number"] + 1)}
                    call[0]["timestamp"] = hex(new["time"] + 12 * (last["number"] + 1 - new["number"]))
                    if is_wrong_form(call, new_from):
                        break
                    call[0]["blockHash"] = hash_of(call)
                    last = {"hash": call[0]["blockHash"], "parent": last["hash"], "call": call, "wrong": "ancestor", "number": last["number"] + 1}
                    last |= {"is_early": False, "is_named": True}
                    blocks[last["hash"]] = last
    return blocks, start


def save(blocks, start, seed, path):
    """Only what a block has changed is written of the state after it."""
    out = []
    for key, b in blocks.items():
        b = dict(b, key=key)
        if b["wrong"] is None:
            b.pop("nonces", None)
            if b["parent"]:
                before = blocks[b["parent"]]["state"]
                b["state"] = {who: it for who, it in b["state"].items() if before[who] != it}
        out.append(b)
    with lzma.open(path + ".new", "wt") as f:
        json.dump({"seed": seed, "genesis": start, "blocks": out}, f)
    os.replace(path + ".new", path)


class Tree:
    def __init__(self, path):
        with lzma.open(path, "rt") as f:
            it = json.load(f)
        self.seed, self.genesis, self.blocks = it["seed"], it["genesis"], {}
        # Where each transaction is: in which blocks, and at which place
        self.places = {}
        self.ways = {}
        for b in it["blocks"]:
            self.blocks[b["key"]] = b
            if b["wrong"] is None:
                # First those that this block has changed, and then all others
                b["changed"] = sorted(b["state"])
                if b["parent"]:
                    b["state"] = {**self.blocks[b["parent"]]["state"], **b["state"]}
                else:
                    self.root = b["key"]
                    b["changed"] = [w for w in b["changed"] if b["state"][w][:2] != ["0x0", "0x0"]]
                self.ways[b["key"]] = self.ways.get(b["parent"], []) + [b["key"]]
                for i, one in enumerate(b["receipts"]):
                    self.places.setdefault(one["transactionHash"], []).append((b["key"], i))
        self.valid = [k for k, b in self.blocks.items() if b["wrong"] is None]
        self.bad = [k for k, b in self.blocks.items() if b["wrong"]]
        self.new_from = self.genesis["config"].get("amsterdamTime", NEVER)
        self.slots = tracked(self.new_from != NEVER)

    def touched(self, block):
        """The accounts that a block has changed"""
        return block["changed"] or self.blocks[self.root]["changed"]

    def way(self, key):
        """The valid blocks from the first one to this one, by their numbers"""
        return self.ways[key]

    def leads_to(self, old, last):
        way, at = self.ways[last], self.blocks[old]["number"]
        return at < len(way) and way[at] == old

    def last_valid(self, key):
        """The last valid block before one that isn't"""
        key = self.blocks[key]["parent"]
        while self.blocks[key]["wrong"]:
            key = self.blocks[key]["parent"]
        return key


# What is done with it


def plan(tree, seed, kills, much=1.0):
    """A list of what happens. It depends on nothing but the tree and the seed, so that several clients can be compared."""
    dice = random.Random("play %s %d" % (tree.seed, seed))
    has, out = {tree.root}, []
    head = safe = final = tree.root
    newest = tree.root
    left = [k for k in tree.valid if k != tree.root]
    bad = list(tree.bad)
    # Now and then hundreds of blocks come before the next choice, or nothing is ever finalized, so that the head may go far back.
    # Blocks become final only on the way to one of the longest branches, or soon no other head would be left.
    goal = tree.way(sorted(tree.valid, key=lambda k: tree.blocks[k]["number"])[-1 - dice.randrange(min(5, len(tree.valid)))])
    often, moves = dice.choice([0.5, 0.5, 0.5, 0.03]), dice.choice([0.3, 0.3, 0.05, 0])
    while left or bad:
        what = dice.choices(["give", "choose", "ask"], [1, often, 0.5 * much])[0]
        if what == "give":
            c = dice.random() if left else 0.6 + 0.4 * dice.random() ** 0.2
            if c < 0.6:
                ready = [k for k in left if tree.blocks[k]["parent"] in has]
                on = [k for k in ready if tree.blocks[k]["parent"] in (newest, head)]
                key = dice.choice(on) if on and dice.random() < 0.7 else dice.choice(ready)
                has.add(key)
                left.remove(key)
                newest = key
                if dice.random() < 0.1:
                    # At once with itself, a child or another block, over two connections
                    children = [k for k in left if tree.blocks[k]["parent"] == key]
                    out.append(("both", key, dice.choice([key, dice.choice(children or left or [key])])))
                    continue
            elif c < 0.74:
                key = dice.choice([k for k in left if tree.blocks[k]["parent"] not in has] or [newest])
            elif c < 0.82:
                key = dice.choice(sorted(has))
            elif bad and dice.random() < 0.8:
                # Mostly those whose parents were here, so that something is found out about them
                ready = [k for k in bad if tree.blocks[k]["parent"] in has or tree.blocks[tree.blocks[k]["parent"]]["wrong"]]
                key = dice.choice(ready or bad)
                if key in ready or not left:
                    bad.remove(key)
            else:
                key = dice.choice(tree.bad or [newest])
            if key != tree.root:
                out.append(("give", key))
        elif what == "choose":
            c, named = dice.random(), None
            may = [k for k in tree.valid if k in has and tree.leads_to(final, k)]
            if c < 0.5:
                named = newest if newest in may else may[-1]
            elif c < 0.8:
                named = dice.choice(may)
            elif c < 0.86:
                out.append(("choose", hexed(dice.randbytes(32)), safe, final, None))
            elif c < 0.94:
                key = dice.choice(tree.bad or [None])
                if key and tree.blocks[key]["is_named"]:
                    out.append(("choose", key, safe, final, None))
            elif c < 0.97:
                # A safe or finalized block of another branch, or one that nobody knows
                aside = [k for k in tree.valid if k in has and not tree.leads_to(k, head)] + [hexed(dice.randbytes(32))]
                pair = [dice.choice(aside), final]
                dice.shuffle(pair)
                out.append(("choose", head, *pair, None))
            else:
                old = tree.way(final)[:-1]
                if old:
                    # No block may be built on such a head, and the choice may be passed over.
                    out.append(("choose", dice.choice(old), *dice.choice([(safe, final), (ZERO, ZERO)]), [2**32, dice.randrange(2**32)]))
            if named:
                way = tree.way(named)
                begin = tree.blocks[final]["number"]
                if dice.random() < moves:
                    common = sum(a == b for a, b in zip(way, goal)) - 1
                    begin = min(begin + dice.choice([0, 0, 1, 2, 3]), max(begin, common))
                    final = way[begin]
                if not tree.leads_to(safe, named) or tree.blocks[safe]["number"] < begin or dice.random() < 0.4:
                    safe = way[dice.randrange(begin, len(way))]
                head = named
                build = None
                if dice.random() < 0.12:
                    build = [tree.blocks[head]["time"] + dice.randrange(1, 30), dice.randrange(2**32)]
                out.append(("choose", head, safe, final, build))
        else:
            out.append(("ask", dice.randrange(2**32), dice.choice([5, 10, 40])))
    best = max((k for k in tree.valid if tree.leads_to(final, k)), key=lambda k: tree.blocks[k]["number"])
    out += [("choose", best, best, final, None), ("ask", dice.randrange(2**32), 60), ("all",)]
    for _ in range(kills):
        way = dice.choice(["TERM", "KILL", "REST", "BLOW", "BLOW", "BLOW"])
        # Mostly while there is something in the middle of it
        out.insert(dice.randrange(len(out) - 2), ("stop", way, 10 ** dice.uniform(-1.5, 1.8) / 1000, dice.random() < 0.25))
    return out


class Wrong(Exception):
    """A client has answered wrongly."""


class Noticed(Exception):
    """A client says itself that something is wrong with its files."""


def difference(a, b, at=""):
    """Where two values of JSON differ first, or nothing. `b` is what the maker said."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return "%s.%s is only in %s" % (at, k, "the answer" if k in a else "the facts")
            if found := difference(a[k], b[k], at + "." + k):
                return found
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return "%s has %d items and not %d" % (at, len(a), len(b))
        return next((d for i, (x, y) in enumerate(zip(a, b)) if (d := difference(x, y, "%s[%d]" % (at, i)))), None)
    return None if a == b else "%s is %s and not %s" % (at, str(a)[:200], str(b)[:200])


class Player:
    """Plays one plan with one client, with the model of what that has to know"""

    def __init__(self, tree, client, counts, table=0):
        self.tree, self.client, self.counts = tree, client, counts
        self.sure, self.maybe, self.known_bad = {tree.root}, set(), set()
        self.heads = [(tree.root, None, None)]
        self.said = []
        self.at = 0
        self.problem = None
        # The blocks that the client has built itself. None of them is ever chosen.
        self.own = set()
        # Whether its files have been changed, so that an error is a good answer
        self.is_damaged = False
        # eth-rattle may drop the branches that don't lead to the finalized block.
        self.prunes = client.kind != "ethblood"

    def wrong(self, what):
        heads = " or ".join("/".join(self.tell(k) for k in it) for it in self.heads)
        raise Wrong("step %d, heads %s: %s" % (self.at, heads, what))

    def count(self, what, by=1):
        self.counts[what] += by

    # Blocks

    def give(self, key, call=None):
        b = self.tree.blocks[key]
        return self.judge_block(b, self.client.engine.full(method_of(b["call"]), *b["call"]))

    def both(self, one, two):
        """Two blocks at the same time. The second one may be the child of the first."""
        answers, port = [], Port(self.client.ports[0], self.client.secret)

        def send():
            try:
                call = self.tree.blocks[two]["call"]
                answers.append(port.full(method_of(call), *call))
            except (OSError, ValueError, AssertionError, drive.http.client.HTTPException):
                # The client was ended, or it has ended by itself.
                pass

        beside = threading.Thread(target=send)
        beside.start()
        call = self.tree.blocks[one]["call"]
        answer = self.client.engine.full(method_of(call), *call)
        beside.join()
        if not answers:
            raise OSError("no answer to the second of two blocks at once")
        if one not in self.sure:
            self.maybe.add(one)
        self.count("two blocks at once")
        if two != one:
            self.judge_block(self.tree.blocks[two], answers[0])
        self.judge_block(self.tree.blocks[one], answer)
        if two == one:
            self.judge_block(self.tree.blocks[two], answers[0])

    def judge_block(self, b, answer):
        if "error" in answer:
            if self.is_damaged:
                raise Noticed(answer["error"]["message"])
            self.wrong("block %s (%s) got the error %s" % (b["key"][:10], b["wrong"], answer["error"]))
        answer = answer["result"]
        status, last = answer["status"], answer["latestValidHash"]
        waits, key, parent = status in ("SYNCING", "ACCEPTED") and last is None, b["key"], b["parent"]
        what = "block %s of number %d (%s)" % (key[:10], b["number"], b["wrong"] or "valid")
        on_sure, on_maybe = parent in self.sure, parent in self.maybe or key in self.maybe
        if b["wrong"] is None and not on_sure:
            # A client may keep it, and run it by itself once its parent comes.
            self.maybe.add(key)
        self.said.append((self.at, status))
        if b["wrong"] is None:
            is_right = status == "VALID" and last == key and (on_sure or on_maybe)
            if waits and (not on_sure or self.prunes):
                self.count("blocks that wait for their parents" if not on_sure else "blocks not run though the parent is known")
                return
            if not is_right:
                self.wrong("%s: %s, though its parent is %s" % (what, answer, "known" if on_sure else "unknown"))
            self.count("valid blocks" if key not in self.sure else "valid blocks once more")
            self.learn(key)
            return
        if b["wrong"] == "ancestor":
            goal = self.tree.last_valid(key)
            is_known = parent in self.known_bad or key in self.known_bad
            if waits and not is_known:
                self.count("children of invalid blocks that wait")
                return
            if status != "INVALID" or last != goal:
                self.wrong("%s: %s, and the last valid block is %s" % (what, answer, goal[:10]))
            self.count("children of invalid blocks refused")
            self.known_bad.add(key)
            return
        if waits and not on_sure and key not in self.known_bad and (not b["is_early"] or b["wrong"] == "extra"):
            self.count("invalid blocks that wait for their parents")
            return
        goals = [None] if b["is_early"] and b["wrong"] != "extra" else [None, parent] if b["wrong"] == "extra" or not on_sure else [parent]
        if b["wrong"] == "list" and on_sure and not is_in_order(b["call"][0]["blockAccessList"]):
            # Whether that is still a list, or one that can't be read, the specification leaves open.
            goals = [None, parent]
        if status != "INVALID" or last not in goals:
            self.wrong("%s: %s on %s" % (what, answer, parent[:10]))
        self.count("invalid blocks refused")
        if b["is_named"] and last:
            self.known_bad.add(key)

    def learn(self, key):
        while key not in self.sure:
            self.sure.add(key)
            self.maybe.discard(key)
            key = self.tree.blocks[key]["parent"]

    # The head

    def choose(self, head, safe, final, build):
        state = {"headBlockHash": head, "safeBlockHash": safe, "finalizedBlockHash": final}
        attributes = None
        if build:
            attributes = {"timestamp": hex(build[0]), "prevRandao": wide(build[1]), "suggestedFeeRecipient": "0x%040x" % PLAIN}
            attributes |= {"withdrawals": [{"index": "0x7", "validatorIndex": "0x1", "address": "0x%040x" % (PLAIN | 1), "amount": "0x9"}]}
            attributes["parentBeaconBlockRoot"] = wide(build[1] + 1)
            if build[0] >= self.tree.new_from:
                attributes |= {"slotNumber": hex(build[1] >> 8), "targetGasLimit": "0x3938700"}
        method = "engine_forkchoiceUpdatedV4" if attributes and "slotNumber" in attributes else "engine_forkchoiceUpdatedV3"
        self.judge_choice(head, safe, final, build, self.client.engine.full(method, state, attributes))

    def judge_choice(self, head, safe, final, build, answer):
        b = self.tree.blocks.get(head)
        what = "head %s of number %s" % (head[:10], b["number"] if b else "?")
        status = answer["result"]["payloadStatus"] if "result" in answer else answer["error"]
        if self.is_damaged and status.get("code", -38002) != -38002:
            raise Noticed(status["message"])
        self.said.append((self.at, status.get("status") or status.get("code")))
        if b is None or b["wrong"] or head not in self.sure and status.get("status") == "SYNCING":
            if b and b["wrong"] and head in self.known_bad or status.get("status") == "INVALID":
                goal = b and b["wrong"] and self.tree.last_valid(head)
                if status.get("status") != "INVALID" or not goal or status["latestValidHash"] != goal:
                    self.wrong("%s, which is invalid: %s, and not after %s" % (what, answer, str(goal)[:10]))
                self.count("invalid heads refused")
            elif status.get("status") != "SYNCING" or status["latestValidHash"] is not None:
                self.wrong("%s, which it can't know: %s" % (what, answer))
            else:
                self.count("unknown heads that wait")
            return
        if head not in self.sure and head not in self.maybe:
            self.wrong("%s, which it can't know: %s" % (what, answer))
        olds = {it[2] for it in self.heads}
        is_old = any(it and it != head and self.tree.leads_to(head, it) for it in olds)
        if is_old and status.get("status") == "VALID" and status["latestValidHash"] == head:
            self.count("heads before the finalized block")
            if answer["result"]["payloadId"] is not None:
                self.wrong(what + " is before the finalized block, and a block is built on it")
            self.heads += [(head, None, None), (head, *self.heads[0][1:])]
            return
        is_fit = all(it == ZERO or it in self.tree.blocks and self.tree.blocks[it]["wrong"] is None and self.tree.leads_to(it, head) for it in (safe, final))
        if not is_fit:
            if status.get("code") != -38002:
                self.wrong("%s with safe %s and finalized %s, which don't fit: %s" % (what, safe[:10], final[:10], answer))
            self.count("choices with blocks of other branches refused")
            return
        if status.get("status") == "SYNCING" and self.prunes:
            self.count("heads that wait though they are known")
            return
        if status.get("status") != "VALID" or status["latestValidHash"] != head:
            self.wrong("%s: %s" % (what, answer))
        before = self.heads[0][0]
        self.count("heads " + self.kind_of(before, head))
        self.learn(head)
        self.heads = [(head, None if safe == ZERO else safe, None if final == ZERO else final)]
        if self.prunes:
            # Whoever forgets other branches is right too.
            for key in [k for k in self.sure if not self.tree.leads_to(final, k) and not self.tree.leads_to(k, final)]:
                self.sure.discard(key)
                self.maybe.add(key)
        if (answer["result"]["payloadId"] is not None) != bool(build):
            self.wrong("%s with an order for a block %s: %s" % (what, build, answer))
        if build:
            self.build(head, build, answer["result"]["payloadId"])

    def kind_of(self, old, new):
        if old == new:
            return "again"
        if self.tree.leads_to(old, new):
            return "forward"
        return "back" if self.tree.leads_to(new, old) else "to another branch"

    def build(self, head, build, name):
        is_new = build[0] >= self.tree.new_from
        out = self.client.engine("engine_getPayloadV6" if is_new else "engine_getPayloadV5", name)
        p = out["executionPayload"]
        wanted = {"parentHash": head, "timestamp": hex(build[0]), "prevRandao": wide(build[1]), "feeRecipient": "0x%040x" % PLAIN}
        if is_new:
            wanted["slotNumber"] = hex(build[1] >> 8)
        for k, v in wanted.items():
            if p[k] != v:
                self.wrong("the built block has %s %s and not %s" % (k, p[k], v))
        call = [p, [hexed(drive.BLOB_HASH)] * sum(blobs_in(raw(t)) for t in p["transactions"]), wide(build[1] + 1), out["executionRequests"]]
        answer = self.client.engine(method_of(call), *call)
        if answer["status"] != "VALID" or hash_of(call) != p["blockHash"]:
            self.wrong("its own block on %s: %s" % (head[:10], answer))
        self.count("blocks built on the head")
        self.count("transactions in them", len(p["transactions"]))
        self.own.add(p["blockHash"])

    # Questions

    def find_heads(self):
        """Reads which blocks are chosen, and compares them with what they can be."""
        latest, safe, final, count = self.client.many(
            [("eth_getBlockByNumber", n, False) for n in ("latest", "safe", "finalized")] + [("eth_blockNumber",)]
        )
        name = lambda it: it["hash"] if isinstance(it, dict) else None
        seen = (name(latest), name(safe), name(final))
        fits = lambda one, it: one == it or one == self.tree.root and it is None or it == self.tree.root and one is None
        found = [it for it in self.heads if seen[0] == it[0] and fits(seen[1], it[1]) and fits(seen[2], it[2])]
        if not found:
            self.wrong("the client's heads are %s" % "/".join(self.tell(k) for k in seen))
        if count != self.tree.blocks[seen[0]]["block"]["number"]:
            self.wrong("eth_blockNumber is %s and the head has number %d" % (count, self.tree.blocks[seen[0]]["number"]))
        self.heads = found[:1]
        self.learn(seen[0])
        return seen[0]

    def tell(self, key):
        return "%s(%s)" % (key[:8], self.tree.blocks[key]["number"] if key in self.tree.blocks else "?") if key else "none"

    def ask(self, seed, count):
        dice = random.Random(seed)
        head = self.find_heads()
        known = [k for k in self.tree.valid if k in self.sure]
        self.check([self.question(dice, head, known) for _ in range(count)])

    def check(self, questions, client=None):
        """Asks and compares. A question is a call, a function that says what is wrong with an answer, and whether an error is right too."""
        answers = (client or self.client).many([q[0] for q in questions])
        for (call, judge, may_fail), answer in zip(questions, answers):
            if isinstance(answer, Error):
                is_allowed = may_fail and answer.is_about_an_old_state()
                if self.is_damaged and not is_allowed:
                    raise Noticed(answer)
                if not is_allowed:
                    self.wrong("%s got the error %s" % (json.dumps(call)[:300], answer))
                self.count("questions about states that aren't kept")
            elif found := judge(answer):
                self.wrong("%s: %s" % (json.dumps(call)[:300], found))
            else:
                self.count("answers")

    def question(self, dice, head, known):
        """A question whose answer the facts have. `known` are the blocks that the client has for sure."""
        blocks = self.tree.blocks
        way = self.tree.way(head)
        on = blocks[dice.choice(way)]
        any_block = blocks[dice.choice(known)]
        same = lambda goal: lambda it: difference(it, goal)
        is_main = lambda b: b["number"] < len(way) and way[b["number"]] == b["key"]
        kind = dice.choices(
            ["number", "beyond", "hash", "unknown", "account", "side", "receipts", "transaction", "receipt", "logs", "logs of", "proof", "raw", "call", "bodies"],
            [4, 1, 5, 1, 14, 6, 4, 4, 6, 5, 3, 3, 2, 3, 3],
        )[0]
        if kind == "number":
            return ("eth_getBlockByNumber", hex(on["number"]), True), same(on["block"]), False
        if kind == "beyond":
            return ("eth_getBlockByNumber", hex(len(way) + dice.randrange(3)), False), same(None), False
        if kind == "hash":
            return ("eth_getBlockByHash", any_block["key"], True), same(any_block["block"]), False
        if kind == "unknown":
            all_others = [k for k in blocks if k not in self.sure and k not in self.maybe and blocks[k].get("is_named", True)]
            return ("eth_getBlockByHash", dice.choice(all_others) if all_others else ZERO, False), same(None), False
        if kind in ("account", "side", "call"):
            # In the state after the head, and up to 128 blocks before it, all has to be there. Elsewhere it is there or not, but never wrong.
            near = blocks[dice.choice(way[-129:])] if dice.random() < 0.7 else blocks[way[-1]]
            at = near if kind != "side" else any_block
            name = hex(at["number"]) if kind != "side" and dice.random() < 0.3 else {"blockHash": at["key"]}
            may_fail = not is_main(at) or len(way) - 1 - at["number"] > 128
            who = dice.choice(self.tree.touched(at) if dice.random() < 0.7 else sorted(self.tree.slots))
            nonce, balance, _, _, slots = at["state"][who]
            what = dice.choice(["nonce", "balance", "slot"])
            if kind == "call":
                who = "0x%040x" % (WORKER | dice.randrange(4))
                what, i = dice.choice([15, 15, 17, 18]), dice.randrange(16)
                goal = at["state"][who][4][i] if what == 15 else at["state"][who][1]
                if what == 18:
                    goal = self.tree.way(at["key"])[at["number"] - 1 - i] if i < at["number"] else "0x0"
                data = bytes([what, i, 0, 0]) + i.to_bytes(4, "big")
                return ("eth_call", {"to": who, "data": hexed(data)}, name), lambda it: difference(number(it), number(goal)), may_fail
            if what == "slot":
                size = dice.choice([8, 16])
                who = dice.choice([w for w, all_slots in self.tree.slots.items() if len(all_slots) == size])
                slots = at["state"][who][4]
                i = dice.randrange(len(slots))
                goal = lambda it: difference(number(it), number(slots[i]))
                return ("eth_getStorageAt", who, hex(self.tree.slots[who][i]), name), goal, may_fail
            if what == "nonce":
                return ("eth_getTransactionCount", who, name), same(nonce), may_fail
            return ("eth_getBalance", who, name), same(balance), may_fail
        if kind == "receipts":
            if dice.random() < 0.5:
                return ("eth_getBlockReceipts", hex(on["number"])), same(on["receipts"]), False
            return ("eth_getBlockReceipts", any_block["key"]), same(any_block["receipts"]), False
        if kind in ("transaction", "receipt"):
            # Those of older blocks come from another place in the client than those of the last 128.
            old = way[1:-129] if dice.random() < 0.5 else []
            some = [b for b in map(blocks.get, old) if b["receipts"]] or [b for b in map(blocks.get, known) if b["receipts"]]
            if not some:
                return ("eth_getBlockByNumber", "0x0", True), same(blocks[way[0]]["block"]), False
            b = dice.choice(some)
            i = dice.randrange(len(b["receipts"]))
            name = b["receipts"][i]["transactionHash"]
            place = self.tree.places[name]
            main = [(blocks[k], i) for k, i in place if is_main(blocks[k])]
            if kind == "receipt":
                goal = main[0][0]["receipts"][main[0][1]] if main else None
                return ("eth_getTransactionReceipt", name), same(goal), False
            if main:
                return ("eth_getTransactionByHash", name), same(main[0][0]["block"]["transactions"][main[0][1]]), False
            # One of another branch is unknown, or it waits for a block again.
            judge = lambda it: None if it is None or it["blockHash"] is None and it["hash"] == name else "it isn't in the chain: %s" % str(it)[:200]
            return ("eth_getTransactionByHash", name), judge, False
        if kind == "logs":
            first = dice.randrange(len(way))
            last = min(len(way) - 1, first + dice.choice([0, 3, 30, 1000]))
            ask, fits = {"fromBlock": hex(first), "toBlock": hex(last) if last < len(way) - 1 or dice.random() < 0.5 else "latest"}, lambda log: True
            r = dice.random()
            if r < 0.4:
                topic = wide(dice.randrange(16))
                ask["topics"], fits = [topic], lambda log: log["topics"][:1] == [topic]
            elif r < 0.7:
                who = "0x%040x" % (WORKER | dice.randrange(4))
                ask["address"], fits = who, lambda log: log["address"] == who
            goal = [log for k in way[first : last + 1] for r in blocks[k]["receipts"] for log in r["logs"] if fits(log)]
            return ("eth_getLogs", ask), same(goal), False
        if kind == "logs of":
            return ("eth_getLogs", {"blockHash": any_block["key"]}), same([log for r in any_block["receipts"] for log in r["logs"]]), False
        if kind == "proof":
            # For an old one the client goes back and forward again block by block, which takes long.
            at = blocks[dice.choice(way[-129:] if dice.random() < 0.05 else way[-8:])]
            who = dice.choice(self.tree.touched(at))
            keys = self.tree.slots[who][:3]
            return ("eth_getProof", who, [wide(k) for k in keys], hex(at["number"])), lambda it: judge_proof(it, at, who, keys), False
        if kind == "raw":
            judge = lambda it: None if hexed(keccak(raw(it))) == any_block["key"] else "the header has another hash"
            return ("debug_getRawHeader", any_block["key"]), judge, True
        # Bodies come from the other port. Some clients have none of the first block.
        names = [dice.choice(known[1:] or [hexed(dice.randbytes(32))]) for _ in range(4)] + [hexed(dice.randbytes(32))]
        goal = [blocks[k]["call"][0]["transactions"] if k in blocks else None for k in names[:4]]
        it = self.client.engine.full("engine_getPayloadBodiesByHashV1", names)
        if "error" in it and self.is_damaged:
            raise Noticed(it["error"]["message"])
        if found := "an error" if "error" in it else difference([b and b["transactions"] for b in it["result"]], goal + [None]):
            self.wrong("the bodies of %s: %s" % (names, found))
        return ("eth_blockNumber",), lambda it: None if it == blocks[head]["block"]["number"] else "it isn't that of the head", False

    def everything(self):
        """All blocks, receipts, logs and accounts of the chain"""
        head = self.find_heads()
        way, blocks, same = self.tree.way(head), self.tree.blocks, lambda goal: lambda it: difference(it, goal)
        out = [(("eth_getBlockByNumber", hex(i), True), same(blocks[k]["block"]), False) for i, k in enumerate(way)]
        out += [(("eth_getBlockReceipts", hex(i)), same(blocks[k]["receipts"]), False) for i, k in enumerate(way)]
        logs = [log for k in way for r in blocks[k]["receipts"] for log in r["logs"]]
        out.append((("eth_getLogs", {"fromBlock": "0x0", "toBlock": "latest"}), same(logs), False))
        for k in way:
            for r in blocks[k]["receipts"][:3]:
                out.append((("eth_getTransactionReceipt", r["transactionHash"]), same(r), False))
        state = blocks[head]["state"]
        for who, all_slots in self.tree.slots.items():
            nonce, balance, _, _, slots = state[who]
            out.append((("eth_getTransactionCount", who, "latest"), same(nonce), False))
            out.append((("eth_getBalance", who, "latest"), same(balance), False))
            for i, k in enumerate(all_slots):
                out.append((("eth_getStorageAt", who, hex(k), "latest"), lambda it, goal=number(slots[i]): difference(number(it), goal), False))
        for who in self.tree.touched(blocks[head]):
            keys = self.tree.slots[who][:8]
            judge = lambda it, who=who, keys=keys: judge_proof(it, blocks[head], who, keys)
            out.append((("eth_getProof", who, [wide(k) for k in keys], "latest"), judge, False))
        self.check(out)

    # Stops

    def stop(self, how, moment, twice, then):
        """Ends the client, in the middle of what comes `then` or between two things, and starts it again."""
        doing = None
        if how == "BLOW" and then[0] in ("give", "choose", "ask", "both"):
            box = []

            def do():
                try:
                    getattr(self, then[0])(*then[1:])
                except (OSError, ValueError, AssertionError, drive.http.client.HTTPException) as why:
                    box.append(why)
                except Wrong as why:
                    self.problem = self.problem or why

            before = list(self.heads)
            doing = threading.Thread(target=do)
            doing.start()
            time.sleep(moment)
        elif how == "REST":
            # It writes its tables out when the head has stayed for 0.2 s.
            time.sleep(0.2 + 3 * moment)
        self.client.end(signal.SIGTERM if how == "TERM" else signal.SIGKILL)
        if doing:
            doing.join()
            if box:
                # It was on its way when the client ended, so it has happened or not.
                self.count("kills in the middle of %s" % {"give": "a block", "both": "two blocks", "choose": "a choice", "ask": "questions"}[then[0]])
                b = self.tree.blocks.get(then[1])
                if then[0] == "both":
                    self.maybe |= {k for k in then[1:] if k not in self.sure}
                if then[0] == "give" and b["wrong"] is None and b["parent"] in self.sure | self.maybe and b["key"] not in self.sure:
                    self.maybe.add(b["key"])
                if then[0] == "choose" and self.heads == before and b and b["wrong"] is None and b["key"] in self.sure | self.maybe:
                    self.heads = before + [then[1:4]]
            else:
                self.count("kills right after an answer")
        else:
            self.count({"TERM": "stops by SIGTERM", "REST": "kills while it tidies up"}.get(how, "kills between two calls"))
        if self.problem:
            raise self.problem
        if twice:
            # Once more, while it finds out what is there
            process = threading.Thread(target=self.client.start)
            process.start()
            time.sleep(0.002 + 5 * moment)
            if self.client.process:
                self.client.end(signal.SIGKILL)
            process.join()
            self.client.end(signal.SIGKILL)
            self.count("kills while it starts")
        if not self.client.start():
            self.wrong("it doesn't start again after %s: %s" % (how, self.client.said))
        self.known_bad.clear()
        self.find_heads()

    def play(self, events, readers):
        done, threads = threading.Event(), []
        for i in range(readers):
            threads.append(threading.Thread(target=self.read, args=(i, done)))
            threads[-1].start()
        try:
            for self.at, event in enumerate(events):
                if self.problem:
                    raise self.problem
                name, *rest = event
                if name == "stop":
                    if self.client.kind == "ethblood":
                        self.stop(*rest, events[self.at + 1])
                elif name == "all":
                    self.everything()
                else:
                    getattr(self, name)(*rest)
        except (OSError, AssertionError, drive.http.client.HTTPException) as why:
            raise Wrong("step %d: %s %s; the client says: %s" % (self.at, type(why).__name__, str(why)[:300], self.client.tail()[-400:]))
        finally:
            done.set()
            for t in threads:
                t.join()
        if self.problem:
            raise self.problem

    def read(self, place, done):
        """Asks about blocks and states that the client has, whatever else it does. What it says about a block never changes."""
        dice = random.Random(place)
        port, of = None, None
        while not done.is_set():
            time.sleep(0.002)
            known = [k for k in self.tree.valid if k in self.sure]
            b = self.tree.blocks[dice.choice(known)]
            who = dice.choice(self.tree.touched(b))
            nonce, balance, _, _, slots = b["state"][who]
            at = {"blockHash": b["key"]}
            calls = [("eth_getBalance", who, at), ("eth_getTransactionCount", who, at), ("eth_getBlockReceipts", b["key"])]
            goals = [balance, nonce, b["receipts"]]
            if slots:
                i = dice.randrange(len(slots))
                calls.append(("eth_getStorageAt", who, hex(self.tree.slots[who][i]), at))
                goals.append(slots[i])
            calls.append(("eth_getBlockByHash", b["key"], True))
            goals.append(b["block"])
            try:
                if of != self.client.ports:
                    port, of = Port(self.client.ports[1]), self.client.ports
                answers = self.client.many(calls, port)
            except (OSError, ValueError, AssertionError, drive.http.client.HTTPException):
                of = None
                continue
            for call, goal, answer in zip(calls, goals, answers):
                if isinstance(answer, Error):
                    if call[0] in ("eth_getBlockReceipts", "eth_getBlockByHash") or not answer.is_about_an_old_state():
                        self.problem = self.problem or Wrong("step %d, beside it: %s got the error %s" % (self.at, json.dumps(call)[:300], answer))
                        return
                    self.count("questions beside about states that aren't kept")
                    continue
                if call[0] == "eth_getStorageAt":
                    answer, goal = number(answer), number(goal)
                if found := difference(answer, goal):
                    self.problem = self.problem or Wrong("step %d, beside it: %s: %s" % (self.at, json.dumps(call)[:300], found))
                    return
                self.count("answers beside")


def judge_proof(it, block, who, keys):
    """Whether a proof has the right values and leads to them from the state root"""
    nonce, balance, code, root, slots = block["state"][who]
    seen = [it["nonce"], it["balance"], it["codeHash"], it["storageHash"]]
    if seen != [nonce, balance, code, root]:
        return "the account is %s and not %s" % (seen, [nonce, balance, code, root])
    is_empty = [number(nonce), number(balance), root] == [0, 0, hexed(keccak(b"\x80"))] and code in (hexed(keccak(b"")), ZERO)
    leaf = b"" if is_empty else rlp([number(nonce), number(balance), raw(root), raw(code)])
    if found := follow(raw(block["block"]["stateRoot"]), keccak(raw(who)), [raw(n) for n in it["accountProof"]], leaf):
        return "the account's proof: " + found
    for key, one in zip(keys, it["storageProof"]):
        value = number(one["value"])
        if value != number(slots[key]):
            return "slot %d is %s and not %s" % (key, one["value"], slots[key])
        if root != hexed(keccak(b"\x80")):
            if found := follow(raw(root), keccak(key.to_bytes(32, "big")), [raw(n) for n in one["proof"]], rlp(value) if value else b""):
                return "the proof of slot %d: %s" % (key, found)
    return None


def follow(root, key, nodes, goal):
    """Goes down a trie through these nodes. Says what is wrong, or nothing."""
    path = [x for b in key for x in (b >> 4, b & 15)]
    want, own = root, None
    for node in nodes:
        if own is None and keccak(node) != want:
            return "a node has another hash"
        while True:
            at, end, _ = split_rlp(own or node, 0)
            data, items = own or node, []
            while at < end:
                first, last, is_list = split_rlp(data, at)
                items.append(data[at:last] if is_list else data[first:last])
                at = last
            if len(items) == 17:
                if not path:
                    return None if items[16] == goal else "another value"
                below, path = items[path[0]], path[1:]
            else:
                flag = items[0][0] >> 4
                part = ([items[0][0] & 15] if flag & 1 else []) + [x for b in items[0][1:] for x in (b >> 4, b & 15)]
                if path[: len(part)] != part:
                    return None if goal == b"" else "it ends at another key"
                path = path[len(part) :]
                if flag & 2:
                    return None if items[1] == goal else "another value"
                below = items[1]
            if below == b"":
                return None if goal == b"" else "nothing is there"
            if below[0] >= 0xC0 and len(below) < 32:
                own = below
                continue
            own, want = None, below
            break
    return "it ends too early"


# Files that are changed


def ends_of(folder):
    """The database's logs, the note of what was written last, and the files with blocks"""
    return [os.path.join(at, name) for at, _, names in os.walk(folder) for name in sorted(names) if re.fullmatch(r"wal-[0-9a-f]{8}\.log|last|.*\.(raw|old)", name)]


def change(dice, folder):
    """Changes one file, and says how."""
    files = sorted(os.path.join(at, name) for at, _, names in os.walk(folder) for name in names)
    files = [f for f in files if os.path.getsize(f)]
    path = dice.choices(files, [os.path.getsize(f) for f in files])[0] if dice.random() < 0.5 else dice.choice(files)
    size, what = os.path.getsize(path), dice.choice(["a bit", "a bit", "a bit", "a byte", "a sector", "cut", "cut", "gone", "longer"])
    at = dice.randrange(size) if dice.random() < 0.6 else max(0, size - 1 - dice.randrange(200))
    with open(path, "r+b") as f:
        if what in ("a bit", "a byte", "a sector"):
            at -= at % 512 if what == "a sector" else 0
            f.seek(at)
            old = f.read(512 if what == "a sector" else 1)
            new = bytes([old[0] ^ 1 << dice.randrange(8)]) if what == "a bit" else dice.randbytes(len(old)) if what == "a byte" else bytes(len(old))
            f.seek(at)
            f.write(new)
        elif what == "cut":
            f.truncate(at)
        elif what == "longer":
            f.seek(0, 2)
            f.write(dice.randbytes(dice.randrange(1, 2000)))
    if what == "gone":
        os.remove(path)
    name = os.path.relpath(path, folder)
    return "%s: removed, with %d bytes" % (name, size) if what == "gone" else "%s: %s at %d of %d" % (name, what, at, size)


def look_after(player, client, tree, dice, old, own):
    """What a client does with changed files. Raises `Wrong` or `Noticed`, or says what became of it."""
    latest, safe, final = client.many([("eth_getBlockByNumber", n, True) for n in ("latest", "safe", "finalized")])
    if isinstance(latest, Error):
        raise Noticed(latest)
    is_own = latest["hash"] in own
    if is_own:
        # It ran this one last, and doesn't know what was chosen. From here on the block before it has to do.
        latest, safe, final = client.many([("eth_getBlockByHash", latest["parentHash"], True)])[0], None, None
        if isinstance(latest, Error):
            raise Noticed(latest)
        player.sure = set(tree.way(latest["hash"]))
        player.choose(latest["hash"], ZERO, ZERO, None)
    b = tree.blocks.get(latest["hash"])
    if b is None or b["wrong"] or difference(latest, b["block"]):
        player.wrong("the head is %s" % str(latest)[:300])
    name = lambda it: it["hash"] if isinstance(it, dict) and it["hash"] != tree.root else None
    if any(it and not (it in tree.blocks and tree.leads_to(it, latest["hash"])) for it in (name(safe), name(final))):
        player.wrong("the safe or the finalized block doesn't lead to the head")
    seen = (latest["hash"], name(safe), name(final))
    player.heads, player.sure = [seen], set(tree.way(seen[0]))
    player.maybe = set(tree.valid) - player.sure
    player.check([player.question(dice, seen[0], tree.way(seen[0])) for _ in range(60)])
    player.everything()
    # The blocks that it had before, and new ones after them
    for key in tree.way(old[0]) + [k for k in tree.valid if k not in player.sure][:25]:
        if key != tree.root:
            player.give(key)
    ahead = [k for k in tree.valid if k in player.sure and tree.leads_to(old[2] or tree.root, k)]
    best = max(ahead, key=lambda k: tree.blocks[k]["number"])
    player.choose(best, best, old[2] or tree.root, None)
    player.everything()
    if is_own:
        return "came back with a head that nobody has chosen"
    if seen[0] != old[0]:
        return "came back with another head"
    if [it or None for it in seen[1:]] != [None if it == tree.root else it for it in old[1:]]:
        return "came back without the safe or the finalized block"
    return "wasn't affected"


def damage(tree, program, seed, rounds, folder, more=(), report=print):
    """Plays a part of the tree, and then changes the files again and again."""
    counts, dice = Counter(), random.Random("damage %s %d" % (tree.seed, seed))
    genesis_file = write_genesis(tree, folder)
    client = Client("ethblood", program, genesis_file, folder + "/whole", more)
    if not client.start():
        raise Wrong("it doesn't start: " + client.said)
    player = Player(tree, client, Counter())
    events = [e for e in plan(tree, seed, 0) if e[0] in ("give", "both", "choose")]
    try:
        player.play(events[: len(events) * 2 // 3], 0)
    finally:
        client.end(dice.choice([signal.SIGTERM, signal.SIGKILL]))
    old, own, wrongs = player.heads[0], player.own, []
    # At last, each log is removed by itself, and so are the note that says how far they went and each file with blocks.
    ends = ends_of(folder + "/whole")
    for i in range(rounds + 1 + len(ends)):
        copy = folder + "/changed"
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(folder + "/whole", copy, ignore=shutil.ignore_patterns("*.sock"))
        # The first copy stays as it is, so that a fault of the test shows.
        if i > rounds:
            path = ends[i - rounds - 1].replace(folder + "/whole", copy)
            what = "%s: removed, with %d bytes" % (os.path.relpath(path, copy), os.path.getsize(path))
            os.remove(path)
        else:
            what = change(dice, copy) if i else "nothing"
        client = Client("ethblood", program, genesis_file, copy, more)
        player = Player(tree, client, Counter())
        player.is_damaged = True
        try:
            if not client.start(20):
                if not client.said:
                    raise Wrong("it doesn't start, and doesn't say why")
                result = "didn't start, and said why"
            else:
                # The name of the folder isn't something that the client says about its files.
                said = client.said.replace(folder, "")
                result = look_after(player, client, tree, dice, old, own)
                if result != "wasn't affected":
                    if not ("lost" in said or "damage" in said or "aside" in said):
                        raise Wrong("it %s, and didn't say so: %s" % (result, said[-900:]))
                    result += ", and said so"
        except Noticed:
            result = "gave an error"
        except (OSError, AssertionError, ValueError, drive.http.client.HTTPException) as why:
            is_over = client.process.poll() is not None
            result = "ended by itself" if is_over else "WRONG"
            if not is_over:
                wrongs.append("%s: %s %s" % (what, type(why).__name__, str(why)[:300]))
        except Wrong as why:
            result = "WRONG"
            wrongs.append("%s: %s" % (what, why))
        finally:
            client.end(signal.SIGKILL)
        if not i:
            if result != "wasn't affected":
                raise Wrong("without any change, the client %s: %s, before %s" % (result, player.heads, old))
            continue
        counts[result] += 1
        report("damage %d: %s -> %s%s" % (i, what, result, " | " + client.tail()[-200:] if result != "wasn't affected" else ""))
    return counts, wrongs


# All together


def write_genesis(tree, folder):
    os.makedirs(folder, exist_ok=True)
    with open(folder + "/genesis.json", "w") as f:
        json.dump(tree.genesis, f)
    return folder + "/genesis.json"


def play(path, seed, programs, kills, folder, more=(), much=1.0, readers=2):
    """Plays a tree with one client or two. Gives the counts, and what is wrong."""
    tree = Tree(path)
    genesis_file = write_genesis(tree, folder)
    events = plan(tree, seed, kills, much)
    counts, said, wrongs = [], [], []
    for kind, program in programs:
        counts.append(Counter())
        client = Client(kind, program, genesis_file, "%s/%s" % (folder, kind), more if kind == "ethblood" else ())
        player = Player(tree, client, counts[-1])
        try:
            if not client.start():
                raise Wrong("it doesn't start: " + client.said)
            player.play(events, readers)
        except Wrong as why:
            wrongs.append("tree %s, seed %d, %s: %s" % (tree.seed, seed, kind, why))
        finally:
            client.end(signal.SIGKILL)
        said.append(player.said)
    others = Counter()
    if len(said) == 2:
        # Both answers of a pair were right, so these are what the specification leaves open.
        both = [dict(it) for it in said]
        for at in both[0]:
            if at in both[1]:
                a, b = both[0][at], both[1][at]
                others["%s %s" % (events[at][0], a if a == b else "%s, the other %s" % (a, b))] += 1
    return counts, others, wrongs


def one(job):
    """One tree, which is made first if it isn't there"""
    options, path, seed = job
    folder = "%s/%s-%d" % (options.folder, os.path.basename(path).split(".")[0], seed)
    os.makedirs(folder)
    lines = []
    try:
        if not os.path.exists(path):
            blocks, start = make(options.rattle, seed, options.amsterdam)
            save(blocks, start, seed, path)
        programs = [("ethblood", options.client)] + ([("rattle", options.beside)] if options.beside else [])
        counts, others, wrongs = play(path, seed, programs, options.kills, folder, options.more)
        hurt = Counter()
        if options.damage and not wrongs:
            tree = Tree(path)
            hurt, more = damage(tree, options.client, seed, options.damage, folder + "/damage", options.more, lines.append)
            wrongs += ["tree %s, seed %d, changed files: %s" % (tree.seed, seed, w) for w in more]
            with open(folder + "/damage.txt", "w") as f:
                f.write("\n".join(lines))
        if not wrongs and not options.keep:
            shutil.rmtree(folder)
        return counts, others, hurt, wrongs
    except Exception:
        return [Counter()], Counter(), Counter(), ["%s, seed %d: the test itself fails: %s" % (path, seed, " ".join(traceback.format_exc()[-400:].split()))]


def show(title, counts):
    if counts:
        print(title)
        for what, n in sorted(counts.items()):
            print("  %9d  %s" % (n, what))


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("what", choices=["make", "play", "run"])
    p.add_argument("rest", nargs="+")
    p.add_argument("--kills", type=int, default=6)
    p.add_argument("--damage", type=int, default=0)
    p.add_argument("--at-once", type=int, default=4)
    p.add_argument("--beside", default=None)
    p.add_argument("--folder", default=None, help="for data and logs; it can't be there yet, and stays only if something is wrong")
    p.add_argument("--trees", default=None, help="for `run`: where trees are kept")
    p.add_argument("--keep", action="store_true")
    p.add_argument("--amsterdam", action="store_true", help="trees that go through this fork")
    p.add_argument("--more", default="--test-tables 200000", help="more settings for ethblood, with spaces between them")
    options = p.parse_args()
    options.more = options.more.split()
    begin = time.time()
    if options.what == "make":
        rattle, seed, path = options.rest
        blocks, start = make(rattle, int(seed), options.amsterdam)
        save(blocks, start, int(seed), path)
        highest = max(b["number"] for b in blocks.values() if not b["wrong"])
        print("%d blocks, %d of them invalid, up to number %d, %.1f s" % (len(blocks), sum(b["wrong"] is not None for b in blocks.values()), highest, time.time() - begin))
        return 0
    if options.folder and os.path.exists(options.folder):
        sys.exit("%s is there already" % options.folder)
    options.folder = options.folder or tempfile.mkdtemp(prefix="chains-")
    os.makedirs(options.folder, exist_ok=True)
    if options.what == "play":
        options.client, seed, *paths = options.rest
        jobs = [(options, path, int(seed)) for path in paths]
    else:
        options.client, options.rattle, first, count = options.rest
        trees = options.trees or options.folder + "/trees"
        os.makedirs(trees, exist_ok=True)
        jobs = [(options, "%s/%s%d.json.xz" % (trees, "amsterdam-" if options.amsterdam else "", seed), seed) for seed in range(int(first), int(first) + int(count))]
    with ProcessPoolExecutor(options.at_once) as pool:
        results = list(pool.map(one, jobs))
    totals = [Counter(), Counter()]
    others, hurt, wrongs = Counter(), Counter(), []
    for counts, other, damaged, wrong in results:
        for total, c in zip(totals, counts):
            total.update(c)
        others.update(other)
        hurt.update(damaged)
        wrongs += wrong
    show("ethblood", totals[0])
    show("the other client", totals[1])
    show("what both said to the same calls", others)
    show("after a change to the files, the client", hurt)
    for w in wrongs:
        print("WRONG", w)
    print("%d passed, %d failed, trees of blocks in %.0f s" % (sum(not it[3] for it in results), sum(bool(it[3]) for it in results), time.time() - begin))
    if wrongs:
        print("data and logs are in " + options.folder)
    elif not options.keep:
        shutil.rmtree(options.folder)
    return 1 if wrongs else 0


if __name__ == "__main__":
    sys.exit(main())
