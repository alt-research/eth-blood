#!/usr/bin/env python3
"""Changes official state tests at random, runs them with this client and with eth-rattle, and says where they differ.

    tools/changed-tests.py ETHTEST CONFORMANCE FIXTURES SEED COUNT [THROUGH [FOLDER]]

ETHTEST is `apps/ethtest`, built, and CONFORMANCE is eth-rattle's `tests/conformance`, built. FIXTURES is the folder
`fixtures` of a release of the execution-specs. THROUGH is that option of ETHTEST (default: evm). FOLDER is for the files,
and those with a difference stay there.

Most changes go into the code of the contracts: other instructions, other numbers, parts left out or doubled, and parts of
the contracts of other tests. Others go into the storage, the balances, the block, and the transaction, which is signed
again. Nobody knows what has to come out of such a test. So this client says it first, that is written into the test, and
then eth-rattle has to find the same: the root of the state, which also covers the gas, and the hash of the logs. If one
of them refuses the transaction, the other has to as well.
"""
import collections
import concurrent.futures
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile

# --- Keccak-256, signatures on secp256k1 and RLP, just enough to sign a transaction

MASK = (1 << 64) - 1
ROUNDS = []
R = 1
for _ in range(24):
    constant = 0
    for j in range(7):
        if R & 1:
            constant |= 1 << ((1 << j) - 1)
        R = (R << 1) ^ (0x171 if R & 0x80 else 0)
    ROUNDS.append(constant)
