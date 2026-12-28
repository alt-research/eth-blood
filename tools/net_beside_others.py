"""Runs `apps/peer` beside eth-rattle's client and Geth on a private chain, everything on 127.0.0.1, and says what works:

    python3 -I tools/net_beside_others.py PEER CLIENT CHAIN FOLDER [--eth N] [--geth GETH] [--setup FILE]

PEER is `apps/peer`, built for this machine, and CLIENT is eth-rattle's client. CHAIN is a folder with `genesis.json`,
`chain.rlp`, `headfcu.json`, `headblock.json`, `headstate.json` and `accounts.json`, as in go-ethereum's
`cmd/devp2p/internal/ethtest/testdata`. FOLDER is a new one, for data and logs. Our node offers versions of `eth` up to N, 72 if nothing
else is said. With FILE, the trusted setup of c-kzg-4844, the blobs have true proofs, and without it they are zeros.

  1. Our node fetches the chain, all receipts and two states from a client "a", which has them, and checks all of it.
  2. A client "b" fetches and runs the whole chain, and "c" a state and the blocks around it. Both know only our node.
  3. Transactions of three kinds, one with a blob, go from our node to "a", and from "b" through our node to "a" and "c".
  4. Discovery: "b" knows only "a", our node only "b", and "c" only our node. In the end each is connected with each.

With GETH, a program of go-ethereum, "a" is that one, and instead of 4 there is this:

  5. Geth is told to keep some cells of each blob, from both halves (`eth/72`). Two of our nodes have transactions with blobs. Geth asks one
     of them for a transaction, and any for the cells, and checks the cells against the proofs. It ends the connection if they are wrong.

Geth listens at all addresses, so run that in a container without a network.

It uses the TCP and UDP ports 24100 to 24399, and ends only programs that it has started.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)
MASK = 2**64 - 1


def rotate(value, count):
    return ((value << count) | (value >> (64 - count))) & MASK if count else value


def round_constants():
    out, bits = [], 1
    for _ in range(24):
        constant = 0
        for j in range(7):
            if bits & 1:
                constant |= 1 << ((1 << j) - 1)
            bits = (bits << 1) ^ (0x171 if bits & 0x80 else 0)
        out.append(constant)
    return out


def keccak(data):
    a = [[0] * 5 for _ in range(5)]
    data = bytearray(data) + b"\x01"
    data += bytes(-len(data) % 136)
    data[-1] |= 0x80
    for at in range(0, len(data), 136):
        for i in range(17):
            a[i % 5][i // 5] ^= int.from_bytes(data[at + 8 * i : at + 8 * i + 8], "little")
        for constant in round_constants():
            c = [a[i][0] ^ a[i][1] ^ a[i][2] ^ a[i][3] ^ a[i][4] for i in range(5)]
            d = [c[(i - 1) % 5] ^ rotate(c[(i + 1) % 5], 1) for i in range(5)]
            a = [[a[i][j] ^ d[i] for j in range(5)] for i in range(5)]
            i, j, current = 1, 0, a[1][0]
            for t in range(24):
                i, j = j, (2 * i + 3 * j) % 5
                current, a[i][j] = a[i][j], rotate(current, (t + 1) * (t + 2) // 2 % 64)
            for j in range(5):
                row = [a[i][j] for i in range(5)]
                for i in range(5):
                    a[i][j] = row[i] ^ (~row[(i + 1) % 5] & row[(i + 2) % 5])
            a[0][0] ^= constant
    return b"".join(a[i][0].to_bytes(8, "little") for i in range(4))


def add(a, b):
    if a is None or b is None:
        return b if a is None else a
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        slope = 3 * a[0] * a[0] * pow(2 * a[1], -1, P)
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def sign(key, digest):
    """Only for test keys: this takes a different time for each key."""
    k = int.from_bytes(hashlib.sha256(key.to_bytes(32, "big") + digest).digest(), "big") % N
    out, step, rest = None, G, k
    while rest:
        if rest & 1:
            out = add(out, step)
        step, rest = add(step, step), rest >> 1
    r, odd = out[0] % N, out[1] & 1
    s = pow(k, -1, N) * (int.from_bytes(digest, "big") + r * key) % N
    return (odd ^ 1, r, N - s) if s > N // 2 else (odd, r, s)


def rlp(it):
    if isinstance(it, int):
        it = it.to_bytes((it.bit_length() + 7) // 8, "big")
    if isinstance(it, bytes):
        if len(it) == 1 and it[0] < 0x80:
            return it
        base, body = 0x80, it
    else:
        base, body = 0xC0, b"".join(map(rlp, it))
    if len(body) < 56:
        return bytes([base + len(body)]) + body
    size = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([base + 55 + len(size)]) + size + body


def some_blob():
    """A blob, its commitment and the proofs of its cells"""
    if SETUP:
        return traffic.make_blob(SETUP)
    # A blob of zeros is the polynomial 0. Its commitment and all its proofs are the point at infinity.
    zero = b"\xc0" + bytes(47)
    return bytes(131072), zero, [zero] * 128


def transactions(chain, first, last, blobs=0):
    """One transaction from each of these test accounts: an old one, one with a tip, one with a blob, and so on. Or all with so many blobs."""
    load = lambda name: json.load(open(os.path.join(chain, name)))
    network, state = load("genesis.json")["config"]["chainId"], load("headstate.json")["accounts"]
    nonces = {address.lower(): account["nonce"] for address, account in state.items()}
    fee = 2 * int(load("headblock.json")["baseFeePerGas"], 16) + 2 * 10**9
    out = []
    for place, (address, account) in enumerate(sorted(load("accounts.json").items())[first:last]):
        nonce, key, to = nonces.get(address.lower(), 0), int(account["key"], 16), bytes([0x77] * 20)
        if blobs or place % 3 == 2:
            all_of = [some_blob() for _ in range(blobs or 1)]
            names = [b"\x01" + hashlib.sha256(commitment).digest()[1:] for _, commitment, _ in all_of]
            fields = [network, nonce, 10**9, fee, 21000, to, 1, b"", [], 10**10, names]
            signed = fields + list(sign(key, keccak(b"\x03" + rlp(fields))))
            proofs = [proof for it in all_of for proof in it[2]]
            raw = b"\x03" + rlp([signed, 1, [it[0] for it in all_of], [it[1] for it in all_of], proofs])
            out.append((raw, keccak(b"\x03" + rlp(signed))))
            continue
        if place % 3 == 0:
            fields = [nonce, fee, 21000, to, 1, b""]
            odd, r, s = sign(key, keccak(rlp(fields + [network, 0, 0])))
            raw = rlp(fields + [network * 2 + 35 + odd, r, s])
        else:
            fields = [network, nonce, 10**9, fee, 21000, to, 1, b"", []]
            raw = b"\x02" + rlp(fields + list(sign(key, keccak(b"\x02" + rlp(fields)))))
        out.append((raw, keccak(raw)))
    return out


class Client:
    """One of eth-rattle's clients"""

    speaks = 71

    def __init__(self, name, port, *options):
        self.name, self.port, self.data = name, port, os.path.join(FOLDER, name)
        os.makedirs(self.data)
        self.log = os.path.join(FOLDER, name + ".log")
        with open(self.log, "wb") as out:
            command = self.prepare(out) + list(options)
            self.process = subprocess.Popen(command, stdout=out, stderr=out, stdin=subprocess.DEVNULL)
        RUNNING.append(self.process)
        wait_for(f"{name} answers", self.is_up)

    def prepare(self, out):
        """The command that starts it"""
        command = [CLIENT, "--genesis", os.path.join(CHAIN, "genesis.json"), "--data", self.data, "--engine", f"127.0.0.1:{self.port}"]
        return command + ["--rpc", f"127.0.0.1:{self.port + 1}", "--listen", f"127.0.0.1:{self.port + 2}"]

    def is_up(self):
        if self.process.poll() is not None:
            sys.exit(f"{self.name} has ended, see {self.log}")
        try:
            return self.ask("eth_blockNumber")
        except OSError:
            return None

    def ask(self, method, *parameters, engine=False):
        headers = {"Content-Type": "application/json"}
        if engine:
            secret = bytes.fromhex(open(os.path.join(self.data, "jwt.hex")).read().strip().removeprefix("0x"))
            encode = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=")
            text = encode(b'{"alg":"HS256","typ":"JWT"}') + b"." + encode(json.dumps({"iat": int(time.time())}).encode())
            mark = encode(hmac.new(secret, text, hashlib.sha256).digest())
            headers["Authorization"] = "Bearer " + (text + b"." + mark).decode()
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": parameters}).encode()
        address = f"http://127.0.0.1:{self.port if engine else self.port + 1}"
        with urllib.request.urlopen(urllib.request.Request(address, body, headers), timeout=30) as answer:
            found = json.load(answer)
        if "error" in found:
            sys.exit(f"{self.name}, {method}: {found['error']}")
        return found["result"]

    def enode(self):
        return self.ask("admin_nodeInfo")["enode"]

    def choose_head(self):
        """What a consensus client says: this block is the newest."""
        said = json.load(open(os.path.join(CHAIN, "headfcu.json")))
        return self.ask(said["method"], said["params"][0], None, engine=True)["payloadStatus"]["status"]

    def has_head(self):
        self.choose_head()
        return self.ask("eth_blockNumber") == hex(HEIGHT)


