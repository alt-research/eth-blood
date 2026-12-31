#!/usr/bin/env python3
"""Drives a real ethblood over its two ports, as a consensus client and as hostile callers do.

    tools/drive.py ./ethblood [blocks] [amsterdam] [simulation] [finality] [signers] [blobs] [crowd] [abuse] [fuzz] [busy] [steady] [past] [restart] [codes] [faults] [filters] [sockets] [numbers]

Each part gets a client of its own with a new folder, and all run if none is named. It takes about a minute and needs nothing
but Python. The network is apps/ethblood/dev-genesis.json, whose money belongs to the private key 1. For the part amsterdam it is
amsterdam-genesis.json beside that, which begins with Osaka and comes to Amsterdam with its third block.
"""
import base64
import collections
import copy
import fcntl
import hashlib
import hmac
import importlib.util
import http.client
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

GENESIS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "apps", "ethblood", "dev-genesis.json")
NEWER = os.path.join(os.path.dirname(GENESIS), "amsterdam-genesis.json")
CHAIN = 1337
ZERO = "0x" + "00" * 32
failed = 0


def check(what, holds, seen=""):
    global failed
    failed += not holds
    print(("ok      " if holds else "FAILED  ") + what + ("" if holds else ": %s" % str(seen)[:400]))


# Hashes, RLP and signatures, slow and simple


def keccak(data):
    def turn(x, n):
        n %= 64
        return ((x << n) | (x >> (64 - n))) & (2**64 - 1)

    state = [0] * 25
    padded = bytearray(data) + b"\x01" + b"\0" * ((-len(data) - 1) % 136)
    padded[-1] |= 0x80
    for start in range(0, len(padded), 136):
        for i in range(17):
            state[i] ^= int.from_bytes(padded[start + 8 * i : start + 8 * i + 8], "little")
        r = 1
        for _ in range(24):
            c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
            d = [c[(x - 1) % 5] ^ turn(c[(x + 1) % 5], 1) for x in range(5)]
            state = [state[i] ^ d[i % 5] for i in range(25)]
            x, y, now = 1, 0, state[1]
            for t in range(24):
                x, y = y, (2 * x + 3 * y) % 5
                now, state[x + 5 * y] = state[x + 5 * y], turn(now, (t + 1) * (t + 2) // 2)
            for y in range(0, 25, 5):
                row = state[y : y + 5]
                for x in range(5):
                    state[y + x] = row[x] ^ (~row[(x + 1) % 5] & row[(x + 2) % 5])
            for j in range(7):
                r = ((r << 1) ^ ((r >> 7) * 0x171)) % 256
                if r & 2:
                    state[0] ^= 1 << ((1 << j) - 1)
    return b"".join(x.to_bytes(8, "little") for x in state[:4])


P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)


def add(a, b):
    if a is None or b is None:
        return b if a is None else a
    if a[0] == b[0] and (a[1] + b[1]) % P == 0:
        return None
    if a == b:
        slope = 3 * a[0] * a[0] * pow(2 * a[1], -1, P) % P
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, P) % P
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def times(k, point=G):
    out = None
    while k:
        if k & 1:
            out = add(out, point)
        point, k = add(point, point), k >> 1
    return out


def sign(key, digest):
    k = int.from_bytes(hashlib.sha256(key.to_bytes(32, "big") + digest).digest(), "big") % N
    x, y = times(k)
    s, odd = pow(k, -1, N) * (int.from_bytes(digest, "big") + x * key) % N, y & 1
    return [odd, x, s] if s <= N // 2 else [odd ^ 1, x, N - s]