TURNS = []
x, y = 1, 0
for t in range(24):
    TURNS.append((y, (2 * x + 3 * y) % 5, (t + 1) * (t + 2) // 2 % 64))
    x, y = y, (2 * x + 3 * y) % 5


def keccak(data):
    data = bytearray(data)
    data.append(1)
    data.extend(bytes(-len(data) % 136))
    data[-1] |= 0x80
    a = [0] * 25
    for start in range(0, len(data), 136):
        for i in range(17):
            a[i] ^= int.from_bytes(data[start + 8 * i : start + 8 * i + 8], "little")
        for constant in ROUNDS:
            c = [a[i] ^ a[i + 5] ^ a[i + 10] ^ a[i + 15] ^ a[i + 20] for i in range(5)]
            for i in range(5):
                d = c[i - 1] ^ ((c[i - 4] << 1 | c[i - 4] >> 63) & MASK)
                for k in range(i, 25, 5):
                    a[k] ^= d
            now = a[1]
            for px, py, turn in TURNS:
                place = px + 5 * py
                a[place], now = (now << turn | now >> (64 - turn)) & MASK, a[place]
            for k in range(0, 25, 5):
                b = a[k : k + 5]
                for i in range(5):
                    a[k + i] = b[i] ^ (~b[i - 4] & b[i - 3])
            a[0] ^= constant
    return b"".join(one.to_bytes(8, "little") for one in a[:4])


P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798, 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def plus(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        slope = 3 * a[0] * a[0] * pow(2 * a[1], -1, P)
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


POWERS = [G]
for _ in range(255):
    POWERS.append(plus(POWERS[-1], POWERS[-1]))


def times(k):
    out = None
    for i in range(256):
        if k >> i & 1:
            out = plus(out, POWERS[i])
    return out


def sign(key, message):
    digest = int.from_bytes(keccak(message), "big")
    while True:
        k = random.getrandbits(255) + 1
        x, y = times(k)
        r = x % N
        s = pow(k, -1, N) * (digest + r * key) % N
        if x < N and r and s:
            break
    odd = y & 1
    if s > N // 2:
        s, odd = N - s, 1 - odd
    return odd, r, s


ADDRESSES = {}


def address_of(key):
    if key not in ADDRESSES:
        x, y = times(key)
        ADDRESSES[key] = keccak(x.to_bytes(32, "big") + y.to_bytes(32, "big"))[12:]
    return ADDRESSES[key]


def rlp(it):
    if isinstance(it, int):
        it = it.to_bytes((it.bit_length() + 7) // 8, "big")
    if isinstance(it, bytes):
        return it if len(it) == 1 and it[0] < 128 else size_of(it, 128) + it
    body = b"".join(rlp(one) for one in it)
    return size_of(body, 192) + body


def size_of(body, first):
    if len(body) < 56:
        return bytes([first + len(body)])
    size = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([first + 55 + len(size)]) + size


# --- Changes

# All instructions of Osaka, those that other tests rarely have more often
OPS = [*range(0x00, 0x0C), *range(0x10, 0x1F), 0x20, *range(0x30, 0x4B), *range(0x50, 0x60), *range(0x80, 0xA5), *range(0xF0, 0xF6), 0xFA, 0xFD, 0xFE, 0xFF]
OPS += [0x1E, 0x5C, 0x5D, 0x5E, 0x49, 0x4A, 0x3D, 0x3E, 0x3F, 0x54, 0x55, 0x55, 0x55, 0x5A, 0xF1, 0xF2, 0xF4, 0xFA, 0xF5, 0xF0, 0xFF]
NUMBERS = [0, 1, 2, 3, 31, 32, 33, 64, 127, 128, 255, 256, 1024, 2300, 2**14, 0x6000, 0xC000, 2**16, 2**24, 2**32, 2**64 - 1, 2**64, 2**128, 2**255, 2**255 - 1, 2**256 - 1, 2**256 - 2, N, P]
CONTRACTS = [*range(1, 19), 0x100]
KEYS = [0x1000 + i for i in range(6)]


def split(code):
    """The instructions, each with its number. What comes after the end isn't one."""
    out = []
    at = 0
    while at < len(code):
        size = code[at] - 0x5F if 0x60 <= code[at] <= 0x7F else 0
        out.append(code[at : at + 1 + size])
        at += 1 + size
    return out


def push(value):
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return bytes([0x5F + len(raw)]) + raw


class Changer:
    def __init__(self, dice, fragments):
        self.dice = dice
        self.fragments = fragments

    def number(self, near):
        dice = self.dice
        kind = dice.randrange(6)
        if kind == 0:
            return int(dice.choice(near), 16)
        if kind == 1:
            return dice.choice(CONTRACTS)
        if kind == 2:
            return dice.getrandbits(dice.choice([8, 16, 32, 64, 256]))
        return dice.choice(NUMBERS)

    def call(self, near):
        """A call of something with what the transaction brings, and what comes back goes into the storage."""
        dice = self.dice
        size = push(dice.choice([0, 32, 64, 96, 128, 160, 192, 213, 256, 288, 384, 512]))
        out = b"" if dice.random() < 0.3 else b"\x36\x5f\x5f\x37"
        kind = dice.choice([0xF1, 0xF1, 0xF2, 0xF4, 0xFA])
        out += push(dice.choice([0, 32, 64])) + push(dice.choice([0, 32, 512])) + size + b"\x5f"
        if kind in (0xF1, 0xF2):
            out += push(dice.choice([0, 0, 0, 1]))
        to = dice.choice(CONTRACTS) if dice.random() < 0.6 else int(dice.choice(near), 16)
        gas = b"\x5a" if dice.random() < 0.7 else push(dice.choice([0, 100, 3000, 6900, 45000, 100000]))
        out += push(to) + gas + bytes([kind])
        slot = dice.randrange(4)
        out += push(slot) + b"\x55"
        # RETURNDATACOPY of all, and its hash
        return out + b"\x3d\x5f\x5f\x3e\x3d\x5f\x20" + push(slot + 4) + b"\x55"

    def code(self, code, near):
        dice = self.dice
        parts = split(code)
        for _ in range(dice.choice([1, 1, 1, 2, 3, 5])):
            kind = dice.randrange(12)
            at = dice.randrange(len(parts) + 1)
            if kind == 0 and parts:
                parts[min(at, len(parts) - 1)] = bytes([dice.choice(OPS)])
            elif kind == 1:
                parts.insert(at, bytes([dice.choice(OPS)]))
            elif kind in (2, 3):
                # Another number in the place of one, with the same length where that is possible
                places = [i for i, one in enumerate(parts) if len(one) > 1]
                if places:
                    place = dice.choice(places)
                    size = len(parts[place]) - 1
                    value = self.number(near)
                    if value.bit_length() > 8 * size or dice.random() < 0.2:
                        value = int.from_bytes(parts[place][1:], "big") ^ 1 << dice.randrange(8 * size)
                    parts[place] = parts[place][:1] + value.to_bytes(size, "big")
            elif kind == 4:
                parts.insert(at, push(self.number(near)))
            elif kind == 5 and parts:
                del parts[at : at + dice.randrange(1, 4)]
            elif kind == 6 and parts:
                size = dice.randrange(1, 8)
                parts[at:at] = parts[max(0, at - size) : at]
            elif kind == 7:
                other = dice.choice(self.fragments)
                start = dice.randrange(len(other))
                parts[at:at] = other[start : start + dice.randrange(1, 40)]
            elif kind == 8:
                parts[at:at] = split(self.call(near))
            elif kind == 9 and parts:
                a, b = dice.randrange(len(parts)), dice.randrange(len(parts))
                parts[a], parts[b] = parts[b], parts[a]
            elif kind == 10:
                # Something from the stack into the storage, so that it counts
                parts.insert(at, push(dice.randrange(4)) + b"\x55")
            elif kind == 11:
                # The gas left, into the storage
                parts.insert(at, b"\x5a" + push(dice.randrange(4)) + b"\x55")
        return b"".join(parts)[:24576]

    def account(self, it, near):
        dice = self.dice
        kind = dice.randrange(10)
        code = bytes.fromhex(it["code"][2:])
        if kind < 5 and code:
            code = self.code(code, near)
        elif kind == 5:
            code = b"\xef\x01\x00" + bytes.fromhex(dice.choice(near)[2:].zfill(40)[-40:])
        elif kind == 6:
            code = b"".join(dice.choice(self.fragments))[:24576]
        elif kind == 7:
            it["balance"] = hex(self.number(near) % 2**128)
        elif kind == 8:
            slot = "0x%02x" % dice.randrange(6)
            value = self.number(near)
            it["storage"].pop(slot, None)
            it["storage"] = {key: value for key, value in it["storage"].items() if int(key, 16) != int(slot, 16)}
            if value:
                it["storage"][slot] = "0x%064x" % value
        elif kind == 9:
            it["nonce"] = hex(dice.choice([0, 1, 2, 2**64 - 2, 2**64 - 1]))
            if it["nonce"] == "0x0" and code:
                it["nonce"] = "0x1"
        it["code"] = "0x" + code.hex()
        # Since EIP-161 no state has an account without code, nonce and balance.
        if not code and int(it["nonce"], 16) == int(it["balance"], 16) == 0:
            it["balance"] = "0x1"

    def test(self, test):
        """Changes a test, and leaves open what has to come of it."""
        dice = self.dice
        pre, tx, env = test["pre"], test["transaction"], test["env"]
        sender = tx["sender"]
        if dice.random() < 0.3:
            # The accounts whose keys are known here
            for key in KEYS[: dice.randrange(1, 4)]:
                name = "0x" + address_of(key).hex()
                pre.setdefault(name, {"nonce": hex(dice.choice([0, 1])), "balance": hex(dice.choice([1, 10**18])), "code": "0x", "storage": {}})
        if dice.random() < 0.3:
            other = "0x" + "%040x" % dice.choice([0x7000, 0x7001, 0x0A, 0x100, 0x12])
            pre.setdefault(other, {"nonce": "0x1", "balance": "0x1", "code": "0x" + b"".join(dice.choice(self.fragments))[:24576].hex(), "storage": {}})
        near = [*pre, tx["to"] or sender, env["currentCoinbase"]]
        names = [name for name in pre if name != sender]
        for _ in range(dice.choice([1, 1, 2, 3])):
            if names:
                self.account(pre[dice.choice(names)], near)
        if dice.random() < 0.15:
            kind = dice.randrange(6)
            if kind == 0:
                env["currentCoinbase"] = dice.choice([one for one in near if len(one) == 42])
            elif kind == 1:
                env["currentTimestamp"] = hex(dice.choice([1, 2**32, 2**63]))
            elif kind == 2:
                env["currentRandom"] = "0x%064x" % dice.getrandbits(256)
            elif kind == 3:
                env["currentExcessBlobGas"] = hex(dice.randrange(200) * 2**17)
            elif kind == 4:
                env["currentBaseFee"] = hex(dice.randrange(8))
            else:
                env["currentNumber"] = hex(dice.choice([1, 2, 255, 256, 257, 300]))
        self.transaction(test, near)

    def transaction(self, test, near):
        """Changes the transaction in one of three tests, and signs it."""
        dice = self.dice
        tx = test["transaction"]
        (entry,) = [one for entries in test["post"].values() for one in entries]
        if dice.random() < 0.35:
            kind = dice.randrange(6)
            data = bytearray.fromhex(tx["data"][0][2:])
            if kind == 0:
                gas = int(tx["gasLimit"][0], 16)
                gas = dice.choice([21000, 53000, 60000, 100000, 2**24, 2**24 + 1, gas - 1, gas + 1, gas // 2, gas - dice.randrange(5000)])
                tx["gasLimit"][0] = hex(max(gas, 0))
            elif kind == 1:
                tx["value"][0] = hex(dice.choice([0, 1, 2, 10**9]))
            elif kind == 2 and tx["to"]:
                tx["to"] = "0x%040x" % (int(dice.choice(near), 16) if dice.random() < 0.7 else dice.choice(CONTRACTS))
            elif kind == 3 and data:
                for _ in range(dice.randrange(1, 4)):
                    data[dice.randrange(len(data))] = dice.choice([0, 1, 0xFF, dice.randrange(256)])
            elif kind == 4:
                if data and dice.random() < 0.5:
                    del data[dice.randrange(len(data)) :]
                else:
                    data += bytes(dice.randrange(256) for _ in range(dice.randrange(1, 100)))
            elif kind == 5 and "maxFeePerBlobGas" not in tx and tx["to"]:
                # Keys of accounts say whose code runs for them.
                tx.pop("gasPrice", None)
                tx.setdefault("maxFeePerGas", "0x10")
                tx.setdefault("maxPriorityFeePerGas", "0x1")
                tx.setdefault("accessLists", [[]])
                tx["authorizationList"] = []
                for _ in range(dice.randrange(1, 4)):
                    key = dice.choice(KEYS)
                    to = int(dice.choice(near), 16) if dice.random() < 0.8 else dice.choice([0, *CONTRACTS])
                    fields = [dice.choice([0, 0, 1, 1, 2]), to.to_bytes(20, "big"), dice.choice([0, 0, 1, 1, 2])]
                    odd, r, s = sign(key, b"\x05" + rlp(fields))
                    one = {"chainId": hex(fields[0]), "address": "0x" + fields[1].hex(), "nonce": hex(fields[2])}
                    one |= {"v": hex(odd), "yParity": hex(odd), "r": hex(r), "s": hex(s), "signer": "0x" + address_of(key).hex()}
                    tx["authorizationList"].append(one)
            tx["data"][0] = "0x" + bytes(data).hex()
        number = lambda name: int(tx[name], 16)
        raw = lambda text: bytes.fromhex(text[2:])
        body = [int(tx["gasLimit"][0], 16), raw(tx["to"] or "0x"), int(tx["value"][0], 16), raw(tx["data"][0])]
        kind = 0
        if "accessLists" in tx:
            kind = 1
            body.append([[raw(one["address"]), [raw(key) for key in one["storageKeys"]]] for one in tx["accessLists"][0]])
        if "maxFeePerGas" in tx:
            kind = 2
            body = [number("nonce"), number("maxPriorityFeePerGas"), number("maxFeePerGas"), *body]
        else:
            body = [number("nonce"), number("gasPrice"), *body]
        if "maxFeePerBlobGas" in tx:
            kind = 3
            body += [number("maxFeePerBlobGas"), [raw(one) for one in tx["blobVersionedHashes"]]]
        if "authorizationList" in tx:
            kind = 4
            body.append([[int(one["chainId"], 16), raw(one["address"]), int(one["nonce"], 16), int(one.get("yParity", one["v"]), 16), int(one["r"], 16), int(one["s"], 16)] for one in tx["authorizationList"]])
        key = int(tx["secretKey"], 16)
        if kind:
            body = [1, *body]
            odd, r, s = sign(key, bytes([kind]) + rlp(body))
            signed = bytes([kind]) + rlp([*body, odd, r, s])
        else:
            odd, r, s = sign(key, rlp([*body, 1, 0, 0]))
            signed = rlp([*body, 37 + odd, r, s])
        entry.clear()
        entry |= {"hash": "0x" + "00" * 32, "logs": "0x" + "00" * 32, "txbytes": "0x" + signed.hex()}
        entry["indexes"] = {"data": 0, "gas": 0, "value": 0}


# --- Making, running and comparing

NOTHING = "nothing", ""


def list_files(fixtures):
    """The files with state tests for Osaka and what comes after it on the main network, and their sizes"""
    out = []
    for fork in ("osaka", "bpo1", "bpo2"):
        for folder, _, names in os.walk(os.path.join(fixtures, "state_tests", "for_" + fork)):
            out += [os.path.join(folder, name) for name in names if name.endswith(".json")]
    return sorted(path for path in out if os.path.getsize(path) < 2_000_000)


def usable(test):
    entries = [one for entries in test["post"].values() for one in entries]
    tx = test["transaction"]
    return len(entries) == 1 and "expectException" not in entries[0] and "secretKey" in tx and len(json.dumps(test)) < 200_000


def make(job):
    """Writes `count` changed tests into one file."""
    files, seed, count, path = job
    dice = random.Random(seed)
    random.seed(seed)
    tests = []
    for one in dice.sample(files, min(len(files), 40)):
        with open(one) as text:
            its = [(name, test) for name, test in json.load(text).items() if usable(test)]
        tests += dice.sample(its, min(len(its), 4))
    fragments = [split(bytes.fromhex(one["code"][2:])) for _, test in tests for one in test["pre"].values()]
    fragments = [one for one in fragments if one] or [[b"\x00"]]
    changer = Changer(dice, fragments)
    out = {}
    for i in range(count):
        name, test = dice.choice(tests)
        test = {part: test[part] for part in ("env", "pre", "transaction", "post", "config") if part in test}
        test = json.loads(json.dumps(test))
        changer.test(test)
        out[f"{seed} {i} {name.split('/')[-1]}"] = test
    with open(path, "w") as text:
        json.dump(out, text)


def judge(job):
    """Lets eth-rattle find what this client has found. Gives what each says of each test."""
    conformance, path, mine = job
    with open(path) as text:
        tests = json.load(text)
    for name, test in tests.items():
        (entry,) = [one for entries in test["post"].values() for one in entries]
        why = mine.get(name, NOTHING)[1]
        if root := re.search(r"the state root is (0x\w+)", why):
            entry["hash"] = root[1]
        if logs := re.search(r"the hash of the logs is (0x\w+)", why):
            entry["logs"] = logs[1]
    with open(path, "w") as text:
        json.dump(tests, text)
    done = subprocess.run([conformance, "state", path], capture_output=True, text=True)
    theirs = {}
    for line in done.stdout.split("\n"):
        if line.startswith("FAIL "):
            name, why = re.match(r"(.*) \w+ \d+: (.*)", line[len(f"FAIL {path} ") :]).groups()
            theirs[name] = why
    totals = re.search(r"(\d+) passed, (\d+) failed", done.stdout)
    if not totals or int(totals[1]) + int(totals[2]) != len(tests) or int(totals[2]) != len(theirs):
        return path, [("different", "", f"the other program: {done.returncode} {done.stdout[-300:]} {done.stderr[-300:]}")]
    out = []
    for name in tests:
        word, why = mine.get(name, NOTHING)
        other = theirs.get(name)
        refused = re.match(r"transaction: refused, but it is valid: (.*)", why)
        if word == "failed" and refused and other and other.startswith("invalid by"):
            out.append(("refused by both", name, f"{refused[1]}  |  {other[11:]}"))
        elif word == "failed" and not refused and "state root is" in why and "hash of the logs is" in why and other is None:
            out.append(("the same for both", name, ""))
        else:
            out.append(("different", name, f"{word} {why}  |  {other}"))
    return path, out


def main():
    if len(sys.argv) < 6:
        sys.exit(__doc__)
    ethtest, conformance, fixtures, seed, count = *sys.argv[1:5], int(sys.argv[5])
    through = sys.argv[6] if len(sys.argv) > 6 else "evm"
    folder = sys.argv[7] if len(sys.argv) > 7 else tempfile.mkdtemp(prefix="changed-tests-")
    os.makedirs(folder, exist_ok=True)
    threads = int(os.environ.get("THREADS", "16"))
    size = 500  # The other program shows at most 1,000 failures.
    files = list_files(fixtures)
    sums, reasons, differences = collections.Counter(), collections.Counter(), []
    with concurrent.futures.ProcessPoolExecutor(threads) as pool:
        for step, start in enumerate(range(0, count, size * threads)):
            place = os.path.join(folder, f"{seed}-{step}")
            shutil.rmtree(place, ignore_errors=True)
            os.makedirs(place)
            starts = range(start, min(count, start + size * threads), size)
            jobs = [(files, f"{seed}-{first}", min(size, count - first), f"{place}/{first}.json") for first in starts]
            list(pool.map(make, jobs))
            results = place + ".tsv"
            done = subprocess.run([ethtest, "--through", through, "--threads", str(threads), "--results", results, place], capture_output=True, text=True)
            if done.returncode not in (0, 1):
                sys.exit(f"ethtest ended with {done.returncode}: {done.stderr}{done.stdout[-2000:]}")
            mine = collections.defaultdict(dict)
            with open(results) as lines:
                for line in lines:
                    word, path, name, why = line.rstrip("\n").split("\t")
                    mine[path][name] = word, why
            for path, verdicts in pool.map(judge, [(conformance, job[3], mine[job[3]]) for job in jobs]):
                is_kept = False
                for word, name, why in verdicts:
                    sums[word] += 1
                    if word == "different":
                        differences.append((path, name, why))
                        is_kept = True
                    elif why:
                        reasons[why] += 1
                if not is_kept:
                    os.remove(path)
            if not os.listdir(place):
                os.rmdir(place)
                os.remove(results)
    for what, many in reasons.most_common():
        print(f"{many:8}  {what}")
    for path, name, why in differences[:200]:
        print(f"DIFFERENT {name}\n  in {path}\n  {why}")
    print(", ".join(f"{many} {what}" for what, many in sorted(sums.items())))
    sys.exit(1 if differences or not sums["the same for both"] else 0)


if __name__ == "__main__":
    main()
