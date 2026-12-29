#!/usr/bin/env python3
"""Blocks of 60 million gas that are as slow as anybody could make them, and how long a client takes for each.

    tools/heavy-blocks.py ETHBLOOD [--beside RATTLE] [--rounds N] [--forks osaka,amsterdam] [KIND...]

The client builds each block itself, on a state made for it, by the rules of Osaka and then by those of Amsterdam. After that a client
that has never seen it, with an empty folder, gets it over the Engine API, N times (5). The time is that of `engine_newPayload` over
HTTP, with all that belongs to it: reading the payload, the signers, the run, the roots, the access list and the file. RATTLE is
eth-rattle's client, which gets the same payloads in turns with ours. Without a KIND all of them run. `--list` names them.

The state is small and in memory, so what a disk would add isn't in these times.
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
import random
import statistics
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import drive

spec = importlib.util.spec_from_file_location("chains", os.path.join(HERE, "random-chains.py"))
chains = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chains)
drive.sign = chains.sign

GAS = 60_000_000
# The most that a transaction may have before Amsterdam, three times, and what is left
THREE = [16_700_000] * 3 + [9_800_000]
KEYS = [hashlib.sha256(b"key %d" % i).digest() for i in range(400)]
KEYS = [int.from_bytes(k, "big") % drive.N for k in KEYS]
HOME, OTHER, BIG, CODES = b"\xee" * 20, b"\xdd" * 20, b"\xbb" * 20, 0x0C << 152
AGAIN = " 60000 gas gt @a jumpi stop"
KINDS = {}


def address(key):
    return bytes.fromhex(chains.address_of(key)[2:])


def word(x):
    return x.to_bytes(32, "big")


def kind(what):
    def put(f):
        KINDS[f.__name__] = (what, f)
        return f

    return put


def calls(data=lambda i: b"", gases=THREE, to=HOME):
    return [drive.transaction(0, to, data=data(i), gas=gas, key=KEYS[i]) for i, gas in enumerate(gases)]


def apart(i):
    """Where the i-th transaction begins to count, so that no two of them look at the same."""
    return word((1 << 150) + (i << 40))


def reader(step):
    """Does something with one number after another."""
    return lambda is_new: ({HOME: "0 calldataload :a dup1 " + step + " pop 1 add" + AGAIN}, calls(apart))


def plain(step, before=""):
    return lambda is_new: ({HOME: before + " :a " + step * 20 + AGAIN}, calls())


def named(name, what, f):
    f.__name__ = name
    kind(what)(f)


named("balances", "the balance of one new address after another", reader("balance"))
named("slots", "one new slot after another is read", reader("sload"))
named("sizes", "the size of the code at one new address after another", reader('"3b'))
named("hashes", "the hash of 32 bytes, again and again", plain("32 0 keccak 0 mstore "))
named("long_hashes", "the hash of a megabyte", lambda is_new: ({HOME: ":a 0xfffff 0 keccak 0 mstore 300000 gas gt @a jumpi stop"}, calls()))
named("small_steps", "nothing but numbers", plain("dup1 mul 7 add ", "3 "))
named("divisions", "EXP, MULMOD and DIV with the largest number", plain("dup1 dup1 exp pop dup1 dup1 dup1 mulmod pop 3 dup2 div pop ", "0 not "))
named("logs", "logs with four topics", plain('gas gas gas gas 0 0 "a4 '))
named("small_logs", "logs with nothing in them", plain('0 0 "a0 '))
named("one_slot", "one slot is written again and again", plain("gas 0 sstore ", ""))
named("signatures", "signatures by the contract for it", lambda is_new: ({HOME: SIGNED + " :a 32 0 128 0 1 gas staticcall pop" + AGAIN}, calls()))


@kind("the contract for proofs of blobs, with one that is right")
def proofs(is_new):
    # The example of EIP-4844's first tests in Geth
    text = " ".join("0x%s %d mstore" % (PROOF[i : i + 64], i // 2) for i in range(0, 384, 64))
    return {HOME: text + " :a 0 0 192 0 10 gas staticcall pop" + AGAIN}, calls()


@kind("one slot after another gets another value")
def writes(is_new):
    # What a slot costs says how many there are: at least 2,900 and 2,100 gas
    many = {word(n): word(7) for i in range(4) for n in range(i << 16, (i << 16) + 3400)}
    return {HOME: ("0 calldataload :a gas dup2 sstore 1 add" + AGAIN, many, 0)}, calls(lambda i: word(i << 16))


@kind("slots are read in a frame that fails, so that nothing of them stays but in the list")
def undone(is_new):
    inner = "0 calldataload " + "dup1 sload pop 1 add " * 8 + "0 0 revert"
    outer = "0 calldataload :a dup1 0 mstore 0 0 32 0 0 0xdddddddddddddddddddddddddddddddddddddddd gas call pop 8 add" + AGAIN
    return {HOME: outer, OTHER: inner}, calls(apart)


@kind("contracts whose first code is as long as it may be, and fails at once")
def starts(is_new):
    size = 131_072 if is_new else 49_152
    fill = "0x5f5ffd 232 shl 0 mstore 32 :f 0x%s dup2 mstore 32 add %d dup2 lt @f jumpi pop " % ("5b" * 32, size)
    # The last word differs each time, so that nobody knows the code already.
    return {HOME: fill + ':a gas %d mstore %d 0 0 "f0 pop' % (size - 32, size) + AGAIN.replace("60000", "300000")}, calls()


def long_code(i, is_new):
    """Jumps over a byte, and ends. What comes after that is different in each."""
    size = 65_536 if is_new else 24_576
    return bytes.fromhex("6004565b5b00") + random.Random(i).randbytes(size // 2 - 6) + b"\x5b" * (size // 2)


@kind("800 contracts with the longest code are called, each once, with little gas in the block")
def codes(is_new):
    text = "0 calldataload :a 0 0 0 0 0 dup6 0x%040x add gas call pop 1 add 800 dup2 lt @a jumpi stop" % CODES
    all = {HOME: text} | {(CODES + i).to_bytes(20, "big"): long_code(i, is_new) for i in range(800)}
    return all, calls(lambda i: word(0), [16_700_000])


@kind("one contract with the longest code is called again and again")
def one_code(is_new):
    return {HOME: ":a 0 0 0 0 0 0x%s gas call pop" % BIG.hex() + AGAIN, BIG: long_code(1, is_new)}, calls()


def handing(to, gas):
    """Hands over 2 MB of memory again and again."""
    return lambda is_new: ({HOME: ":a 0 0 2097144 0 0 %s %s call pop" % (to, gas) + AGAIN}, calls())


named("handed_on", "2 MB of memory go to an address without code, again and again", handing("0x99", "gas"))
named("handed_to_sha", "2 MB of memory go to SHA-256, which gets all of the gas", handing("2", "gas"))
named("handed_for_nothing", "2 MB of memory go to a contract that gets one gas", handing("5", "1"))


@kind("a contract gives back 2 MB of memory, again and again")
def returned(is_new):
    return {HOME: ":a 32 0 0 0 0 0x%s gas call pop" % OTHER.hex() + AGAIN, OTHER: "2097144 0 return_"}, calls()


@kind("transfers among accounts that are there")
def transfers(is_new):
    return {}, [drive.transaction(j, address(KEYS[(i * 7 + j) % 400]), value=1, gas=21_000, key=KEYS[i]) for j in range(8) for i in range(400)]


@kind("transfers to accounts that are new")
def newcomers(is_new):
    gas = 204_600 if is_new else 21_000
    return {}, [drive.transaction(j, hashlib.sha256(bytes([i % 256, i // 256, j])).digest()[:20], value=1, gas=gas, key=KEYS[i]) for j in range(8) for i in range(400)]


@kind("transactions to oneself, with nothing in them")
def nothing(is_new):
    gas = 12_000 if is_new else 21_000
    return {}, [drive.transaction(j, address(KEYS[i]), gas=gas, key=KEYS[i]) for j in range(10) for i in range(400)][: GAS // gas]


@kind("signed authorizations, of which none is right")
def authorizations(is_new):
    # They have a nonce that nobody has, so somebody has to look who signed them, and nothing changes. The pool takes 128 KiB.
    each = 7_816 if is_new else 25_000
    many, out = min(1200, (THREE[0] - 30_000) // each), []
    for t in range(GAS // (30_000 + each * many)):
        list = []
        for i in range(many):
            body = [drive.CHAIN, OTHER, 5]
            list.append(body + chains.sign(KEYS[i % 400] + t * 400 + i // 400, drive.keccak(b"\x05" + drive.rlp(body))))
        body = [drive.CHAIN, 0, 10**9, 10**11, 30_000 + each * many, address(KEYS[t]), 0, b"", [], list]
        out.append(drive.hexed(b"\x04" + drive.rlp(body + chains.sign(KEYS[t], drive.keccak(b"\x04" + drive.rlp(body))))))
    return {}, out


@kind("deposits, from a contract that only says so")
def deposits(is_new):
    data = bytearray(576)
    for i, (at, size) in enumerate([(160, 48), (256, 32), (320, 8), (384, 96), (512, 8)]):
        data[32 * i + 30 : 32 * i + 32] = at.to_bytes(2, "big")
        data[at + 31] = size
    text = 'calldatasize 0 0 calldatacopy :a 0x649bbc62d0e31342afea4e5cd82d4049e7e1ee912fc0889aa790803be39038c5 576 0 "a1' + AGAIN
    return {DEPOSITS: text}, calls(lambda i: bytes(data), to=DEPOSITS)


@kind("requests for the contracts of the protocol, and a second block that takes the first ones out")
def requests(is_new):
    # Each has the fee as its value, a key, and an amount: 56 bytes for a withdrawal
    text = ":a gas 24 mstore 0 0 56 0 1 0x%s gas call pop" % chains.WITHDRAWALS[2:]
    return {HOME: (text + AGAIN.replace("60000", "600000"), {}, 10**18)}, calls()


SIGNED = "0x%s 0 mstore %d 32 mstore 0x%064x 64 mstore 0x%064x 96 mstore"
_digest = drive.keccak(b"x")
_odd, _r, _s = chains.sign(KEYS[0], _digest)
SIGNED = SIGNED % (_digest.hex(), 27 + _odd, _r, _s)
PROOF = "01e798154708fe7789429634053cbf9f99b619f9f084048927333fce637f549b564c0a11a0f704f4fc3e8acfe0f8245f0ad1347b378fbf96e206da11a5d36306"
PROOF += "24d25032e67a7e6a4910df5834b8fe70e6bcfeeac0352434196bdf4b2485d5a18f59a8d2a1a625a17f3fea0fe5eb8c896db3764f3185481bc22f91b4aaffcca2"
PROOF += "5f26936857bc3a7c2539ea8ec3a952b7873033e038326e87ed3e1276fd140253fa08e9fc25fb2d9a98527fc22a2c9612fbeafdad446cbc7bcdbdcd780af2c16a"
DEPOSITS = bytes.fromhex("00000000219ab540356cbb839cbe05303d7705fa")


def genesis(contracts, is_new, path):
    out = json.load(open(drive.NEWER))
    out["gasLimit"] = hex(GAS)
    out["config"] |= {"amsterdamTime": 13 if is_new else 2**40, "depositContractAddress": drive.hexed(DEPOSITS)}
    for key in KEYS:
        out["alloc"][address(key).hex()] = {"balance": hex(10**24)}
    for to, code in contracts.items():
        code, slots, balance = code if isinstance(code, tuple) else (code, {}, 0)
        one = {"nonce": "0x1", "balance": hex(balance), "code": drive.hexed(code if isinstance(code, bytes) else chains.assemble(code))}
        if slots:
            one["storage"] = {drive.hexed(k): drive.hexed(v) for k, v in slots.items()}
        out["alloc"][to.hex()] = one
    with open(path, "w") as file:
        json.dump(out, file)


def memory(process, what):
    """`VmRSS` or `VmHWM` of a program in MB, which only Linux says"""
    try:
        with open("/proc/%d/status" % process.pid) as f:
            return next(int(line.split()[1]) >> 10 for line in f if line.startswith(what))
    except OSError:
        return 0


def time_of(kind, program, path, is_new, before, built):
    """How many milliseconds the last block takes, and how many MB more the client has at most meanwhile"""
    with tempfile.TemporaryDirectory() as folder:
        client = chains.Client(kind, program, path, os.path.join(folder, "data"))
        assert client.start(), client.said
        try:
            # In its first seconds a client still reads the setup for these proofs, beside all else.
            client.public("eth_call", {"to": "0x%040x" % 10, "data": "0x" + PROOF}, "latest")
            for one in before + [built]:
                method = "engine_newPayloadV5" if is_new else "engine_newPayloadV4"
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": [one["executionPayload"], one["hashes"], one["root"], one["executionRequests"]]})
                had = memory(client.process, "VmRSS")
                start = time.perf_counter()
                status, answer = client.engine.post(body)
                took = time.perf_counter() - start
                answer = json.loads(answer)
                assert status == 200 and answer["result"]["status"] == "VALID", answer
                if one is not built:
                    hash = one["executionPayload"]["blockHash"]
                    client.engine("engine_forkchoiceUpdatedV3", {"headBlockHash": hash, "safeBlockHash": drive.ZERO, "finalizedBlockHash": drive.ZERO}, None)
            return took * 1000, max(0, memory(client.process, "VmHWM") - had)
        finally:
            client.process.kill()
            client.process.wait()


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("program")
    a.add_argument("kinds", nargs="*")
    a.add_argument("--beside", help="eth-rattle's client")
    a.add_argument("--before", help="another ethblood, to compare with")
    a.add_argument("--rounds", type=int, default=5)
    a.add_argument("--forks", default="osaka,amsterdam")
    a.add_argument("--list", action="store_true")
    o = a.parse_intermixed_args()
    if o.list:
        for name, (what, _) in KINDS.items():
            print("%-20s %s" % (name, what))
        return
    programs = [(n, os.path.abspath(p)) for n, p in (("ethblood", o.program), ("before", o.before), ("rattle", o.beside)) if p]
    print("%-18s %-9s %6s %11s %10s %10s" % ("", "", "trans.", "gas", "list", "payload") + "".join("  %18s %5s" % (n, "MB") for n, _ in programs))
    for name in o.kinds or KINDS:
        for fork in o.forks.split(","):
            is_new = fork == "amsterdam"
            contracts, sent = KINDS[name][1](is_new)
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "genesis.json")
                genesis(contracts, is_new, path)
                maker = drive.Client(programs[0][1], folder, path)
                try:
                    first, at = maker.first()
                    # The pool goes by the fork of the head, so there is an empty block of it first.
                    blocks = [maker.make(first, at + 12)] if is_new else []
                    for i in range(0, len(sent), 100):
                        many = [{"jsonrpc": "2.0", "id": j, "method": "eth_sendRawTransaction", "params": [raw]} for j, raw in enumerate(sent[i : i + 100])]
                        for answer in json.loads(maker.public.post(json.dumps(many))[1]):
                            assert "result" in answer, answer
                    for _ in range(2 if name == "requests" else 1):
                        parent = blocks[-1]["executionPayload"]["blockHash"] if blocks else first
                        blocks.append(maker.make(parent, at + 12 * len(blocks) + 12))
                finally:
                    maker.kill()
                for i, built in enumerate(blocks):
                    if i < is_new:
                        continue
                    took = {n: [] for n, _ in programs}
                    for _ in range(o.rounds):
                        for n, program in programs:
                            took[n].append(time_of("rattle" if n == "rattle" else "ethblood", program, path, is_new, blocks[:i], built))
                    payload = built["executionPayload"]
                    text = "%-18s %-9s %6d %11d %10d %10d" % (
                        name + (", then" if i > is_new else ""), fork, len(payload["transactions"]), int(payload["gasUsed"], 16),
                        len(payload.get("blockAccessList", "0x")) // 2 - 1, len(json.dumps(payload)),
                    )
                    for all in took.values():
                        times = [t for t, _ in all]
                        text += "  %8.1f (%7.1f) %5d" % (statistics.median(times), min(times), max(m for _, m in all))
                    print(text, flush=True)
    print("Milliseconds, the middle one of %d and the least, and how much more memory the client had meanwhile" % o.rounds)


if __name__ == "__main__":
    main()