class Geth(Client):
    """Geth, which has the whole chain from the start"""

    speaks = 72

    def prepare(self, out):
        with open(os.path.join(self.data, "jwt.hex"), "w") as secret:
            secret.write("5e" * 32)
        base = [GETH, "--datadir", self.data, "--gcmode", "archive", "--syncmode", "full"]
        subprocess.run([GETH, "--datadir", self.data, "init", os.path.join(CHAIN, "genesis.json")], stdout=out, stderr=out, check=True)
        subprocess.run(base + ["import", os.path.join(CHAIN, "chain.rlp")], stdout=out, stderr=out, check=True)
        base += ["--port", str(self.port + 2), "--nodiscover", "--bootnodes", "", "--nat", "extip:127.0.0.1", "--ipcdisable"]
        base += ["--http", "--http.port", str(self.port + 1), "--http.api", "admin,eth,net,debug,txpool"]
        return base + ["--authrpc.port", str(self.port), "--authrpc.jwtsecret", os.path.join(self.data, "jwt.hex")]


class Ours:
    """Our node"""

    def __init__(self, name, *options, port=24300):
        config = json.load(open(os.path.join(CHAIN, "genesis.json")))["config"]
        forks = sorted({value for key, value in config.items() if key.endswith("Time") and value > 0})
        self.log = os.path.join(FOLDER, name + ".log")
        command = [PEER, "--first", os.path.join(FOLDER, "first.hex"), "--network", str(config["chainId"])]
        command += ["--forks", ",".join(map(str, forks)), "--port", str(port), "--want", HEAD, "--eth", str(ETH), *options]
        self.process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=open(self.log, "wb"))
        RUNNING.append(self.process)
        wait_for("our node listens", lambda: self.enode())

    def said(self):
        return open(self.log).read()

    def enode(self):
        found = re.search(r"^listens at (\S+)$", self.said(), re.M)
        return found and found[1]

    def speaks_with(self, *others):
        """Whether it speaks with each of these the highest version that both have"""
        found = sorted(map(int, re.findall(r"^connected with .*, eth/(\d+)$", self.said(), re.M)))
        return found == sorted(min(ETH, it.speaks) for it in others) and "\ngone: " not in self.said()

    def has_all(self):
        return "\nhas all of it" in self.said() or "FAILED" in self.said() or self.process.poll() is not None