def rlp(x):
    if isinstance(x, int):
        x = x.to_bytes((x.bit_length() + 7) // 8, "big")
    if isinstance(x, bytes):
        if len(x) == 1 and x[0] < 128:
            return x
        head = 0x80
    else:
        x, head = b"".join(map(rlp, x)), 0xC0
    if len(x) < 56:
        return bytes([head + len(x)]) + x
    size = len(x).to_bytes((len(x).bit_length() + 7) // 8, "big")
    return bytes([head + 55 + len(size)]) + size + x


def hexed(b):
    return "0x" + b.hex()


ME = hexed(keccak(b"".join(x.to_bytes(32, "big") for x in G))[12:])
TO = "0x" + "11" * 20


def rewards(block, receipts, percentiles):
    """What `eth_feeHistory` has to say of a block, by the rule of execution-apis. Geth 1.17.12 takes the header's gas in place of the sum of
    the receipts, which is less since Amsterdam, so it can't be asked."""
    fee = int(block["baseFeePerGas"], 16)
    tips = sorted((int(r["effectiveGasPrice"], 16) - fee, int(r["gasUsed"], 16)) for r in receipts)
    everything, out = sum(gas for _, gas in tips), []
    for p in percentiles:
        goal, so_far, found = int(float(everything) * p / 100), 0, 0
        for found, gas in tips:
            so_far += gas
            if so_far >= goal:
                break
        out.append(hex(found))
    return out


def transaction(nonce, to=b"\x11" * 20, value=0, data=b"", gas=100_000, key=1, times=1):
    body = [CHAIN, nonce, times * 10**9, times * 10**11, gas, to, value, data, []]
    return hexed(b"\x02" + rlp(body + sign(key, keccak(b"\x02" + rlp(body)))))


def delegating(nonce, authorizations, key=1):
    body = [CHAIN, nonce, 10**9, 10**11, 1_000_000, b"\x11" * 20, 0, b"", [], authorizations]
    return hexed(b"\x04" + rlp(body + sign(key, keccak(b"\x04" + rlp(body)))))


# The blob of zeros. Its commitment and all its proofs are the point at infinity.
INFINITY = b"\xc0" + b"\0" * 47
BLOB_HASH = b"\x01" + hashlib.sha256(INFINITY).digest()[1:]


def with_blobs(nonce, count, proof=INFINITY, hash=BLOB_HASH, version=1, key=1):
    body = [CHAIN, nonce, 10**9, 10**11, 30_000, b"\x11" * 20, 0, b"", [], 100, [hash] * count]
    body += sign(key, keccak(b"\x03" + rlp(body)))
    proofs = [INFINITY] * (128 * count - 1) + [proof]
    return hexed(b"\x03" + rlp([body, version, [b"\0" * 131072] * count, [INFINITY] * count, proofs]))


# The client, and requests to it


def token(key, ago=0, alg="HS256", claims=None):
    def part(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

    claims = {"iat": int(time.time()) - ago} if claims is None else claims
    signed = part(json.dumps({"typ": "JWT", "alg": alg}).encode()) + "." + part(json.dumps(claims).encode())
    return signed + "." + part(hmac.new(key, signed.encode(), hashlib.sha256).digest())


class Port:
    def __init__(self, number, key=None):
        self.number, self.key = number, key
        self.connection = http.client.HTTPConnection("127.0.0.1", number, timeout=60)
        self.last = time.monotonic()

    def post(self, body, headers=None):
        all = {"Content-Type": "application/json"}
        if self.key:
            all["Authorization"] = "Bearer " + token(self.key)
        # The client closes a connection on which nobody has said anything for a minute.
        if time.monotonic() - self.last > 50:
            self.connection.close()
        self.connection.request("POST", "/", body, all | (headers or {}))
        answer = self.connection.getresponse()
        read = answer.read()
        self.last = time.monotonic()
        return answer.status, read

    def full(self, method, *params):
        status, body = self.post(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
        assert status == 200, (status, body)
        return json.loads(body)

    def __call__(self, method, *params):
        answer = self.full(method, *params)
        assert "error" not in answer, (method, answer["error"])
        return answer["result"]


GIVEN, ONE_AT_A_TIME, PORTS = collections.deque(), threading.Lock(), "/tmp/ethblood-ports-%d" % os.getuid()


def free_port():
    """A port that nobody has, and not one of the last thousand from here. It isn't one of those that the system gives to callers, since
    such a caller could take it before the client does. Between this and the client's start, another tool could find it free as well. So
    each port is a byte of a file, and whoever gives it to a client has a lock on that byte."""
    global LOCKS
    with ONE_AT_A_TIME:
        if not GIVEN:
            LOCKS = os.open(PORTS, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        while True:
            port = 10_000 + random.SystemRandom().randrange(20_000)
            if port in GIVEN:
                continue
            try:
                fcntl.lockf(LOCKS, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, port)
                with socket.socket() as s:
                    s.bind(("127.0.0.1", port))
            except OSError:
                continue
            GIVEN.append(port)
            if len(GIVEN) > 1000:
                fcntl.lockf(LOCKS, fcntl.LOCK_UN, 1, GIVEN.popleft())
            return port


class Client:
    more = []  # Options for the program

    def __init__(self, program, folder, genesis=None):
        self.program, self.folder, self.genesis = program, folder, genesis or GENESIS
        # From when on the blocks are of Amsterdam, and the gas limit that they should have then
        self.amsterdam, self.gas_target = json.load(open(self.genesis))["config"].get("amsterdamTime", 2**64), 60_000_000
        self.is_quiet = True  # Whether no process of the client may end by a fault
        self.start()

    def start(self):
        engine, public, secret = free_port(), free_port(), self.folder + "/jwt.hex"
        self.process = subprocess.Popen(
            [self.program, "--genesis", self.genesis, "--folder", self.folder + "/data", "--jwt-secret", secret]
            + ["--engine-port", str(engine), "--port", str(public), *self.more],
            stderr=subprocess.PIPE,
            text=True,
        )
        line = self.process.stderr.readline()
        # First it says what it has lost, if anything.
        while line.startswith("ethblood: ") and "is lost" in line:
            print("        " + line.strip())
            line = self.process.stderr.readline()
        assert "engine on" in line, line
        # What it says from now on. The process for the public port ends by itself only if it has a fault.
        self.said = []
        threading.Thread(target=lambda said, lines: said.extend(lines), args=(self.said, self.process.stderr), daemon=True).start()
        self.key = bytes.fromhex(open(secret).read().strip().removeprefix("0x"))
        # It says so just before the ports are open.
        for port in (engine, public):
            until = time.time() + 20
            while True:
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=5).close()
                    break
                except ConnectionRefusedError:
                    assert self.process.poll() is None and time.time() < until, "port %d stays closed" % port
                    time.sleep(0.01)
        self.engine, self.public = Port(engine, self.key), Port(public)

    def kill(self):
        self.process.send_signal(signal.SIGKILL)
        self.process.wait()
        said = getattr(self, "said", [])
        lines = said().split("\n") if callable(said) else said
        faults = [it.strip() for it in lines if "blood trap" in it or "has ended" in it]
        if getattr(self, "is_quiet", True) and faults:
            check("no process of the client has a fault", False, faults)

    def first(self):
        block = self.public("eth_getBlockByNumber", "0x0", False)
        return block["hash"], int(block["timestamp"], 16)

    def choose(self, head, attributes=None, safe=ZERO, finalized=ZERO):
        state = {"headBlockHash": head, "safeBlockHash": safe, "finalizedBlockHash": finalized}
        version = 4 if attributes and "slotNumber" in attributes else 3
        out = self.engine("engine_forkchoiceUpdatedV%d" % version, state, attributes)
        assert out["payloadStatus"] == {"status": "VALID", "latestValidHash": head, "validationError": None}, out
        return out["payloadId"]

    def make(self, parent, at, withdrawals=()):
        """Has a block built on `parent`, gives it back to the client, and makes it the head. Gives all of getPayload."""
        built = self.build(parent, at, withdrawals)
        self.choose(built["executionPayload"]["blockHash"], safe=parent)
        return built

    def unchosen(self, parent, at):
        """The same, but the head stays where it is."""
        return self.build(parent, at)["executionPayload"]["blockHash"]

    def build(self, parent, at, withdrawals=()):
        root = "0x" + "%064x" % at
        attributes = {"timestamp": hex(at), "prevRandao": root, "suggestedFeeRecipient": "0x" + "aa" * 20}
        attributes |= {"withdrawals": list(withdrawals), "parentBeaconBlockRoot": root}
        is_new = at >= self.amsterdam
        if is_new:
            attributes |= {"slotNumber": hex(at // 12), "targetGasLimit": hex(self.gas_target)}
        built = self.engine("engine_getPayloadV6" if is_new else "engine_getPayloadV5", self.choose(parent, attributes))
        payload = built["executionPayload"]
        hashes = ["0x01" + hashlib.sha256(bytes.fromhex(c[2:])).hexdigest()[2:] for c in built["blobsBundle"]["commitments"]]
        status = self.engine("engine_newPayloadV5" if is_new else "engine_newPayloadV4", payload, hashes, root, built["executionRequests"])
        assert status["status"] == "VALID", status
        return built | {"hashes": hashes, "root": root}


# What is tried


def blocks(client):
    ask = client.public
    first, at = client.first()
    sent = [ask("eth_sendRawTransaction", transaction(i, value=5 + i)) for i in range(3)]
    # A contract that puts 1 into slot 0, logs 0xaa, and gives back 42
    run = bytes.fromhex("600160005560aa60005260206000a0602a60005260206000f3")
    sent.append(ask("eth_sendRawTransaction", transaction(3, b"", data=bytes.fromhex("6019600c60003960196000f3") + run, gas=300_000)))
    gift = {"index": "0x0", "validatorIndex": "0x1", "address": "0x" + "22" * 20, "amount": "0x5"}
    one = client.make(first, at + 12, [gift])["executionPayload"]
    check("a block with four transactions", len(one["transactions"]) == 4 and ask("eth_blockNumber") == "0x1")
    receipt = ask("eth_getTransactionReceipt", sent[3])
    contract = receipt["contractAddress"]
    check("a receipt", receipt["status"] == "0x1" and receipt["blockHash"] == one["blockHash"], receipt)
    check("code", ask("eth_getCode", contract, "latest") == hexed(run))
    check("a call", int(ask("eth_call", {"to": contract}, "latest"), 16) == 42)
    check("an estimate", int(ask("eth_estimateGas", {"to": contract, "from": ME}), 16) in range(43_000, 50_000))
    check("a withdrawal", ask("eth_getBalance", "0x" + "22" * 20, "latest") == hex(5 * 10**9))
    call = ask("eth_sendRawTransaction", transaction(4, bytes.fromhex(contract[2:])))
    check("a nonce that waits", ask("eth_getTransactionCount", ME, "pending") == "0x5" and ask("eth_getTransactionCount", ME, "latest") == "0x4")
    two = client.make(one["blockHash"], at + 24)["executionPayload"]
    logs = ask("eth_getLogs", {"fromBlock": "0x0", "toBlock": "latest", "address": contract})
    check("a log", len(logs) == 1 and logs[0]["transactionHash"] == call and logs[0]["blockHash"] == two["blockHash"], logs)
    check("a slot now and before", [ask("eth_getStorageAt", contract, "0x0", n)[-1] for n in ("0x2", "0x1")] == ["1", "0"])
    proof = ask("eth_getProof", contract, ["0x0"], "latest")
    root = bytes.fromhex(two["stateRoot"][2:])
    check("a proof", keccak(bytes.fromhex(proof["accountProof"][0][2:])) == root and proof["storageProof"][0]["value"] == "0x1", proof)
    bodies = client.engine("engine_getPayloadBodiesByRangeV1", "0x1", "0x5")
    check("bodies", [len(b["transactions"]) for b in bodies] == [4, 1])
    wrong = dict(two, stateRoot=ZERO)
    status = client.engine("engine_newPayloadV4", wrong, [], "0x" + "%064x" % (at + 24), [])
    check("another hash", status["status"] == "INVALID" and status["latestValidHash"] is None, status)
    orphan = client.engine.full("engine_forkchoiceUpdatedV3", {"headBlockHash": "0x" + "77" * 32, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO})
    check("an unknown head", orphan["result"]["payloadStatus"]["status"] == "SYNCING", orphan)
    other = client.make(first, at + 13)["executionPayload"]
    check("another branch, with the transactions of the first", ask("eth_blockNumber") == "0x1" and len(other["transactions"]) == 5, len(other["transactions"]))
    client.choose(other["blockHash"], safe=other["blockHash"])
    client.choose(two["blockHash"])
    check("the old branch is no longer safe", ask("eth_getBlockByNumber", "safe", False) is None)
    for name in ["eth_getBalance", "eth_getCode", "eth_getTransactionCount", "eth_getStorageAt", "eth_getProof", "eth_call"]:
        args = [{"to": TO}] if name == "eth_call" else [TO]
        if name == "eth_getStorageAt":
            args.append("0x0")
        if name == "eth_getProof":
            args.append([])
        for block, code in [(other["blockHash"], -32000), ("0x" + "77" * 32, -32001)]:
            response = ask.full(name, *args, {"blockHash": block, "requireCanonical": True})
            check(name + " canonicality " + str(code), response.get("error", {}).get("code") == code, response)
    check("back to the first branch", ask("eth_getTransactionReceipt", call)["blockHash"] == two["blockHash"])
    client.choose(first)
    check("before its block, a transaction waits again and has no receipt",
          ask("eth_getTransactionReceipt", call) is None and ask("eth_getTransactionByHash", call)["blockHash"] is None)
    ask("eth_sendRawTransaction", transaction(4, times=2))
    check("another one took its place, so it is nowhere", ask("eth_getTransactionReceipt", call) is None and ask("eth_getTransactionByHash", call) is None)
    client.choose(two["blockHash"])
    check("and is in its block again", ask("eth_getTransactionReceipt", call)["blockHash"] == two["blockHash"])


HEADER = ["parentHash", "sha3Uncles", "miner", "stateRoot", "transactionsRoot", "receiptsRoot", "logsBloom", "difficulty", "number"]
HEADER += ["gasLimit", "gasUsed", "timestamp", "extraData", "mixHash", "nonce", "baseFeePerGas", "withdrawalsRoot", "blobGasUsed"]
HEADER += ["excessBlobGas", "parentBeaconBlockRoot", "requestsHash", "blockAccessListHash", "slotNumber"]
NUMBERS = {"difficulty", "number", "gasLimit", "gasUsed", "timestamp", "baseFeePerGas", "blobGasUsed", "excessBlobGas", "slotNumber"}


def header_hash(block):
    return hexed(keccak(rlp([int(block[k], 16) if k in NUMBERS else bytes.fromhex(block[k][2:]) for k in HEADER if k in block])))


def simulation(client):
    ask = client.public
    first, at = client.first()

    def simulate(blocks, strict=True):
        return ask.full("eth_simulateV1", {"blockStateCalls": blocks, "validation": strict, "returnFullTransactions": True}, "latest")

    tx = {"from": ME, "to": TO, "gas": "0x186a0"}
    hashes = ["0x01%062x" % i for i in range(10)]

    def blob(start, end):
        return tx | {"maxFeePerGas": "0x77359400", "maxFeePerBlobGas": "0x3", "blobVersionedHashes": hashes[start:end]}

    # The simulated chain starts in Osaka. A synthetic Amsterdam header has no slot to inherit.
    for strict in (False, True):
        result = simulate([{}, {}, {}, {"calls": [tx | {"maxFeePerGas": "0x77359400"}]}], strict)
        blocks = result.get("result", [])
        check("simulated headers cross Amsterdam with validation %s" % strict,
              len(blocks) == 4 and all("slotNumber" not in block for block in blocks)
              and ["blockAccessListHash" in block for block in blocks] == [False, False, True, True]
              and [b["parentHash"] for b in blocks] == [first] + [b["hash"] for b in blocks[:-1]]
              and blocks[-1]["transactions"][0]["blockHash"] == blocks[-1]["hash"], result.get("error"))

    auth = {"chainId": "0x0", "nonce": "0x0", "address": TO, "yParity": "0x0", "r": "0x1", "s": "0x2"}
    legacy = tx | {"gasPrice": "0x77359400"}
    for name, call in [
        ("blob and gasPrice", legacy | {"blobVersionedHashes": hashes[:1], "maxFeePerBlobGas": "0x3"}),
        ("blob and authorizationList", blob(0, 1) | {"authorizationList": [auth]}),
        ("gasPrice and authorizationList", legacy | {"authorizationList": [auth]}),
    ]:
        for strict in (False, True):
            result = simulate([{"calls": [call]}], strict)
            check("reject %s with validation %s" % (name, strict), result.get("error", {}).get("code") == -32602, str(result)[:200])

    nine = {"calls": [blob(0, 5), blob(5, 9)]}
    ten = {"calls": [blob(0, 5), blob(5, 10)]}
    result = simulate([nine, nine, ten])
    check("blob budget resets each block and increases at Amsterdam",
          [int(b["blobGasUsed"], 16) for b in result.get("result", [])] == [n * 131072 for n in (9, 9, 10)], result.get("error"))
    check("strict Osaka rejects ten blobs", simulate([ten]).get("error", {}).get("code") == -38015)
    check("unchecked simulation can exceed block blob budget", "result" in simulate([ten], False))

    # CALLER BALANCE and BLOBBASEFEE, both inside the blob transaction and afterwards.
    overrides = {TO: {"code": "0x33315f524a60205260405ff3"}, ME: {"balance": "0x1000000"}}
    for time_ in (at + 12, at + 36):
        roots = []
        for name, fields, paid in [
            ("plain", {}, 0), ("omitted", {"blobVersionedHashes": hashes[:1]}, 0),
            ("zero", {"blobVersionedHashes": hashes[:1], "maxFeePerBlobGas": "0x0"}, 0),
            ("paid", {"blobVersionedHashes": hashes[:1], "maxFeePerBlobGas": "0x3"}, 2 * 131072),
        ]:
            result = simulate([{"blockOverrides": {"time": hex(time_), "blobBaseFee": "0x2"},
                                "stateOverrides": overrides, "calls": [tx | fields, tx]}], False)
            block = result.get("result", [{}])[0]
            expected = "0x%064x%064x" % (0x1000000 - paid, 2)
            check("blob payment %s at %d preserves the opcode price" % (name, time_),
                  [c["returnData"] for c in block.get("calls", [])] == [expected, expected], result.get("error"))
            roots.append((block.get("stateRoot"), block.get("blockAccessListHash")))
        check("only paid blobs affect balances and the access list at %d" % time_,
              roots[0] == roots[1] == roots[2] and roots[2][0] != roots[3][0]
              and (time_ < client.amsterdam or roots[2][1] != roots[3][1]), roots)


def finality(client):
    first, at = client.first()
    a = client.make(first, at + 12)["executionPayload"]["blockHash"]
    head = client.make(a, at + 24)["executionPayload"]["blockHash"]
    other = client.unchosen(first, at + 36)
    tip = client.unchosen(other, at + 48)
    client.choose(head, safe=a, finalized=a)
    client.choose(head)  # Zero markers on the same branch keep the known checkpoint.

    def markers():
        return [(client.public("eth_getBlockByNumber", tag, False) or {}).get("hash") for tag in ("latest", "safe", "finalized", "0x1")]

    expected = [head, a, a, a]
    check("zero markers preserve canonical finality", markers() == expected)
    for final in (a, ZERO):
        choice = {"headBlockHash": tip, "safeBlockHash": other, "finalizedBlockHash": final}
        answer = client.engine.full("engine_forkchoiceUpdatedV3", choice, None)
        check("finality conflicts leave all heads unchanged (zero=%s)" % (final == ZERO),
              answer.get("error", {}).get("code") == -38002 and markers() == expected, answer)
    client.kill()
    client.start()
    check("finality survives restart", markers() == expected)


def amsterdam(client):
    ask = client.public
    first, at = client.first()
    # One of Osaka, one more, and then the new fork
    ask("eth_sendRawTransaction", transaction(0, value=5))
    one = client.make(first, at + 12)["executionPayload"]
    two = client.make(one["blockHash"], at + 24)["executionPayload"]
    check("two blocks of Osaka", len(one["transactions"]) == 1 and "blockAccessList" not in two and at + 36 == client.amsterdam)
    # Enough for Amsterdam, and too little for Osaka. After the fork only the money is missing.
    cheap = transaction(0, gas=15_000, key=999)
    before = ask.full("eth_sendRawTransaction", cheap)
    # Ether to somebody new, whose account costs 183,600 gas for state, and a contract that puts 1 into slot 0 when it is called
    run = bytes.fromhex("600160005500")
    sent = [ask("eth_sendRawTransaction", transaction(1, b"\x33" * 20, value=7, gas=400_000))]
    sent.append(ask("eth_sendRawTransaction", transaction(2, b"", data=bytes.fromhex("6006600c60003960066000f3") + run, gas=1_000_000)))
    gift = {"index": "0x0", "validatorIndex": "0x1", "address": "0x" + "22" * 20, "amount": "0x5"}
    client.gas_target = 100_000_000
    built = client.make(two["blockHash"], at + 36, [gift])
    three = built["executionPayload"]
    after = ask.full("eth_sendRawTransaction", cheap)
    check("a new transaction meets the rules of the head's fork", "intrinsic" in str(before) and "insufficient funds" in str(after), (before, after))
    receipts = [ask("eth_getTransactionReceipt", h) for h in sent]
    contract = receipts[1]["contractAddress"]
    check("the first block of Amsterdam", len(three["transactions"]) == 2 and ask("eth_blockNumber") == "0x3" and [r["status"] for r in receipts] == ["0x1"] * 2, receipts)
    check("its slot, and its gas limit on the way to the wish", int(three["slotNumber"], 16) == (at + 36) // 12
          and int(three["gasLimit"], 16) == 60_000_000 + 60_000_000 // 1024 - 1, three["gasLimit"])
    log = receipts[0]["logs"]
    check("ether that moves leaves a log", len(log) == 1 and log[0]["address"] == "0x" + "ff" * 19 + "fe" and int(log[0]["data"], 16) == 7
          and log[0]["topics"][1:] == ["0x" + "00" * 12 + a for a in (ME[2:], "33" * 20)], log)
    paid = [int(r["gasUsed"], 16) for r in receipts]
    check("the block counts gas for state apart", paid[0] == 12_000 + 9_000 + 183_600 and 183_600 < int(three["gasUsed"], 16) < sum(paid), (paid, three["gasUsed"]))
    listed = bytes.fromhex(three["blockAccessList"][2:])
    block = ask("eth_getBlockByNumber", "0x3", False)
    check("its list of accesses", block["blockAccessListHash"] == hexed(keccak(listed))
          and all(bytes.fromhex(a) in listed for a in (ME[2:], "33" * 20, "22" * 20, contract[2:])) and b"\x11" * 20 not in listed)
    check("its hash", header_hash(block) == three["blockHash"], header_hash(block))

    def tell(payload, version=5):
        return client.engine.full("engine_newPayloadV%d" % version, payload, built["hashes"], built["root"], built["executionRequests"])

    # Another list in the same block has another hash. With a header that fits, only the run shows that it is wrong.
    other = hexed(listed.replace(b"\x33" * 20, b"\x34" * 20))
    status = tell(three | {"blockAccessList": other})["result"]
    check("another list than the header's", status["status"] == "INVALID" and status["latestValidHash"] is None, status)
    forged = header_hash(block | {"blockAccessListHash": hexed(keccak(bytes.fromhex(other[2:])))})
    status = tell(three | {"blockAccessList": other, "blockHash": forged})["result"]
    check("a list that isn't what the block does", status["status"] == "INVALID" and status["latestValidHash"] == two["blockHash"], status)
    forged = header_hash(block | {"slotNumber": "0x99"})
    status = tell(three | {"slotNumber": "0x99", "blockHash": forged})["result"]
    check("another slot is another block, and valid", status["status"] == "VALID" and status["latestValidHash"] == forged, status)
    codes = [tell(three, 4).get("error", {}).get("code"), tell(two, 5).get("error", {}).get("code")]
    check("each version is for its fork", codes[0] in (-32602, -38005) and codes[1] in (-32602, -38005), codes)

    ask("eth_sendRawTransaction", transaction(3, bytes.fromhex(contract[2:]), gas=300_000))
    four = client.make(three["blockHash"], at + 48)["executionPayload"]
    check("a slot that is new", ask("eth_getStorageAt", contract, "0x0", "latest")[-1] == "1" and int(four["gasUsed"], 16) >= 64 * 1530, four["gasUsed"])
    client.kill()
    client.start()
    ask = client.public
    check("after a kill", ask("eth_getBlockByNumber", "latest", False)["hash"] == four["blockHash"]
          and ask("eth_getTransactionReceipt", sent[0])["gasUsed"] == hex(paid[0]))
    client.gas_target = 60_000_000
    five = client.make(four["blockHash"], at + 60)["executionPayload"]
    check("a block without transactions", five["transactions"] == [] and len(five["blockAccessList"]) > 2 and int(five["gasLimit"], 16) < int(four["gasLimit"], 16))
    # Back to Osaka, and into the fork a second time
    client.choose(two["blockHash"])
    check("back before the fork", ask("eth_getCode", contract, "latest") == "0x" and ask("eth_getTransactionReceipt", sent[0]) is None)
    again = client.make(two["blockHash"], at + 40)["executionPayload"]
    check("the same transactions on another branch", len(again["transactions"]) == 3 and ask("eth_getStorageAt", contract, "0x0", "latest")[-1] == "1")
    client.choose(five["blockHash"])
    check("and back again", ask("eth_getTransactionReceipt", sent[0])["blockHash"] == three["blockHash"])
    # EIP-7928: the consensus client gets the lists of old blocks back, whether they were built before a kill or on another branch
    of_amsterdam = [three, four, five, again]
    by_hash = client.engine("engine_getPayloadBodiesByHashV2", [p["blockHash"] for p in [two, *of_amsterdam]])
    by_number = client.engine("engine_getPayloadBodiesByRangeV2", "0x2", "0x4")
    check("lists of old blocks", [b["blockAccessList"] for b in by_hash] == [None] + [p["blockAccessList"] for p in of_amsterdam] and by_number == by_hash[:4]
          and [b["transactions"] for b in by_hash[1:]] == [p["transactions"] for p in of_amsterdam])


def blobs(client):
    ask = client.public
    first, at = client.first()
    generator = bytes.fromhex("97f1d3a73197d7942695638c4fa9ac0fc3688c4f9774b905a14e3a3f171bac586c55e83ff97a1aeffb3af00adb22c6bb")
    for what, raw in [
        ("a wrong proof", with_blobs(0, 1, proof=generator)),
        ("a proof that is no point", with_blobs(0, 1, proof=b"\xff" * 48)),
        ("another hash", with_blobs(0, 1, hash=b"\x01" + b"\x22" * 31)),
        ("seven blobs", with_blobs(0, 7)),
        ("proofs from before Osaka", with_blobs(0, 1, version=0)),
    ]:
        out = ask.full("eth_sendRawTransaction", raw)
        check(what + " is refused", "error" in out, out)
    for nonce, count in enumerate((6, 3, 1)):
        ask("eth_sendRawTransaction", with_blobs(nonce, count))
    known, unknown = hexed(BLOB_HASH), "0x01" + "22" * 31
    check("getBlobsV2", len(client.engine("engine_getBlobsV2", [known])[0]["proofs"]) == 128)
    check("getBlobsV2 with one that isn't here", client.engine("engine_getBlobsV2", [known, unknown]) is None)
    one = client.make(first, at + 12)
    count = int(one["executionPayload"]["blobGasUsed"], 16) // 131072
    bundle = one["blobsBundle"]
    check("a block with nine blobs", [count, len(bundle["blobs"]), len(bundle["proofs"])] == [9, 9, 9 * 128], count)
    status = client.engine("engine_newPayloadV4", one["executionPayload"], one["hashes"][1:], one["root"], one["executionRequests"])
    check("a versioned hash too few", status["status"] == "INVALID", status)
    two = client.make(one["executionPayload"]["blockHash"], at + 24)
    client.choose(one["executionPayload"]["blockHash"])
    again = client.make(one["executionPayload"]["blockHash"], at + 36)
    same = [x["executionPayload"]["transactions"] for x in (two, again)]
    check("blobs of a block that was left go into the next one", same[0] == same[1] and len(same[0]) == 1 and len(again["blobsBundle"]["blobs"]) == 1)


def crowd(client):
    ask = client.public
    first, at = client.first()

    def why(transaction):
        return ask.full("eth_sendRawTransaction", transaction).get("error", {}).get("message", "")

    # What takes long to check is checked only for somebody who could pay for it: neither the proof nor the signature here can be right.
    generator = bytes.fromhex("97f1d3a73197d7942695638c4fa9ac0fc3688c4f9774b905a14e3a3f171bac586c55e83ff97a1aeffb3af00adb22c6bb")
    seen = why(with_blobs(0, 1, proof=generator, key=9))
    check("nobody checks blobs for an account without money", "insufficient funds" in seen, seen)
    broken = [[CHAIN, b"\x22" * 20, 0, 256, 1, 1]]
    seen = why(delegating(0, broken, key=9))
    check("nobody checks authorizations for an account without money", "insufficient funds" in seen, seen)
    seen = why(delegating(0, broken))
    check("but for others", "rlp" in seen, seen)
    # Who asks for much gas and uses little doesn't keep the others out of a block.
    greedy = 12
    for i in range(greedy):
        ask("eth_sendRawTransaction", transaction(i, gas=2**24))
    one = client.make(first, at + 12)["executionPayload"]
    check("a block of transactions that need far less gas than they ask for", len(one["transactions"]) == greedy, len(one["transactions"]))
    # An account that has given its account code may have one transaction here.
    body = b"\x05" + rlp([CHAIN, b"\x22" * 20, greedy + 1])
    ask("eth_sendRawTransaction", delegating(greedy, [[CHAIN, b"\x22" * 20, greedy + 1] + sign(1, keccak(body))]))
    seen = why(transaction(greedy + 1))
    check("nothing waits behind a transaction that gives its sender code", "delegated" in seen, seen)
    two = client.make(one["blockHash"], at + 24)["executionPayload"]
    check("it is in the next block", ask("eth_getCode", ME, "latest") == "0xef0100" + "22" * 20 and len(two["transactions"]) == 1)
    ask("eth_sendRawTransaction", transaction(greedy + 2))
    seen = why(transaction(greedy + 3))
    check("an account with code has one transaction here", "delegated" in seen, seen)


def raw(port, data, wait=5, close=False):
    """Sends bytes and gives the status of the answer, or what happened to the connection."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
            s.sendall(data)
            if close:
                s.shutdown(socket.SHUT_WR)
            out = s.recv(65536)
    except TimeoutError:
        return "silent"
    except OSError:
        return "closed"
    return int(out[9:12]) if out.startswith(b"HTTP/1.1 ") else "closed"


def abuse(client):
    one = b'{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}'
    engine, public, key = client.engine.number, client.public.number, client.key

    def both_answer():
        return all(b"result" in Port(*it).post(one)[1] for it in ((public,), (engine, key)))

    for what, header, want in [
        ("no token", None, 401),
        ("a token", token(key), 200),
        ("a token of 58 s ago", token(key, 58), 200),
        ("a token of 70 s ago", token(key, 70), 401),
        ("a token from the future", token(key, -70), 401),
        ("another key", token(b"x" * 32), 401),
        ("no algorithm", token(key, alg="none"), 401),
        ("no time", token(key, claims={}), 401),
        ("no signature", token(key).rsplit(".", 1)[0] + ".", 401),
    ]:
        got = Port(engine).post(one, {"Authorization": "Bearer " + header} if header else {})[0]
        check(what, got == want, got)
    twice = [b"Authorization: Bearer %s\r\n" % it.encode() for it in (token(key), token(b"x" * 32))]
    for what, lines in [("a right token and a wrong one", twice), ("a wrong token and a right one", twice[::-1]), ("the same token twice", twice[:1] * 2)]:
        got = raw(engine, b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: %d\r\n" % len(one) + b"".join(lines) + b"\r\n" + one)
        check(what, got == 400, got)

    size = b"Content-Length: %d\r\n" % len(one)
    usual = b"Host: localhost\r\nContent-Type: application/json\r\n"

    def send(headers, body=b"", line=b"POST / HTTP/1.1\r\n", **more):
        return raw(public, line + headers + b"\r\n" + body, **more)

    for what, got, want in [
        ("GET", send(usual, line=b"GET / HTTP/1.1\r\n"), [405]),
        ("a call with PUT", send(usual + size, one, b"PUT / HTTP/1.1\r\n"), [405]),
        ("another path", send(usual + size, one, b"POST /x HTTP/1.1\r\n"), [404]),
        ("another host", send(b"Host: evil.example\r\nContent-Type: application/json\r\n" + size, one), [403]),
        ("another type", send(b"Host: localhost\r\nContent-Type: text/plain\r\n" + size, one), [415]),
        ("a body that is too long", send(usual + b"Content-Length: 5242881\r\n"), [413]),
        ("a length beyond 64 bits", send(usual + b"Content-Length: 99999999999999999999999\r\n"), [400, 413]),
        ("two hosts", send(b"Host: localhost\r\n" + usual + size, one), [400]),
        ("two types", send(usual + b"Content-Type: application/json\r\n" + size, one), [400]),
        ("two origins", send(usual + b"Origin: http://localhost\r\nOrigin: https://evil.example\r\n" + size, one), [400]),
        ("the same length twice", send(usual + size + size, one), [400]),
        ("two lengths", send(usual + size + b"Content-Length: 5\r\n", one), [400]),
        ("a length and chunks", send(usual + size + b"Transfer-Encoding: chunked\r\n", one), [400]),
        ("chunks", send(usual + b"Transfer-Encoding: chunked\r\n", b"%x\r\n%s\r\n0\r\n\r\n" % (len(one), one)), [200]),
        ("a huge chunk", send(usual + b"Transfer-Encoding: chunked\r\n", b"ffffffffffffffff\r\nabc"), [400, 413]),
        ("a huge head", send(usual + b"X: " + b"a" * 200_000 + b"\r\n"), [400, 431, "closed"]),
        ("half a body", send(usual + size, one[:30], close=True), [400, "closed"]),
        ("no HTTP", raw(public, b"\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03" + b"\0" * 200), [400, "closed"]),
    ]:
        check(what, got in want, got)
    for what, body in [("five million brackets", b"[" * 5_000_000), ("a million objects", b'{"a":' * 1_000_000)]:
        with Timed() as time_:
            said = client.public.post(body)[1]
        check(what, b"error" in said and time_.within(3), str(time_))
    check("100 in a batch", client.public.post(b"[" + b",".join([one] * 100) + b"]")[1].count(b"result") == 100)
    check("101 in a batch", b"-32600" in client.public.post(b"[" + b",".join([one] * 101) + b"]")[1])

    idle = [socket.create_connection(("127.0.0.1", public)) for _ in range(300)]
    time.sleep(0.5)
    check("the engine's port while 300 connections hold the other one", b"result" in Port(engine, key).post(one)[1])
    for s in idle:
        s.close()
    time.sleep(1.5)
    check("both ports afterwards", both_answer())

    # JUMPDEST, SLOAD(GAS), and again: 50 million gas of new slots. Then a loop without anything.
    for what, code in [("a call that reads slots without end", "0x5b5a5450600056"), ("a call without end", "0x5b600056")]:
        with Timed() as time_:
            out = client.public.full("eth_call", {"input": code}, "latest")
        check(what, "error" in out and time_.within(5), (out, str(time_)))
    expensive(client)


class Timed:
    """How long something takes, compared with the machine: seconds of a machine on which nobody else works. What other programs take away makes
    this script as slow as the client, so a fixed piece of work just before and after says how much slower everything is now."""

    USUAL = 0.16  # What that piece takes on the machine for which the limits were chosen

    def __enter__(self):
        self.pace, self.begun = self.slowness(), time.time()
        return self

    def __exit__(self, *_):
        self.took = time.time() - self.begun
        self.pace = max(self.pace, self.slowness())

    def slowness(self):
        begun, x = time.time(), 1
        for i in range(1_000_000):
            x = (x * 31 + i) & 0xFFFFFFFF
        return max(1.0, (time.time() - begun) / self.USUAL)

    def within(self, limit):
        return self.took < limit * self.pace

    def __str__(self):
        return "%.2f s%s" % (self.took, "" if self.pace < 1.3 else ", with the machine %.1f times slower than usual" % self.pace)


def expensive(client):
    """What costs most for a few bytes: 50 million gas of the cheapest opcodes, over all methods that run something, and many at once."""
    loop, long = "0x5b600056", "0x" + "5b" * 24000 + "600056"
    # Whoever gives up at once is still told why.
    said = [client.public.full("eth_call", {"input": code}, "latest")["error"]["message"] for code in ("0xfe", "0x600456", "0x5b01")]
    check("reasons of short failures", said == ["invalid opcode: INVALID", "invalid jump destination", "stack underflow (0 <=> 2)"], said)
    for method, more in (("eth_call", []), ("eth_estimateGas", []), ("eth_createAccessList", []), ("debug_traceCall", [{"tracer": "callTracer"}]), ("debug_traceCall", [{}])):
        took, answers = [], []
        for code in (loop, long):
            with Timed() as time_:
                answers.append(client.public.full(method, {"input": code}, "latest", *more))
            took.append(time_)
        # Only a trace of each step runs one opcode after the other.
        most = 10 if more == [{}] else 2
        check("%s %s with 50 million gas in a loop: %s and %s" % (method, more[:1] or "", *took), all(it.within(most) for it in took) and "error" in json.dumps(answers), str(answers)[:300])
    # As many changed accounts as a request may have, in one block or in many, and with calls that name them. One more is refused.
    changed = lambda first, count: {"0x%040x" % (0xC000_0000 + i): {"balance": "0x1", "state": {}} for i in range(first, first + count)}
    calls = [{"from": "0x%040x" % (0xC000_0000 + i), "to": "0x%040x" % (0xD000_0000 + i), "value": "0x1", "gas": "0x5208"} for i in range(2000)]
    for what, plan in (
        ("one block", [{"stateOverrides": changed(0, 10_000)}]),
        ("100 blocks", [{"stateOverrides": changed(i * 100, 100)} for i in range(100)]),
        ("one block, and 2,000 calls", [{"stateOverrides": changed(0, 10_000), "calls": calls}]),
    ):
        with Timed() as time_:
            said = client.public.full("eth_simulateV1", {"blockStateCalls": plan}, "latest")
        check("eth_simulateV1 with 10,000 changed accounts in %s: %s" % (what, time_), time_.within(5) and "result" in said, str(said)[:300])
    said = client.public.full("eth_simulateV1", {"blockStateCalls": [{"stateOverrides": changed(0, 10_000)}, {"stateOverrides": changed(0, 1)}]}, "latest")
    check("one more is refused", "more than 10000" in json.dumps(said), str(said)[:300])
    one = {"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"input": long}, "latest"]}
    with Timed() as time_:
        out = json.loads(client.public.post(json.dumps([one] * 100))[1])
    check("100 of them in a batch: %s, %d say that the time is over" % (time_, sum("timed out" in it["error"]["message"] for it in out)), len(out) == 100 and time_.within(22))
    # Somebody asks for such batches and leaves. The work for him ends with the call that runs.
    body = json.dumps([one] * 100).encode()
    for _ in range(16):
        with socket.create_connection(("127.0.0.1", client.public.number)) as s:
            s.sendall(b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            time.sleep(0.05)
    begun = time.time()
    client.public("eth_chainId")
    short = time.time() - begun
    with Timed() as time_:
        client.public("eth_call", {"input": "0x"}, "latest")
    check("after 16 who asked for such batches and left: the chain ID in %.3f s, a call %s later" % (short, time_), short < 0.2 * time_.pace and time_.within(5))


def fuzz(client, seconds=10):
    dice = random.Random(1)
    first, at = client.first()
    client.public("eth_sendRawTransaction", transaction(0, value=5))
    built = client.make(first, at + 12)
    payload = built["executionPayload"]
    head = payload["blockHash"]
    sent = client.public("eth_getBlockByNumber", "latest", False)["transactions"][0]
    attributes = {"timestamp": "0x99", "prevRandao": ZERO, "suggestedFeeRecipient": TO, "parentBeaconBlockRoot": ZERO}
    attributes["withdrawals"] = [{"index": "0x0", "validatorIndex": "0x1", "address": TO, "amount": "0x5"}]
    call = {"from": ME, "to": TO, "gas": "0x5208", "value": "0x1", "input": "0x", "maxFeePerGas": "0x174876e800"}
    call |= {"accessList": [{"address": TO, "storageKeys": [ZERO]}], "chainId": hex(CHAIN), "nonce": "0x1"}
    choice = {"headBlockHash": head, "safeBlockHash": first, "finalizedBlockHash": first}
    right = [
        ("engine_newPayloadV4", [payload, [], built["root"], []]),
        ("engine_newPayloadV3", [payload, [], built["root"]]),
        ("engine_newPayloadV2", [payload]),
        ("engine_forkchoiceUpdatedV3", [choice, attributes]),
        ("engine_getPayloadV5", ["0x0000000000000001"]),
        ("engine_getBlobsV2", [[ZERO]]),
        ("engine_getPayloadBodiesByRangeV1", ["0x1", "0x2"]),
        ("engine_getPayloadBodiesByHashV1", [[head]]),
        ("engine_exchangeCapabilities", [["a"]]),
        ("eth_getBalance", [ME, "latest"]),
        ("eth_getBalance", [ME, {"blockHash": head, "requireCanonical": True}]),
        ("eth_getStorageAt", [TO, "0x0", "latest"]),
        ("eth_getProof", [ME, ["0x0"], "latest"]),
        ("eth_getBlockByNumber", ["0x1", True]),
        ("eth_getBlockByHash", [head, True]),
        ("eth_getBlockReceipts", ["0x1"]),
        ("eth_getTransactionByHash", [sent]),
        ("eth_getTransactionByBlockNumberAndIndex", ["0x1", "0x0"]),
        ("eth_getTransactionReceipt", [sent]),
        ("eth_getLogs", [{"fromBlock": "0x0", "toBlock": "latest", "address": [TO], "topics": [None, [ZERO]]}]),
        ("eth_call", [call, "latest"]),
        ("eth_estimateGas", [call, "latest"]),
        ("eth_feeHistory", ["0x5", "latest", [10, 90]]),
        ("eth_sendRawTransaction", [transaction(1)]),
        ("debug_getRawBlock", ["0x1"]),
    ]
    odd = [None, True, 0, -1, 1.5, 2**64, "", "0x", "0x0", "0x00", "0x1", "0x" + "f" * 16, "0x" + "f" * 17, "0x" + "f" * 64, ZERO]
    odd += ["0x" + "f" * 40, "latest", "pending", "safe", first, head, [], {}, [[]], "\0", "0x" + "ab" * 3000]

    def change(v):
        if isinstance(v, (dict, list)) and v and dice.random() < 0.85:
            v = copy.copy(v)
            places = list(v) if isinstance(v, dict) else range(len(v))
            place, throw = dice.choice(places), dice.random()
            if throw < 0.1:
                del v[place]
            elif throw < 0.2:
                v[place] = dice.choice(odd)
            else:
                v[place] = change(v[place])
            return v
        if isinstance(v, str) and len(v) > 3 and dice.random() < 0.7:
            i = dice.randrange(2, len(v))
            return dice.choice([v[:i] + dice.choice("0123456789abcdefg") + v[i + 1 :], v[:i] + v[i + 1 :], v[:i]])
        return dice.choice(odd)

    codes, end = {}, time.time() + seconds
    while time.time() < end:
        method, params = dice.choice(right)
        for _ in range(dice.choice([1, 1, 1, 2, 3])):
            params = change(params)
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        if dice.random() < 0.05:
            body = body[: dice.randrange(len(body))]
        status, out = (client.engine if method.startswith("engine") else client.public).post(body)
        answer = json.loads(out)
        code = answer["error"]["code"] if "error" in answer else "result"
        codes[code] = codes.get(code, 0) + 1
        if status != 200 or code == -32603 or "fault" in str(answer.get("error", "")):
            check("a changed request", False, (body[:300], out[:300]))
            return
    check("%d changed requests, answered with %s" % (sum(codes.values()), codes), True)
    client.make(client.public("eth_getBlockByNumber", "latest", False)["hash"], at + 1000)
    check("a block afterwards", True)


def busy(client):
    """Reads the last blocks while the client builds and imports a block that takes long."""
    ask = client.public
    first, at = client.first()
    # JUMPDEST, 16 x (KECCAK256 of 512 bytes, POP), and again until the gas is gone
    run = bytes.fromhex("5b" + "6102005f2050" * 16 + "5f56")
    start = b"\x61" + len(run).to_bytes(2, "big") + b"\x80\x60\x0a\x5f\x39\x5f\xf3"
    contract = "0x" + keccak(rlp([bytes.fromhex(ME[2:]), 0]))[12:].hex()
    ask("eth_sendRawTransaction", transaction(0, b"", data=start + run, gas=300_000))
    one = client.make(first, at + 12)
    head, sent = one["executionPayload"]["blockHash"], keccak(bytes.fromhex(one["executionPayload"]["transactions"][0][2:])).hex()
    for i in range(1, 4):
        ask("eth_sendRawTransaction", transaction(i, bytes.fromhex(contract[2:]), gas=2**24))
    # Two that can't get into a block, since the ones before them are missing
    waits, waits_too = with_blobs(50, 1), transaction(51, value=1)
    waiting = ask("eth_sendRawTransaction", waits_too)
    ask("eth_sendRawTransaction", waits)
    for what in (waits, waits_too):
        check("the same transaction once more is refused", "already known" in str(ask.full("eth_sendRawTransaction", what)))
    root = "0x" + "%064x" % (at + 24)
    attributes = {"timestamp": hex(at + 24), "prevRandao": root, "suggestedFeeRecipient": TO, "withdrawals": [], "parentBeaconBlockRoot": root}
    order = client.choose(head, attributes)
    built, other = {}, Port(client.engine.number, client.key)

    def get():
        built.update(client.engine("engine_getPayloadV5", order))

    def put():
        built["status"] = client.engine("engine_newPayloadV4", built["executionPayload"], [], root, built["executionRequests"])

    reads = [
        ("eth_blockNumber",), ("eth_getBlockByNumber", "latest", True), ("eth_getBlockByHash", head, False), ("eth_getBlockReceipts", "0x1"),
        ("eth_getTransactionReceipt", "0x" + sent), ("eth_getTransactionByHash", "0x" + sent), ("eth_getLogs", {"fromBlock": "0x0", "toBlock": "latest"}),
        ("eth_chainId",), ("eth_syncing",), ("eth_gasPrice",), ("eth_getTransactionByHash", waiting), ("engine_getBlobsV2", [hexed(BLOB_HASH)]),
        # These read the state after the head, or the one before it.
        ("eth_getBalance", ME, "latest"), ("eth_getBalance", ME, "0x0"), ("eth_getCode", contract, "latest"), ("eth_getStorageAt", ME, "0x0", "latest"),
        ("eth_getTransactionCount", ME, "pending"), ("eth_getProof", ME, ["0x0"], "latest"), ("eth_call", {"from": ME, "to": TO, "value": "0x1"}, "latest"),
        ("eth_estimateGas", {"from": ME, "to": TO, "value": "0x1"}),
    ]
    more = [("eth_sendRawTransaction", transaction(n, value=1)) for n in range(52, 62)]
    for what, work in (("built", get), ("imported", put)):
        thread, begun = threading.Thread(target=work), time.time()
        thread.start()
        time.sleep(0.02)
        slowest, count, all = (0, ""), 0, set()
        while thread.is_alive():
            for call in reads + ([more.pop()] if more else []):
                start = time.time()
                answer = (other if call[0].startswith("engine") else ask)(*call)
                if thread.is_alive():
                    slowest = max(slowest, (time.time() - start, call[0]))
                    all.add(call[0] if "send" in call[0] else json.dumps(call))
                    count += answer not in (None, [None])
        took = time.time() - begun
        check("a block with 50 million gas is %s in %.2f s, and %d reads meanwhile took at most %.3f s (%s)" % (what, took, count, *slowest),
              len(all) >= len(reads) and count > len(reads) and slowest[0] < max(0.05, took / 5), "too slow, or not all of them were answered")
    check("the block is right", built["status"]["status"] == "VALID" and int(built["executionPayload"]["gasUsed"], 16) == 3 * 2**24, built.get("status"))


def steady(client):
    """Asks for the state while one block follows another. Each answer has to be of one state."""
    # With data it returns two slots, the number of the block and its own balance. Without, it adds 1 to each slot.
    run = bytes.fromhex("36601557" + "5f546001015f55" + "600154600101600155" + "00" + "5b5f545f5260015460205243604052476060526080" + "5ff3")
    contract = "0x" + keccak(rlp([bytes.fromhex(ME[2:]), 0]))[12:].hex()
    head, at = client.first()
    client.public("eth_sendRawTransaction", transaction(0, b"", data=b"\x60" + bytes([len(run)]) + b"\x80\x60\x09\x5f\x39\x5f\xf3" + run, gas=300_000))
    head = client.make(head, at + 12)["executionPayload"]["blockHash"]
    is_over, wrong, asked, took = threading.Event(), [], [0] * 6, []

    def look(i):
        port, newest = Port(client.public.number), 0
        while not is_over.is_set():
            start = time.time()
            out = bytes.fromhex(port("eth_call", {"to": contract, "data": "0x01"}, "latest")[2:])
            took.append(time.time() - start)
            one, two, number, balance = [int.from_bytes(out[k:k + 32], "big") for k in range(0, 128, 32)]
            back = hex(max(1, number - 5 * i))
            then = int(port("eth_getStorageAt", contract, "0x1", back), 16)
            proof = port("eth_getProof", contract, ["0x0"], hex(number))
            asked[i] += 1
            if not one == two == balance == number - 1 >= newest or then != int(back, 16) - 1 or int(proof["storageProof"][0]["value"], 16) != one:
                wrong.append((one, two, number, balance, back, then, proof["storageProof"][0]["value"]))
            newest = number - 1

    threads = [threading.Thread(target=look, args=(i,)) for i in range(len(asked))]
    for it in threads:
        it.start()
    for i in range(1, 300):
        client.public("eth_sendRawTransaction", transaction(i, bytes.fromhex(contract[2:]), value=1))
        head = client.make(head, at + 12 + 12 * i)["executionPayload"]["blockHash"]
    is_over.set()
    for it in threads:
        it.join()
    took.sort()
    check("%d looks at the state from %d callers while 300 blocks came, a call in %.1f ms, one of 100 in %.1f ms, at most %.1f ms" % (
        sum(asked), len(asked), *[1000 * took[len(took) * k // 100 - (k == 100)] for k in (50, 99, 100)]), not wrong and min(asked) > 20, wrong[:3])
    reach(client, "300 blocks", 300 - 128, 0)


def past(client):
    """300 blocks of which only 100 have to stay, in files of 32, and those that the states need. The rest goes with its file, a moment later."""
    client.kill()
    shutil.rmtree(client.folder + "/data")
    client.more = ["--test-history", "100,130,32"]
    client.start()
    head, at = client.first()
    for i in range(300):
        client.public("eth_sendRawTransaction", transaction(i, value=1))
        head = client.make(head, at + 12 + 12 * i)["executionPayload"]["blockHash"]
    client.choose(head, finalized=head)
    until = time.time() + 20
    while time.time() < until and "result" in client.public.full("eth_getBlockByNumber", hex(159), True):
        time.sleep(0.1)
    reach(client, "300 blocks of which 100 have to stay", 300 - 128, 160, 100)

    # Pruning bodies leaves the canonical headers available to forkchoice.
    client.choose(head, safe=head, finalized=head)
    missing = "0x" + "77" * 32
    choice = {"headBlockHash": head, "safeBlockHash": head, "finalizedBlockHash": head}
    for field in ("safeBlockHash", "finalizedBlockHash"):
        reply = client.engine.full("engine_forkchoiceUpdatedV3", choice | {field: missing}, None)
        check("unknown %s after pruning" % field, reply.get("error", {}).get("code") == -38002, reply)
    for tag in ("safe", "finalized"):
        check("%s is unchanged" % tag, client.public("eth_getBlockByNumber", tag, False)["hash"] == head)

    # Start the synchronizer only after checking the standalone node's smaller state cache.
    # Without peers, this goal stays pending until we restore the known head.
    client.kill()
    client.more += ["--listen", "127.0.0.1:%d" % free_port(), "--discovery", "off"]
    client.start()
    pending = client.engine("engine_forkchoiceUpdatedV3", choice | {"headBlockHash": missing}, None)
    check("waiting for the missing head", pending["payloadStatus"]["status"] == "SYNCING", pending)
    requests = [("engine_getBlobsV2", [[]]), ("engine_getBlobsV3", [[missing]]), ("engine_getBlobsV4", [[missing], "0x" + "01" * 16])]
    for method, args in requests:
        check(method + " returns null while syncing", client.engine(method, *args) is None)
    client.choose(head, safe=head, finalized=head)
    for method, args in requests:
        check(method + " serves the pool again", client.engine(method, *args) == [None] * len(args[0]))


def reach(client, what, first_state, first_block, stay=None):
    """Whether what eth_capabilities says is so: the oldest it names is there, and nothing long before it. The client may have a few states
    more, since it keeps the last three or so and finds the 128 before each of them."""
    said = client.public("eth_capabilities")
    head = client.public("eth_getBlockByNumber", "latest", False)
    states = {"disabled": False, "oldestBlock": hex(first_state), "deleteStrategy": {"type": "window", "retentionBlocks": hex(129)}}
    blocks = {"disabled": False, "oldestBlock": hex(first_block)}
    if stay:
        blocks["deleteStrategy"] = {"type": "window", "retentionBlocks": hex(stay)}
    elif "deleteStrategy" in said["blocks"]:
        # As few as the protocol allows, 33,024 epochs
        blocks["deleteStrategy"] = {"type": "window", "retentionBlocks": hex(33024 * 32)}
    want = {"head": {"number": head["number"], "hash": head["hash"]}, "state": states, "stateproofs": states} | dict.fromkeys(("tx", "logs", "receipts", "blocks"), blocks)
    check("eth_capabilities after %s" % what, said == want, said)
    has = lambda method, *params: client.public.full(method, *params).get("result") is not None
    for n in (first_state, first_state - 10):
        there = [has("eth_getBalance", ME, hex(n)), has("eth_getProof", ME, [], hex(n)), has("eth_call", {"to": TO}, hex(n))]
        check("  the state of block %d is%s there" % (n, "" if n == first_state else "n't"), there == [n == first_state] * 3, there)
    for n in (first_block, first_block - 1):
        if n > 0:
            there = [has("eth_getBlockByNumber", hex(n), True), has("eth_getBlockReceipts", hex(n)), has("eth_getLogs", {"fromBlock": hex(n), "toBlock": hex(n)})]
            check("  block %d is%s there" % (n, "" if n == first_block else "n't"), there == [n == first_block] * 3, there)


def restart(client):
    head, at = client.first()
    first = head
    sent = []
    for turn in range(5):
        for _ in range(8):
            sent.append(client.public("eth_sendRawTransaction", transaction(len(sent), value=1)))
            at += 12
            before = head
            head = client.make(head, at)["executionPayload"]["blockHash"]
        client.choose(head, safe=before, finalized=first)
        # A block that is run but not chosen must not become the head.
        aside = client.unchosen(head, at + 12)
        client.kill()
        client.start()
        same = client.public("eth_getBlockByNumber", "latest", False)["hash"] == head
        receipts = all(client.public("eth_getTransactionReceipt", h)["status"] == "0x1" for h in sent)
        money = int(client.public("eth_getBalance", TO, "latest"), 16) == len(sent)
        check("block %d after a kill" % len(sent), same and receipts and money)
        marks = [client.public("eth_getBlockByNumber", tag, False)["hash"] for tag in ("safe", "finalized")]
        check("its safe and its finalized block", marks == [before, first], marks)
        check("the block that wasn't chosen is still known", client.public("eth_getBlockByHash", aside, False) is not None)

    # As after a loss of power that has cost the store its last blocks: the choices that came with them are gone too
    state = client.folder + "/data/state"
    client.kill()
    shutil.copytree(state, client.folder + "/older")
    client.start()
    older = head
    for i in range(3):
        head = client.build(head, at + 12 * (i + 1))["executionPayload"]["blockHash"]
        client.choose(head, safe=older, finalized=before)
    client.kill()
    shutil.rmtree(state)
    shutil.move(client.folder + "/older", state)
    client.start()
    marks = [client.public("eth_getBlockByNumber", tag, False)["hash"] for tag in ("safe", "finalized")]
    check("the safe and the finalized block after a loss of three blocks", marks == [before, first], marks)
    head = client.public("eth_getBlockByNumber", "latest", False)["hash"]
    check("the head after that", head == older, head)
    later = client.make(head, at + 60)["executionPayload"]
    receipts = all(client.public("eth_getTransactionReceipt", h)["status"] == "0x1" for h in sent)
    check("the client goes on after that", receipts and client.public("eth_blockNumber") == later["blockNumber"])


def codes(client):
    """Codes that are nodes of a trie as well: the shortest leaf there is, and the storage of another account. A client that keeps
    both under their hashes can lose one of them."""
    short = bytes.fromhex("c22001")
    leaf = rlp([b"\x20" + keccak(b"\0" * 32), 1])
    a, b, c, reader = (bytes([n]) * 20 for n in (0xA1, 0xB1, 0xC1, 0xD1))
    # Puts the first 32 bytes of the code of `a` into slot 0, and those of `b` into slot 1
    run = b"\x60\x20\x5f\x5f\x73%s\x3c\x5f\x51\x5f\x55\x60\x20\x5f\x5f\x73%s\x3c\x5f\x51\x60\x01\x55" % (a, b)
    genesis = json.load(open(GENESIS))
    one = {"0x" + "00" * 32: "0x" + "00" * 31 + "01"}
    genesis["alloc"] |= {
        a.hex(): {"balance": "0x1", "nonce": "0x1", "code": hexed(short), "storage": one},
        b.hex(): {"balance": "0x1", "nonce": "0x1", "code": hexed(leaf)},
        c.hex(): {"balance": "0x1", "nonce": "0x1", "code": hexed(run), "storage": one},
        reader.hex(): {"balance": "0x1", "nonce": "0x1", "code": hexed(run)},
    }
    file = client.folder + "/genesis.json"
    with open(file, "w") as f:
        json.dump(genesis, f)
    os.mkdir(client.folder + "/codes")
    client = Client(client.program, client.folder + "/codes", file)
    try:
        ask = client.public
        proof = ask("eth_getProof", hexed(b), [], "latest")
        root = ask("eth_getProof", hexed(c), [], "latest")["storageHash"]
        check("a code that is another account's storage", proof["codeHash"] == root, (proof["codeHash"], root))
        head, at = client.first()
        for turn in range(3):
            what = "from the start" if turn == 0 else "after a kill"
            seen = [ask("eth_getCode", hexed(x), "latest") for x in (a, b)] + [ask("eth_getStorageAt", hexed(x), "0x0", "latest")[-1] for x in (a, c)]
            check("codes that are nodes, " + what, seen == [hexed(short), hexed(leaf), "1", "1"], seen)
            sent = [ask("eth_sendRawTransaction", transaction(3 * turn + i, to)) for i, to in enumerate((a, b, reader))]
            at += 12
            head = client.make(head, at)["executionPayload"]["blockHash"]
            receipts = [ask("eth_getTransactionReceipt", x) for x in sent]
            # The first byte of both is no instruction, so a call takes all of the gas.
            check("a block that calls them, " + what, [x["status"] for x in receipts] == ["0x0", "0x0", "0x1"] and int(receipts[0]["gasUsed"], 16) == 100_000)
            seen = [ask("eth_getStorageAt", hexed(reader), n, "latest") for n in ("0x0", "0x1")]
            check("and copies them, " + what, seen == [hexed((x + b"\0" * 32)[:32]) for x in (short, leaf)], seen)
            client.kill()
            client.start()
            ask = client.public
        client.kill()
        examine = [client.program, "--genesis", file, "--folder", client.folder + "/data", "--jwt-secret", client.folder + "/jwt.hex", "--examine", "on"]
        out = subprocess.run(examine, stderr=subprocess.STDOUT, stdout=subprocess.PIPE, text=True)
        check("all of the state is right", out.returncode == 0, out.stdout)
        client.start()
    finally:
        client.kill()


def signers(client):
    """Things that differ only in who has signed them. The client keeps signers, and with one of another signature somebody would pay for
    what somebody else has sent."""
    place = importlib.util.spec_from_file_location("random_chains", os.path.join(os.path.dirname(os.path.abspath(__file__)), "random-chains.py"))
    chains = importlib.util.module_from_spec(place)
    place.loader.exec_module(chains)
    ask = client.public
    address_of = lambda key: hexed(keccak(b"".join(x.to_bytes(32, "big") for x in times(key)))[12:])
    head, at = client.first()
    keys = (2, 3, 4)
    for i, key in enumerate(keys):
        ask("eth_sendRawTransaction", transaction(i, bytes.fromhex(address_of(key)[2:]), value=10**18))
    built = [client.make(head, at + 12)]
    hash_of = lambda i: built[i]["executionPayload"]["blockHash"]
    sent = [ask("eth_sendRawTransaction", transaction(0, value=5, key=key)) for key in keys]
    built.append(client.make(hash_of(0), at + 24))
    seen = [ask("eth_getTransactionReceipt", hash)["from"] for hash in sent]
    check("three transactions with the same fields", seen == [address_of(key) for key in keys], seen)
    seen = [ask("eth_getTransactionCount", address_of(key), "latest") for key in keys] + [ask("eth_getBalance", TO, "latest")]
    check("each of the three has paid once", seen == ["0x1", "0x1", "0x1", "0xf"], seen)
    code = b"\xcc" * 20
    ask("eth_sendRawTransaction", delegating(3, [[CHAIN, code, 1] + sign(key, keccak(b"\x05" + rlp([CHAIN, code, 1]))) for key in keys]))
    built.append(client.make(hash_of(1), at + 36))
    seen = [ask("eth_getCode", address_of(key), "latest") for key in (1, *keys)]
    check("three authorizations with the same fields", seen == ["0x"] + [hexed(b"\xef\x01\0" + code)] * 3, seen)
    # The same blocks for a client that has none of the signers, and then again
    os.mkdir(client.folder + "/other")
    other = Client(client.program, client.folder + "/other")
    try:
        for turn in range(2):
            for one in built:
                status = other.engine("engine_newPayloadV4", one["executionPayload"], one["hashes"], one["root"], one["executionRequests"])
                check("a block for another client", status["status"] == "VALID", status)
        # The same transaction with the signature of somebody who has nothing. All that the block says of it was right for another sender.
        call = [dict(built[1]["executionPayload"]), [], built[1]["root"], []]
        check("the hash of a payload", chains.hash_of(call) == hash_of(1))
        call[0]["transactions"] = call[0]["transactions"][:2] + [transaction(0, value=5, key=9)]
        call[0]["blockHash"] = chains.hash_of(call)
        for which in (client, other):
            status = which.engine("engine_newPayloadV4", *call)
            check("a block with the signature of a stranger", (status["status"], status["validationError"]) == ("INVALID", "BadBlock.Transaction { why: Refusal.TooPoor }"), status)
    finally:
        other.kill()


def children(pid):
    """The processes that this one has started"""
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def faults(client):
    """Requests hit faults on purpose. That may only end the process of the public port."""
    check("nobody can ask for a fault without the setting", client.public.full("test_fault", "0x0")["error"]["code"] == -32601)
    client.kill()
    client.more = ["--test-faults", "on"]
    client.start()
    heard, client.is_quiet = client.said, False
    parent, at = client.first()

    # A connection that has broken is of no use anymore, so each request gets a new one.
    public = lambda: Port(client.public.number)

    def answers(method, *params):
        """Asks until the port is open again. Gives the answer, and for how long it was closed."""
        begun = time.time()
        while True:
            try:
                return public()(method, *params), time.time() - begun
            except (OSError, http.client.HTTPException):
                assert time.time() < begun + 20, "the public port stays closed"
                time.sleep(0.002)

    def ends(kind):
        try:
            return "the answer is %s" % public().full("test_fault", kind)
        except (OSError, http.client.HTTPException):
            return ""

    open_files = "/proc/%d/fd" % client.process.pid
    count_files = lambda: len(os.listdir(open_files)) if os.path.isdir(open_files) else 0
    for what, kind in (("an index that is too high", "0x0"), ("a call without an end", "0x1")):
        before = children(client.process.pid)
        seen = ends(kind)
        head = client.engine("eth_getBlockByNumber", "latest", False)["hash"]
        check("%s gets no answer, and the engine port goes on" % what, not seen and head == parent and client.process.poll() is None, seen or head)
        block, took = answers("eth_getBlockByNumber", "latest", False)
        check("the public port is open again after that, with another process", block["hash"] == parent and children(client.process.pid) != before, before)
        print("        it was closed for %d ms" % (took * 1000))
    # Ten in a row while blocks come, and somebody else asks all the time
    files, stop, asked, slowest, waits = count_files(), threading.Event(), [0, 0], 0, []

    def ask():
        while not stop.is_set():
            try:
                public()("eth_call", {"to": "0x" + "11" * 20, "data": "0x"}, "latest")
                asked[0] += 1
            except (OSError, http.client.HTTPException):
                asked[1] += 1
                time.sleep(0.002)

    others = [threading.Thread(target=ask) for _ in range(4)]
    for it in others:
        it.start()
    until = time.time() + 6
    while time.time() < until:
        ends("0x0")
        for _ in range(3):
            at += 12
            begun = time.time()
            parent = client.make(parent, at)["executionPayload"]["blockHash"]
            waits.append(time.time() - begun)
        answers("eth_blockNumber")
    stop.set()
    for it in others:
        it.join()
    check("every block is valid while such requests come again and again", client.process.poll() is None and len(waits) > 20, len(waits))
    print("        %d blocks, the slowest took %d ms. %d answers to others, %d without one" % (len(waits), max(waits) * 1000, *asked))
    check("the public port shows the last of them", answers("eth_getBlockByNumber", "latest", False)[0]["hash"] == parent)
    check("the client has no more open files than before", count_files() <= files + 4, (files, count_files()))
    for child in children(client.process.pid):
        os.kill(child, signal.SIGKILL)
    check("it comes back after SIGKILL", answers("eth_getBlockByNumber", "latest", False)[0]["hash"] == parent)
    check("the client has told of each end", sum("public port has ended" in x for x in heard) >= 5, heard[-3:])
    client.kill()

    def is_closed():
        try:
            socket.create_connection(("127.0.0.1", client.public.number), timeout=1).close()
            return False
        except OSError:
            return True

    # Its first thread can be gone while others still end, and the system closes the port only after the last one.
    until = time.time() + 5
    while not (closed := is_closed()) and time.time() < until:
        time.sleep(0.01)
    check("without the client, its other process ends too", closed)
    client.start()
    check("after that the chain is whole", client.public("eth_getBlockByNumber", "latest", False)["hash"] == parent)
    # The client hears a moment later than callers that the port is open.
    until = time.time() + 5
    while (doors := [x for x in os.listdir(client.folder + "/data") if "sock" in x]) and time.time() < until:
        time.sleep(0.01)
    check("the door between the two processes leaves no file", not doors, doors)
    # What isn't held: the engine port is in the client itself.
    try:
        client.engine.full("test_fault", "0x0")
    except (OSError, http.client.HTTPException):
        pass
    check("a fault at the engine port ends the client", client.process.wait(timeout=5) == 101)
    client.start()
    check("and also after that the chain is whole", client.public("eth_getBlockByNumber", "latest", False)["hash"] == parent)


# A contract that logs what it is called with: the first word as a topic, all of it as data
TELLER = bytes.fromhex("36600060003760003536" + "6000a100")
CREATE_TELLER = bytes([0x60, len(TELLER), 0x60, 12, 0x60, 0, 0x39, 0x60, len(TELLER), 0x60, 0, 0xF3]) + TELLER


def told_by(client, path, block_logs):
    """What filters should say of a way: -hash for a block that goes and +hash for one that comes"""
    out = []
    for step in path:
        out += [dict(it, removed=step[0] == "-") for it in block_logs[step[1:]]]
    return out


def filters(client):
    ask = client.public
    first, at = client.first()
    no_filter = lambda method, id: ask.full(method, id).get("error", {}).get("message") == "filter not found"
    ask("eth_sendRawTransaction", transaction(0, b"", data=CREATE_TELLER, gas=300_000))
    one = client.make(first, at + 12)["executionPayload"]
    teller = ask("eth_getTransactionReceipt", ask("eth_getBlockByNumber", "0x1", False)["transactions"][0])["contractAddress"]
    word = lambda n: "0x%064x" % n
    call = lambda nonce, topic: transaction(nonce, bytes.fromhex(teller[2:]), data=bytes.fromhex(word(topic)[2:]))
    changes = lambda id: ask("eth_getFilterChanges", id)

    def settled(id, count=1):
        """What is new for a filter. The process of the public port hears of a new head a moment after the consensus client's call has ended."""
        out, until = [], time.time() + 5
        while len(out) < count and time.time() < until:
            out += changes(id)
            time.sleep(0.002)
        return out + changes(id)

    blocks_, waiting, whole = ask("eth_newBlockFilter"), ask("eth_newPendingTransactionFilter"), ask("eth_newPendingTransactionFilter", True)
    all_logs, sevens = ask("eth_newFilter", {}), ask("eth_newFilter", {"address": teller, "topics": [[word(7), word(8)]]})
    late, elsewhere = ask("eth_newFilter", {"fromBlock": "0x3"}), ask("eth_newFilter", {"address": "0x" + "11" * 20})
    check("nothing is new at first", all(changes(id) == [] for id in (blocks_, waiting, whole, all_logs, sevens)))
    check("no two filters have the same name", len({blocks_, waiting, whole, all_logs, sevens, late, elsewhere}) == 7)
    hashes = [ask("eth_sendRawTransaction", call(1, 7)), ask("eth_sendRawTransaction", call(3, 9))]
    check("a transaction is new once its account has all before it", settled(waiting) == hashes[:1] and changes(waiting) == [])
    hashes.insert(1, ask("eth_sendRawTransaction", call(2, 8)))
    seen = settled(waiting, 2)
    check("and then all behind it are", seen == hashes[1:], (seen, hashes))
    seen = settled(whole, 3)
    check("whole transactions", [it["hash"] for it in seen] == hashes and seen[0]["input"] == word(7) and seen[0]["blockHash"] is None, seen)
    two = client.make(one["blockHash"], at + 24)["executionPayload"]
    check("a new block", settled(blocks_) == [two["blockHash"]] and changes(blocks_) == [])
    of = {two["blockHash"]: ask("eth_getLogs", {"blockHash": two["blockHash"]})}
    seen = settled(all_logs, 3)
    check("its logs", seen == of[two["blockHash"]] and [it["topics"][0] for it in seen] == [word(7), word(8), word(9)], seen)
    check("those with certain topics", settled(sevens, 2) == seen[:2])
    check("those from block 3 on, and those of another address", changes(late) == [] and changes(elsewhere) == [])
    # Another branch of two blocks from block 1, where the same transactions are in the first of them, and a new one is in the second
    other = client.build(one["blockHash"], at + 25)["executionPayload"]
    client.choose(other["blockHash"])
    of[other["blockHash"]] = ask("eth_getLogs", {"blockHash": other["blockHash"]})
    seen = settled(all_logs, 6)
    wanted = told_by(client, ["-" + two["blockHash"], "+" + other["blockHash"]], of)
    check("a branch goes and another one comes", seen == wanted and len(seen) == 6, (seen, wanted))
    ask("eth_sendRawTransaction", call(4, 7))
    third = client.make(other["blockHash"], at + 36)["executionPayload"]
    of[third["blockHash"]] = ask("eth_getLogs", {"blockHash": third["blockHash"]})
    check("block 3 on the new branch", settled(late) == of[third["blockHash"]] and settled(all_logs) == of[third["blockHash"]])
    client.choose(two["blockHash"])
    seen = settled(all_logs, 7)
    check("back again, over two blocks", seen == told_by(client, ["-" + other["blockHash"], "-" + third["blockHash"], "+" + two["blockHash"]], of), seen)
    seen = settled(blocks_, 4)
    check("the blocks that came on all ways", seen == [other["blockHash"], third["blockHash"], two["blockHash"]], seen)
    changes(waiting)
    client.choose(one["blockHash"])
    seen = settled(all_logs, 3)
    check("the head goes back", seen == told_by(client, ["-" + two["blockHash"]], of), seen)
    seen = settled(waiting, 3)
    check("transactions whose block has gone wait again, and are told again", sorted(seen[:3]) == sorted(hashes), (seen, hashes))
    client.choose(third["blockHash"])
    # What a filter is about, from the past
    check("all logs of a filter from block 3 on", ask("eth_getFilterLogs", late) == of[third["blockHash"]])
    check("and of one without numbers, which is about the newest block", ask("eth_getFilterLogs", all_logs) == of[third["blockHash"]])
    check("a block filter has no logs", no_filter("eth_getFilterLogs", blocks_))
    check("a filter goes once", ask("eth_uninstallFilter", late) is True and ask("eth_uninstallFilter", late) is False and no_filter("eth_getFilterChanges", late))
    check("one that was never there", no_filter("eth_getFilterChanges", "0x1") and no_filter("eth_getFilterLogs", "0x1"))
    for bad in ({"fromBlock": "0x5", "toBlock": "0x4"}, {"fromBlock": "latest", "toBlock": "0x4"}, {"fromBlock": "pending"}, {"address": "0x1"}, {"topics": [[]] * 5}, 5):
        check("a wrong filter: %s" % bad, ask.full("eth_newFilter", bad)["error"]["code"] == -32602)
    # Two who ask for the same filter at once: each piece of news goes to one of them.
    mine, got, parent = ask("eth_newBlockFilter"), [], third["blockHash"]
    stop = threading.Event()

    def poll():
        own = Port(client.public.number)
        while not stop.is_set():
            got.extend(own("eth_getFilterChanges", mine))

    pollers, made = [threading.Thread(target=poll) for _ in range(8)], []
    for it in pollers:
        it.start()
    for i in range(30):
        parent = client.make(parent, at + 48 + 12 * i)["executionPayload"]["blockHash"]
        made.append(parent)
    time.sleep(0.3)
    stop.set()
    for it in pollers:
        it.join()
    check("eight who ask for one filter get each block once", sorted(got) == sorted(made), (len(got), len(made)))
    # A crowd of filters
    ask("eth_getFilterChanges", blocks_)
    time.sleep(0.01)
    many = [ask("eth_newBlockFilter") for _ in range(1023)]
    check("1,024 filters have room, and then the one goes that waits longest", not no_filter("eth_getFilterChanges", blocks_) and no_filter("eth_getFilterChanges", sevens))
    big = {"address": ["0x%040x" % i for i in range(1000)], "topics": [[word(i) for i in range(1000)]] * 4}
    begun = time.time()
    names = [ask("eth_newFilter", big) for _ in range(40)]
    alive = [not no_filter("eth_getFilterChanges", it) for it in names]
    check("of large filters only so many", alive == [False] * 20 + [True] * 20 and time.time() - begun < 10, (sum(alive), time.time() - begun))
    begun = time.time()
    parent = client.make(parent, at + 10_000)["executionPayload"]["blockHash"]
    check("a block doesn't wait for them", time.time() - begun < 1, time.time() - begun)
    check("the engine port has no filters", client.engine.full("eth_newBlockFilter")["error"]["code"] == -32601)
    survivor = ask("eth_newBlockFilter")
    client.kill()
    client.start()
    check("after a restart no filter is there", client.public.full("eth_getFilterChanges", survivor)["error"]["message"] == "filter not found")

def sockets(client):
    """The port for WebSockets: subscriptions over branches, callers who don't read, and callers who send nonsense."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from websocket import Refused, Socket, frame

    client.kill()
    number = free_port()
    client.more = ["--ws-port", str(number), "--ws-origins", "http://localhost,https://dapp.org", "--test-faults", "on"]
    client.start()
    ask = client.public
    first, at = client.first()

    def refused(**more):
        try:
            Socket(number, **more).close()
            return "it is open"
        except Refused as why:
            return str(why).split(" ")[1]
        except OSError:
            return "closed"

    until = time.time() + 10
    while refused() != "it is open" and time.time() < until:
        time.sleep(0.02)
    check("pages of other origins stay outside", [refused(origin=x) for x in ("http://evil.com", "null", "https://localhost", "http://dapp.org")] == ["403"] * 4)
    check("those that are named, and programs, don't", [refused(origin=x) for x in ("http://localhost:3000", "https://dapp.org", None)] == ["it is open"] * 3)
    check("another host", refused(host="evil.com") == "403")
    twice = ["Host: localhost", "Origin: https://evil.example", "Origin: http://localhost", "Sec-WebSocket-Key: " + "A" * 22 + "==", "Sec-WebSocket-Version: 13", "Content-Length: 0"]
    seen = [refused(origin="http://localhost", extra=[it] + ["Content-Length: 0"] * (it[:7] == "Content")) for it in twice]
    check("a handshake with a line twice", seen == ["400"] * len(twice), seen)
    plain = [raw(number, b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n"), raw(number, b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}")]
    check("requests without a WebSocket", plain == [400, 405], plain)
    ws = Socket(number)
    check("usual questions", ws("eth_blockNumber") == "0x0" and ws("eth_getBlockByNumber", "0x0", True)["hash"] == first and ws.full("eth_nothing")["error"]["code"] == -32601)
    ws.send([{"jsonrpc": "2.0", "id": i, "method": "eth_chainId", "params": []} for i in range(3)])
    check("a batch", [it["id"] for it in ws.message()] == [0, 1, 2])
    ws.sock.sendall(frame(b"{nonsense"))
    check("no JSON", ws.message()["error"]["code"] == -32700)
    check("HTTP has no subscriptions", ask.full("eth_subscribe", "newHeads")["error"]["code"] == -32601)
    wrong = [ws.full("eth_subscribe", *x)["error"]["code"] for x in (["nothing"], [], ["logs", {"address": "0x1"}], ["newHeads", 1, 2], ["logs", {"fromBlock": "0x5", "toBlock": "0x4"}])]
    check("wrong subscriptions", wrong == [-32601, -32602, -32602, -32602, -32602], wrong)

    ask("eth_sendRawTransaction", transaction(0, b"", data=CREATE_TELLER, gas=300_000))
    one = client.make(first, at + 12)["executionPayload"]
    teller = ask("eth_getTransactionReceipt", ask("eth_getBlockByNumber", "0x1", False)["transactions"][0])["contractAddress"]
    word = lambda n: "0x%064x" % n
    call = lambda nonce, topic: transaction(nonce, bytes.fromhex(teller[2:]), data=bytes.fromhex(word(topic)[2:]))
    time.sleep(0.2)
    names = [ws("eth_subscribe", *x) for x in (["newHeads"], ["logs", {"address": teller}], ["logs", {"topics": [word(8)]}], ["newPendingTransactions"], ["newPendingTransactions", True], ["transactionReceipts"])]
    heads, logs, eights, hashes, whole, receipts = names
    check("no two subscriptions have the same name", len(set(names)) == 6)

    def news(count):
        out = {name: [] for name in names}
        for name, it in ws.settled(count):
            out[name].append(it)
        return out

    sent = [ask("eth_sendRawTransaction", call(1, 7)), ask("eth_sendRawTransaction", call(2, 8))]
    seen = news(4)
    check("new transactions, by hash and whole", seen[hashes] == sent and [it["hash"] for it in seen[whole]] == sent and seen[heads] == [], seen)
    begun = time.time()
    two = client.make(one["blockHash"], at + 24)["executionPayload"]
    seen = news(5)
    of = {two["blockHash"]: ask("eth_getLogs", {"blockHash": two["blockHash"]})}
    header = ask("eth_getBlockByHash", two["blockHash"], False)
    for name in ("transactions", "uncles", "withdrawals", "size"):
        header.pop(name)
    shown = seen[heads][0]
    check("a new head, as its block has it", len(seen[heads]) == 1 and {k: v for k, v in shown.items() if k in header} == header, shown)
    check("its logs, and those with one topic", seen[logs] == of[two["blockHash"]] and seen[eights] == seen[logs][1:] and len(seen[logs]) == 2, seen[logs])
    check("its receipts", seen[receipts] == [ask("eth_getBlockReceipts", two["blockHash"])])
    other = client.build(one["blockHash"], at + 25)["executionPayload"]
    third = client.build(other["blockHash"], at + 36)["executionPayload"]
    client.choose(third["blockHash"])
    of[other["blockHash"]] = ask("eth_getLogs", {"blockHash": other["blockHash"]})
    seen = news(13)
    check("another branch: all its heads, the logs that go and come, and the transactions that waited again meanwhile", [it["hash"] for it in seen[heads]] == [other["blockHash"], third["blockHash"]]
          and seen[logs] == told_by(client, ["-" + two["blockHash"], "+" + other["blockHash"]], of) and seen[hashes] == sent,
          [[it["hash"][:8] for it in seen[heads]], [(it["blockHash"][:8], it["removed"]) for it in seen[logs]], seen[hashes], other["blockHash"][:8], third["blockHash"][:8]])
    check("a subscription ends once", ws("eth_unsubscribe", logs) is True and ws.full("eth_unsubscribe", logs)["error"]["message"] == "subscription not found")
    stranger = Socket(number)
    check("nobody else can end one", "error" in stranger.full("eth_unsubscribe", heads))
    parent = client.make(third["blockHash"], at + 48)["executionPayload"]["blockHash"]
    seen = news(2)
    check("after that nothing comes for it", seen[logs] == [] and len(seen[heads]) == 1, seen)
    # Frames
    for what, data, code in (
        ("a frame without a mask", frame(b"{}", masked=False), 1002),
        ("a frame that promises 2^62 bytes", b"\x81\xff" + (1 << 62).to_bytes(8, "big"), 1009),
        ("a message of many frames that gets too long", frame(b"[" * 3_000_000, last=False) + frame(b"[" * 3_000_000, 0), 1009),
        ("a frame that goes on with nothing", frame(b"{}", 0), 1002),
        ("a text that isn't UTF-8", frame(b"\xff\xfe"), 1002),
        ("an unknown kind", frame(b"", 3), 1002),
    ):
        it = Socket(number)
        try:
            it.sock.sendall(data)
            seen = it.message(), it.closed
        except (ConnectionError, OSError) as why:
            seen = repr(why)
        check(what, seen[0] is None and seen[1] and seen[1][0] == code, seen)
        it.close()
    it = Socket(number)
    data = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "eth_chainId", "params": []}).encode()
    for i, byte in enumerate(data):
        for piece in frame(bytes([byte]), 0 if i else 1, i + 1 == len(data)):
            it.sock.sendall(bytes([piece]))
        if i % 10 == 0:
            it.sock.sendall(frame(b"x", 9))
    check("a message in frames of one byte, which come byte by byte, with pings between them", it.message()["result"] == hex(CHAIN))
    it.sock.sendall(frame((1000).to_bytes(2, "big"), 8))
    check("goodbye", it.message() is None and it.closed[0] == 1000)
    # One who only sends pings and never reads
    flood = Socket(number, small=4096)
    flood.sock.settimeout(1)
    try:
        for _ in range(200):
            flood.sock.sendall(frame(b"y" * 125, 9) * 1000)
    except OSError:
        pass
    begun = time.time()
    check("a flood of pings holds up nobody", ws("eth_blockNumber") and time.time() - begun < 1)
    # Readers that never read, beside others who do. The first one would be one of them.
    ws.close()
    ws = Socket(number)
    lazy = []
    for _ in range(20):
        it = Socket(number, small=4096)
        for kind in (["newHeads"], ["logs", {"address": teller}], ["transactionReceipts"], ["newPendingTransactions", True]) * 8:
            it("eth_subscribe", *kind)
        lazy.append(it)
    busy = [Socket(number) for _ in range(40)]
    for it in busy:
        it.heads = it("eth_subscribe", "newHeads")
        it.logs = it("eth_subscribe", "logs", {"address": teller})
    before, made, waits, nonce, late = memory_of(client), [], [], 3, {}

    def read(it):
        got = it.settled(440, 300, 0.01)
        late[it] = [x["hash"] for name, x in got if name == it.heads] == made, sum(name == it.logs for name, _ in got)

    readers = [threading.Thread(target=read, args=(it,)) for it in busy]
    for it in readers:
        it.start()
    begun_lazy = time.time()
    for i in range(40):
        for _ in range(10):
            ask("eth_sendRawTransaction", transaction(nonce, bytes.fromhex(teller[2:]), data=bytes(20_000), gas=2_000_000))
            nonce += 1
        built = client.build(parent, at + 60 + 12 * i)
        parent = built["executionPayload"]["blockHash"]
        begun = time.time()
        client.choose(parent)
        waits.append(time.time() - begun)
        made.append(parent)
        assert len(built["executionPayload"]["transactions"]) == 10
        ws("eth_chainId")  # Who says nothing for 90 s has to go, and on a busy machine this takes longer.
    for it in readers:
        it.join()
    ws("eth_chainId")
    late = list(late.values())
    after = memory_of(client)
    check("forty who read get all of 40 blocks and 400 logs beside twenty who never do", all(x == (True, 400) for x in late), late[:3])
    print("        choosing a head took %d ms at most, and memory went from %d to %d MB" % (max(waits) * 1000, before, after))
    check("those who never read take little memory", after - before < 400, (before, after))
    # The places. Those who take nothing for 30 s lose theirs.
    time.sleep(max(0, begun_lazy + 40 - time.time()))
    # The others have only listened, and who says nothing for 90 s has to go as well.
    check("those who read are still there", all(it("eth_chainId") == hex(CHAIN) for it in busy))
    # These two may be gone already or not, so they go now.
    flood.close()
    stranger.close()
    time.sleep(0.6)
    more = []
    try:
        for _ in range(200):
            more.append(Socket(number, timeout=5))
    except (Refused, OSError):
        pass
    check("there are 96 places, and who never reads loses his", len(more) + len(busy) + 1 == 96, len(more))
    check("and HTTP has its own", ask("eth_blockNumber") == hex(4 + 40))
    for it in [*more, *lazy, *busy]:
        it.close()
    time.sleep(0.6)
    check("they are free again", refused() == "it is open")
    # Thousands who come and go, some in the middle of a question
    begun = time.time()
    for i in range(3000):
        it = socket.create_connection(("127.0.0.1", number), timeout=5)
        try:
            if i % 3:
                it.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgr"[: i % 40])
        except OSError:
            pass  # All places were taken.
        it.close()
    for _ in range(300):
        try:
            it = Socket(number, timeout=5)
            it.send({"jsonrpc": "2.0", "id": 1, "method": "debug_traceBlockByNumber", "params": [hex(30)]})
            it.close()
        except (Refused, OSError):
            pass
    check("thousands who come and go", ws("eth_blockNumber") == hex(44), time.time() - begun)
    room = 0
    until = time.time() + 5
    while room != 95 and time.time() < until:
        more = []
        try:
            while True:
                more.append(Socket(number, timeout=5))
        except (Refused, OSError):
            room = len(more)
        for it in more:
            it.close()
        time.sleep(0.3)
    check("and leave no place taken", room == 95, room)
    # The answers of one caller come in their order, and one at a time
    for i in range(100):
        ws.send({"jsonrpc": "2.0", "id": 1000 + i, "method": "eth_getBlockByNumber", "params": [hex(1 + i % 40), True]})
    seen = []
    while len(seen) < 100:
        it = ws.message()
        seen += [it["id"]] if "id" in it else []
    check("a hundred questions at once get their answers in order", seen == list(range(1000, 1100)))
    # A fault
    client.is_quiet = False
    ws.send({"jsonrpc": "2.0", "id": 1, "method": "test_fault", "params": ["0x0"]})
    try:
        while ws.message():
            pass
        ended = ws.closed is None
    except (ConnectionError, OSError):
        ended = True
    until = time.time() + 10
    while refused() != "it is open" and time.time() < until:
        time.sleep(0.01)
    check("after a fault the port is open again, and the client went on", ended and client.process.poll() is None and refused() == "it is open")
    client.kill()


def memory_of(client):
    """What the client and its other process have in memory, in MB, or 0 where the system doesn't say"""
    total = 0
    for pid in (client.process.pid, *children(client.process.pid)):
        try:
            total += int(re.search(r"VmRSS:\s+(\d+)", open("/proc/%d/status" % pid).read())[1]) // 1024
        except OSError:
            pass
    return total


def numbers(client):
    """The page for Prometheus says what has happened, in the format that it reads."""
    client.kill()
    number = free_port()
    client.more = ["--metrics-port", str(number), "--test-faults", "on"]
    client.start()
    # What a Prometheus takes: a name, labels, and a number
    line = re.compile(r'ethblood_([a-z_]+)(\{[a-z]+="[^"\\\n]*"\})? ([0-9]+(\.[0-9]+)?)')

    def page():
        with urllib.request.urlopen("http://127.0.0.1:%d/metrics" % number, timeout=10) as answer:
            kind, text = answer.headers["Content-Type"], answer.read().decode()
        out, about = {}, {}
        for it in text.splitlines():
            if it.startswith("# "):
                _, what, name, rest = it.split(" ", 3)
                assert (name, what) not in about, it
                about[name, what] = rest
                continue
            found = line.fullmatch(it)
            assert found, it
            family = re.sub(r"_(bucket|sum|count)$", "", found[1]) if "block_seconds_" in it else found[1]
            assert ("ethblood_" + family, "TYPE") in about and ("ethblood_" + family, "HELP") in about, it
            assert found[1] + (found[2] or "") not in out, it
            out[found[1] + (found[2] or "")] = float(found[3])
        assert text.endswith("\n") and kind == "text/plain; version=0.0.4; charset=utf-8", kind
        return out

    until = time.time() + 10
    while raw(number, b"GET /metrics HTTP/1.1\r\nHost: localhost\r\n\r\n") != 200 and time.time() < until:
        time.sleep(0.02)
    ask = client.public
    first, at = client.first()
    seen = page()
    check("nothing has happened yet", [seen[k] for k in ("head_block", "peers", "block_seconds_count", "invalid_blocks_total", "branch_changes_total", "public_ends_total", "public_up", 'pool_transactions{state="pending"}')] == [0, 0, 0, 0, 0, 0, 1, 0], seen)
    for i in (0, 1, 3):
        ask("eth_sendRawTransaction", transaction(i, value=5))
    seen = page()
    check("what waits", (seen['pool_transactions{state="pending"}'], seen['pool_transactions{state="queued"}'], seen["pool_blob_transactions"]) == (2, 1, 0) and 300 < seen["pool_bytes"] < 400, seen)
    one = client.make(first, at + 12)["executionPayload"]
    other = client.build(first, at + 13)["executionPayload"]
    seen = page()
    check("the head is back at the first block, which counts as a change", seen["head_block"] == 0 and seen["branch_changes_total"] == 1, seen)
    client.choose(one["blockHash"])
    seen = page()
    check("two blocks", seen["block_seconds_count"] == 2 == seen['block_seconds_bucket{le="+Inf"}'] and 0 < seen["last_block_seconds"] < seen["block_seconds_sum"] < 5, seen)
    check("the head", (seen["head_block"], seen["head_timestamp_seconds"], seen["head_gas_used"], seen["head_gas_limit"]) == (1, at + 12, int(one["gasUsed"], 16), int(one["gasLimit"], 16)), seen)
    steps = [v for k, v in seen.items() if k.startswith("block_seconds_bucket")]
    check("each step has those before it", len(steps) == 12 and steps == sorted(steps), steps)
    client.choose(other["blockHash"])
    client.choose(other["blockHash"], safe=other["blockHash"], finalized=other["blockHash"])
    seen = page()
    check("another branch, which is final now", (seen["branch_changes_total"], seen["safe_block"], seen["finalized_block"]) == (2, 1, 1), seen)
    # A block that is wrong only in what comes out of it, and one without its parent
    good = client.build(other["blockHash"], at + 25)
    block = client.engine("eth_getBlockByHash", good["executionPayload"]["blockHash"], False)
    block["stateRoot"] = "0x" + "12" * 32
    bad = good["executionPayload"] | {"stateRoot": block["stateRoot"], "blockHash": header_hash(block)}
    said = client.engine("engine_newPayloadV4", bad, [], good["root"], good["executionRequests"])["status"]
    block["parentHash"] = "0x" + "34" * 32
    lost = bad | {"parentHash": block["parentHash"], "blockHash": header_hash(block)}
    also = client.engine("engine_newPayloadV4", lost, [], good["root"], good["executionRequests"])["status"]
    seen = page()
    check("an invalid block, and one that couldn't be checked", (said, also, seen["invalid_blocks_total"], seen["unchecked_blocks_total"], seen["block_seconds_count"]) == ("INVALID", "SYNCING", 1, 1, 3), (said, also, seen))
    # The memory, and the other process
    if os.path.isdir("/proc/self"):
        both = seen['memory_bytes{process="client"}'], seen['memory_bytes{process="public"}']
        check("the memory of both processes", all(10 << 20 < it < 2 << 30 for it in both) and abs(sum(both) / (1 << 20) - memory_of(client)) < 30, (both, memory_of(client)))
    client.is_quiet = False
    try:
        Port(client.public.number).full("test_fault", "0x0")
    except (OSError, http.client.HTTPException):
        pass
    until = time.time() + 10
    while page()["public_ends_total"] < 1 or not page()["public_up"]:
        assert time.time() < until, "nobody has counted the fault"
        time.sleep(0.01)
    check("a fault of the public port is counted once", page()["public_ends_total"] == 1)
    # Who asks for something else
    seen = [raw(number, it.encode() + b"\r\n\r\n") for it in ("GET / HTTP/1.1\r\nHost: localhost", "GET /metrics HTTP/1.1\r\nHost: evil.com", "POST /metrics HTTP/1.1\r\nHost: localhost\r\nContent-Length: 0", "nonsense", "GET /metrics HTTP/1.1\r\nHost: localhost\r\nHost: localhost", "GET /metrics HTTP/1.1\r\nHost: localhost\r\nOrigin: a\r\nOrigin: b")]
    check("other paths, hosts and methods, and lines that are there twice", seen == [404, 403, 405, 400, 400, 400], seen)
    idle = [socket.create_connection(("127.0.0.1", number)) for _ in range(50)]
    begun = time.time()
    head = client.make(other["blockHash"], at + 37)["executionPayload"]["blockHash"]
    check("callers who say nothing hold up no block", time.time() - begun < 1 and ask_again(client) == head)
    for it in idle:
        it.close()
    until = time.time() + 10
    while time.time() < until:
        try:
            seen = page()
            break
        except OSError:
            time.sleep(0.05)
    check("and the page is there again", seen["head_block"] == 2, seen)


def ask_again(client):
    return Port(client.public.number)("eth_getBlockByNumber", "latest", False)["hash"]


PARTS = {f.__name__: f for f in (blocks, amsterdam, simulation, finality, signers, blobs, crowd, abuse, fuzz, busy, steady, past, restart, codes, faults, filters, sockets, numbers)}


def main():
    if len(sys.argv) < 2 or any(name not in PARTS for name in sys.argv[2:]):
        sys.exit(__doc__)
    for name in sys.argv[2:] or PARTS:
        print("-- " + name)
        with tempfile.TemporaryDirectory() as folder:
            client = Client(os.path.abspath(sys.argv[1]), folder, NEWER if name in ("amsterdam", "simulation", "finality") else GENESIS)
            try:
                PARTS[name](client)
            finally:
                client.kill()
    print("%d failed" % failed)
    sys.exit(failed > 0)


if __name__ == "__main__":
    main()