def wait_for(what, is_done, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        found = is_done()
        if found:
            return found
        time.sleep(0.2)
    check(what, False)


def check(what, is_right):
    RESULTS.append(bool(is_right))
    print("ok    " if is_right else "FAILED", what, flush=True)


def stop():
    for process in RUNNING:
        if process.poll() is None:
            process.terminate()
    for process in RUNNING:
        process.wait(timeout=20)
    RUNNING.clear()


def chains_states_and_transactions():
    ours, theirs = transactions(CHAIN, 0, 3), transactions(CHAIN, 3, 6)
    with open(os.path.join(FOLDER, "ours.hex"), "w") as out:
        out.writelines(raw.hex() + "\n" for raw, _ in ours)
    a = Geth("a", 24100) if GETH else Client("a", 24100, "--import", os.path.join(CHAIN, "chain.rlp"))
    a.choose_head()
    with open(os.path.join(FOLDER, "first.hex"), "w") as out:
        out.write(a.ask("debug_getRawHeader", "0x0"))
    # Clients fetch the state of the block 64 before the newest one.
    states = f"{HEIGHT - 64},{HEIGHT}"
    node = Ours("ours", "--peer", a.enode(), "--states", states, "--send", os.path.join(FOLDER, "ours.hex"), "--seconds", "600")
    wait_for("our node has all of it", node.has_all, 60)
    said = node.said()
    check(f"our node fetched {HEIGHT} blocks from a", f"fetched {HEIGHT} blocks" in said)
    # One block has more than 10 MiB of them. Before eth/70 there is no way to ask for the rest.
    in_parts = 0 if min(ETH, a.speaks) < 70 else 1
    check(f"and their receipts, {in_parts} of them in parts", f"receipts of {HEIGHT} blocks, {in_parts} of them in parts" in said)
    check("and two states with the right roots", said.count("the state has the root") == 2 and "FAILED" not in said)
    in_pool = lambda client, all_of: lambda: all(client.ask("eth_getTransactionByHash", "0x" + it.hex()) for _, it in all_of)
    check("our transactions reached a", wait_for("a has our transactions", in_pool(a, ours), 20))
    b = Client("b", 24110, "--peers", node.enode())
    c = Client("c", 24120, "--peers", node.enode(), "--sync", "snap")
    check("b ran all blocks that it got from our node", wait_for("b has the head", b.has_head))
    check("c has the head", wait_for("c has the head", c.has_head))
    log = open(c.log).read()
    check("and it got a state from our node", f"has the state after block {HEIGHT - 64}: 100 %" in log)
    for raw, _ in theirs:
        b.ask("eth_sendRawTransaction", "0x" + raw.hex())
    check("transactions from b reached a through our node", wait_for("a has b's transactions", in_pool(a, theirs), 20))
    check("and c", wait_for("c has b's transactions", in_pool(c, theirs), 20))
    check("our node still runs", node.process.poll() is None)
    check(f"it speaks eth/{min(ETH, a.speaks)} with a, and eth/{min(ETH, b.speaks)} with b and c", node.speaks_with(a, b, c))
    stop()


def cells():
    a = Geth("a3", 24160)
    said = json.load(open(os.path.join(CHAIN, "headfcu.json")))
    columns = bytearray(16)
    for i in [7, 19, 33, 52, 68, 90, 111, 126]:
        columns[i // 8] |= 1 << i % 8
    chosen = a.ask("engine_forkchoiceUpdatedV4", said["params"][0], None, "0x" + columns.hex(), engine=True)
    check("Geth keeps eight cells of each blob", chosen["payloadStatus"]["status"] == "VALID")
    some = [it for count in (1, 2, 3) for it in transactions(CHAIN, 3 * count, 3 * count + 3, count)]
    with open(os.path.join(FOLDER, "blobs.hex"), "w") as out:
        out.writelines(raw.hex() + "\n" for raw, _ in some)
    options = ["--peer", a.enode(), "--send", os.path.join(FOLDER, "blobs.hex"), "--seconds", "600"]
    nodes = [Ours("ours3", *options), Ours("ours4", *options, port=24310)]
    # Geth shows a transaction only if it has at least half of the cells, but it counts all that are in its pool.
    senders = sorted(json.load(open(os.path.join(CHAIN, "accounts.json"))))[3:12]
    count = lambda when: sum(int(a.ask("eth_getTransactionCount", it, when), 16) for it in senders)
    check(f"Geth has {len(some)} transactions with 18 blobs", wait_for("Geth has all", lambda: count("pending") - count("latest") == len(some), 40))
    parts = sum(not a.ask("eth_getTransactionByHash", "0x" + it.hex()) for _, it in some)
    check(f"{parts} of them with some cells of each blob, from both halves", parts > 0)
    check("and is still connected with both of our nodes", all(it.speaks_with(a) for it in nodes))
    stop()


def discovery():
    whole = ["--import", os.path.join(CHAIN, "chain.rlp")]
    a = Client("a2", 24130, *whole)
    b = Client("b2", 24140, *whole, "--peers", a.enode())
    node = Ours("ours2", "--peer", b.enode(), "--find", "--seconds", "600")
    c = Client("c2", 24150, *whole, "--peers", node.enode())
    for client in (a, b, c):
        client.choose_head()
    for client in (a, b, c):
        found = wait_for(f"{client.name} has three others", lambda: int(client.ask("net_peerCount"), 16) == 3, 40)
        check(f"{client.name} is connected with the three others", found)
    check("our node is connected with three others", node.said().count("\nconnected with") == 3)
    stop()


parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
for name in ("PEER", "CLIENT", "CHAIN", "FOLDER"):
    parser.add_argument(name, type=os.path.abspath)
parser.add_argument("--eth", type=int, default=72)
parser.add_argument("--geth", type=os.path.abspath)
parser.add_argument("--setup")
wish = parser.parse_args()
PEER, CLIENT, CHAIN, FOLDER, ETH, GETH, SETUP = wish.PEER, wish.CLIENT, wish.CHAIN, wish.FOLDER, wish.eth, wish.geth, None
if wish.setup:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import traffic

    SETUP = traffic.read_setup(wish.setup)
RUNNING, RESULTS = [], []
HEAD = json.load(open(os.path.join(CHAIN, "headfcu.json")))["params"][0]["headBlockHash"]
HEIGHT = int(json.load(open(os.path.join(CHAIN, "headblock.json")))["number"], 16)
os.makedirs(FOLDER)
try:
    chains_states_and_transactions()
    if not GETH:
        discovery()
    elif ETH >= 72:
        cells()
finally:
    stop()
print(f"{sum(RESULTS)} passed, {len(RESULTS) - sum(RESULTS)} failed")
sys.exit(0 if all(RESULTS) else 1)
