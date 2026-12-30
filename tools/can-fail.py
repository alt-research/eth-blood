#!/usr/bin/env python3
"""Shows that the runner of the official tests can fail: it makes copies of tests with one thing changed in each, and the
runner has to complain about every one, for the right reason.

    tools/can-fail.py ETHTEST FIXTURES [OPTION...]
    tools/can-fail.py ETHTEST --mainnet FILE [OPTION...]

ETHTEST is the built program, FIXTURES the folder `fixtures` of a release of the execution-specs. Options go to ETHTEST.
FILE is a block of the main network with its witness.
"""
import copy
import json
import os
import subprocess
import sys
import tempfile

if len(sys.argv) < 3:
    sys.exit(__doc__)
program, fixtures, options = sys.argv[1], sys.argv[2], sys.argv[3:]
OTHER = "0x" + "11" * 32

# The files that the tests come from, below the folder of the kind and "for_osaka"
WITH_STORAGE = "osaka/eip7939_count_leading_zeros/count_leading_zeros/clz_from_set_code.json"
REFUSED = "frontier/validation/transaction/tx_nonce.json"
BLOBS = "cancun/eip4844_blobs/blob_txs/valid_blob_tx_combinations.json"
REQUESTS = "prague/eip7685_general_purpose_el_requests/multi_type_requests/invalid_multi_type_requests_engine.json"


def load(kind, path, wanted=lambda test: True):
    """The first test in a file that fits"""
    with open(os.path.join(fixtures, kind, "for_osaka", path)) as file:
        for name, test in json.load(file).items():
            if wanted(test):
                return name, test
    raise SystemExit(f"no such test in {path}")


def run(name, test):
    """What the runner says about a test: its exit code, and all lines"""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "test.json")
        with open(path, "w") as file:
            json.dump({name: test}, file)
        done = subprocess.run([program, *options, path], capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr


def set_at(*way):
    """A change that puts the last of `way` where the rest of it leads"""
    def change(test):
        at = test
        for step in way[:-2]:
            at = at[step]
        at[way[-2]] = way[-1]
    return change


def drop(*way):
    def change(test):
        at = test
        for step in way[:-1]:
            at = at[step]
        del at[way[-1]]
    return change


def first_balance(test):
    account = next(it for it in test["pre"].values() if int(it["balance"], 16) != 0)
    account["balance"] = hex(int(account["balance"], 16) + 1)


def extra_account(test):
    test["pre"]["0x" + "77" * 20] = {"nonce": "0x01", "balance": "0x00", "code": "0x", "storage": {}}


def other_digit(*way):
    """Changes one digit in the middle of a text"""
    def change(test):
        at = test
        for step in way[:-1]:
            at = at[step]
        text = at[way[-1]]
        i = len(text) // 2
        at[way[-1]] = text[:i] + ("1" if text[i] != "1" else "2") + text[i + 1:]
    return change


post, tx = ("post", "Osaka", 0), "transaction"
payload = ("engineNewPayloads", 0, "params", 0)


def keccak(data):
    """Keccak-256, which Python's library doesn't have"""
    turn = lambda x, n: (x << n | x >> (64 - n)) & (1 << 64) - 1
    lanes = [0] * 25
    data = data + b"\1" + b"\0" * (135 - len(data) % 136)
    data = data[:-1] + bytes([data[-1] | 0x80])
    for start in range(0, len(data), 136):
        for i in range(17):
            lanes[i] ^= int.from_bytes(data[start + 8 * i:start + 8 * i + 8], "little")
        r = 1
        for _ in range(24):
            c = [lanes[x] ^ lanes[x + 5] ^ lanes[x + 10] ^ lanes[x + 15] ^ lanes[x + 20] for x in range(5)]
            lanes = [lanes[i] ^ c[(i + 4) % 5] ^ turn(c[(i + 1) % 5], 1) for i in range(25)]
            x, y, last = 1, 0, lanes[1]
            for t in range(24):
                x, y = y, (2 * x + 3 * y) % 5
                last, lanes[x + 5 * y] = lanes[x + 5 * y], turn(last, (t + 1) * (t + 2) // 2 % 64)
            for y in range(0, 25, 5):
                row = lanes[y:y + 5]
                for x in range(5):
                    lanes[y + x] = row[x] ^ ~row[(x + 1) % 5] & row[(x + 2) % 5] & (1 << 64) - 1
            for j in range(7):
                r = (r << 1 ^ (r >> 7) * 0x171) & 0xff
                if r & 2:
                    lanes[0] ^= 1 << ((1 << j) - 1)
    return b"".join(lane.to_bytes(8, "little") for lane in lanes[:4])


def read_rlp(data):
    """The first item, as bytes or a list, and what is behind it"""
    head = data[0]
    if head < 0x80:
        return data[:1], data[1:]
    short = head - (0xc0 if head >= 0xc0 else 0x80)
    size = short - 55 if short > 55 else 0
    length = int.from_bytes(data[1:1 + size], "big") if size else short
    content, rest = data[1 + size:1 + size + length], data[1 + size + length:]
    if head < 0xc0:
        return content, rest
    items = []
    while content:
        item, content = read_rlp(content)
        items.append(item)
    return items, rest


def write_rlp(item):
    if isinstance(item, bytes) and len(item) == 1 and item[0] < 0x80:
        return item
    base = 0x80 if isinstance(item, bytes) else 0xc0
    content = item if isinstance(item, bytes) else b"".join(map(write_rlp, item))
    if len(content) < 56:
        return bytes([base + len(content)]) + content
    size = len(content).to_bytes((len(content).bit_length() + 7) // 8, "big")
    return bytes([base + 55 + len(size)]) + size + content


def header_field(place, value):
    """Changes a field of the last block's header, and the block's hash with it, so that only running the block shows it"""
    def change(test):
        block, _ = read_rlp(bytes.fromhex(test["blocks"][-1]["rlp"][2:]))
        block[0][place] = value
        test["blocks"][-1]["rlp"] = "0x" + write_rlp(block).hex()
        test["lastblockhash"] = "0x" + keccak(write_rlp(block[0])).hex()
    return change


def mainnet(program, path, flags):
    """Changes a block of the main network, or its witness. Gives how many changes there were, and how many were missed."""
    with open(path) as file:
        whole = json.load(file)

    def field(place, value):
        def change(it):
            block, _ = read_rlp(bytes.fromhex(it["block"][2:]))
            block[0][place] = value
            it["block"] = "0x" + write_rlp(block).hex()
        return change

    def without(name):
        def change(it):
            it["witness"][name] = []
        return change

    def other_parent(it):
        it["witness"]["headers"][-1]["gasUsed"] = "0x1"

    refused = "refused, but it is valid: BadBlock."
    changes = [
        ("the state root", field(3, b"\x11" * 32), refused + "StateRoot"),
        ("the root of the receipts", field(5, b"\x11" * 32), refused + "ReceiptsRoot"),
        ("the gas", field(10, b"\x52\x09"), refused + "GasUsed"),
        ("the hash of the requests", field(20, b"\x11" * 32), refused + "Requests"),
        ("the hash of the block before", field(0, b"\x11" * 32), refused + "Parent"),
        ("a header of the witness", other_parent, "the test can't be right: a header of the witness has another hash"),
        ("no nodes", without("state"), "the witness lacks "),
        ("no codes", without("codes"), "the witness lacks "),
    ]
    bad = 0
    for what, change, says in [("nothing", lambda it: None, "")] + changes:
        changed = copy.deepcopy(whole)
        change(changed)
        with tempfile.TemporaryDirectory() as folder:
            name = os.path.join(folder, "block.json")
            with open(name, "w") as file:
                json.dump(changed, file)
            report = os.path.join(folder, "result.tsv")
            done = subprocess.run([program, *flags, "--results", report, name], capture_output=True, text=True)
            rows = []
            if os.path.isfile(report):
                with open(report) as file:
                    rows = [line.rstrip("\n").split("\t") for line in file]
        text = done.stdout + done.stderr
        expected = "failed" if says else "passed"
        is_right = (done.returncode == (1 if says else 0) and len(rows) == 1 and len(rows[0]) == 4
                    and rows[0][:3] == [expected, name, "block.json"]
                    and (rows[0][3].startswith(says) if says else not rows[0][3]))
        bad += not is_right
        detail = (says or "passed") if is_right else f"{rows} {text.strip()}"
        print(f"{'right' if is_right else 'BAD  '} mainnet: {what}\n        {detail}")
    return len(changes), bad


assert keccak(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
wrong = "TransactionException.INSUFFICIENT_ACCOUNT_FUNDS"
is_valid = lambda test: "expectException" not in test["post"]["Osaka"][0]
is_refused = lambda test: "expectException" in test["post"]["Osaka"][0]
all_valid = lambda test: all("expectException" not in it for it in test["blocks"])
one_refused = lambda test: any("expectException" in it for it in test["blocks"][:1])
fine = lambda test: all("validationError" not in it for it in test["engineNewPayloads"])
not_fine = lambda test: "validationError" in test["engineNewPayloads"][0]
with_code = lambda test: "errorCode" in test["engineNewPayloads"][0]
with_blobs = lambda test: fine(test) and test["engineNewPayloads"][0]["params"][1]
if fixtures == "--mainnet":
    if not options:
        sys.exit(__doc__)
    count, bad = mainnet(program, options[0], options[1:])
    print(f"{count} changes, {bad} not noticed as they have to be")
    sys.exit(1 if bad else 0)

# For a block marked as valid, the client rebuilds it before importing it.
# The EVM alone checks the results against the fields of the given header.
rebuilds = dict(zip(options[::2], options[1::2])).get("--through") in ("client", "disk")
rebuilt = "block 1: the same block, built here: "
refused = "block 1: refused, but it is valid: "
bad_nonce = rebuilt + "transactions are left out: [0]" if rebuilds else refused + "a transaction is Refusal.NonceTooLow"


def changed_header(why):
    return rebuilt + "it has other bytes" if rebuilds else refused + "BadBlock." + why


# The kind, the file, which test in it, and then each change with what the runner has to say about it
CHANGES = [
    ("state_tests", WITH_STORAGE, is_valid, [
        ("the state root", set_at(*post, "hash", OTHER), "the state root is"),
        ("the hash of the logs", set_at(*post, "logs", OTHER), "the hash of the logs is"),
        ("the gas", set_at(*post, "receipt", "cumulativeGasUsed", "0x5209"), "gas, not 21001"),
        ("the success", set_at(*post, "receipt", "status", False), "the transaction's success is true"),
        ("an exception where there is none", set_at(*post, "expectException", wrong), "accepted, but it has to be refused"),
        ("a balance before", first_balance, "the state root is"),
        ("one more account before", extra_account, "the state root is"),
        ("the nonce in the fields only", set_at(tx, "nonce", "0x05"), "have another nonce"),
        ("a digit of the transaction", other_digit(*post, "txbytes"), "failed"),
        ("no root at all", drop(*post, "hash"), "missing in the test's JSON"),
    ]),
    ("state_tests", REFUSED, is_refused, [
        ("another exception", set_at(*post, "expectException", wrong), "not as " + wrong),
        ("a part of the exception's name", set_at(*post, "expectException", "TransactionException.NONCE"), "refused as"),
        ("no exception", drop(*post, "expectException"), "refused, but it is valid"),
        ("the state root", set_at(*post, "hash", OTHER), "the state root is"),
    ]),
    ("blockchain_tests", WITH_STORAGE, all_valid, [
        ("the last block", set_at("lastblockhash", OTHER), "the last block is"),
        ("an exception where there is none", set_at("blocks", 0, "expectException", wrong), "accepted, but it has to be"),
        ("a digit of the block", other_digit("blocks", 0, "rlp"), changed_header("Bloom")),
        ("the state root in the block", header_field(3, b"\x11" * 32), changed_header("StateRoot")),
        ("the root of the receipts in the block", header_field(5, b"\x11" * 32), changed_header("ReceiptsRoot")),
        ("the gas in the block", header_field(10, b"\x52\x09"), changed_header("GasUsed")),
        ("the hash of the requests in the block", header_field(20, b"\x11" * 32), changed_header("Requests")),
        ("a balance before", first_balance, "the first state root is"),
        ("a field of the first header", set_at("genesisBlockHeader", "gasLimit", "0x5000"), "the first block's bytes and its"),
    ]),
    ("blockchain_tests", REFUSED, one_refused, [
        ("another exception", set_at("blocks", 0, "expectException", wrong), "not as " + wrong),
        ("no exception", drop("blocks", 0, "expectException"), bad_nonce),
    ]),
    ("blockchain_tests_engine", WITH_STORAGE, fine, [
        ("the last block", set_at("lastblockhash", OTHER), "the last block is"),
        ("the state root", set_at(*payload, "stateRoot", OTHER), "it is valid: BlockHash"),
        ("the gas", set_at(*payload, "gasUsed", "0x5209"), "it is valid: BlockHash"),
        ("the block's hash", set_at(*payload, "blockHash", OTHER), "it is valid: BlockHash"),
        ("an exception where there is none", set_at("engineNewPayloads", 0, "validationError", wrong), "accepted, but it has"),
        ("an error where there is none", set_at("engineNewPayloads", 0, "errorCode", "-32602"), "but it has to fail with"),
        ("the hash of a blob", set_at("engineNewPayloads", 0, "params", 1, [OTHER]), "it is valid: VersionedHashes"),
    ]),
    ("blockchain_tests_engine", REFUSED, not_fine, [
        ("another exception", set_at("engineNewPayloads", 0, "validationError", wrong), "not as " + wrong),
        ("no exception", drop("engineNewPayloads", 0, "validationError"), bad_nonce),
    ]),
    ("blockchain_tests_engine", BLOBS, with_blobs, [
        ("no hashes of blobs", set_at("engineNewPayloads", 0, "params", 1, []), "it is valid: VersionedHashes"),
    ]),
    ("blockchain_tests_engine", REQUESTS, with_code, [
        ("no error", drop("engineNewPayloads", 0, "errorCode"), "the call fails with -32602"),
    ]),
]

bad = 0
count = 0
for kind, path, wanted, changes in CHANGES:
    name, test = load(kind, path, wanted)
    code, text = run(name, test)
    if code != 0:
        bad += 1
        print(f"BAD   {kind}: {name} doesn't even pass as it is:\n{text}")
        continue
    for what, change, says in changes:
        changed = copy.deepcopy(test)
        change(changed)
        code, text = run(name, changed)
        count += 1
        is_right = code == 1 and says in text and "failed: " in text
        bad += not is_right
        reason = text[:text.find("   passed")].strip().split("\n")[-1] if is_right else text
        print(f"{'right' if is_right else 'BAD  '} {kind}: {what}\n        {reason.strip()[:1000]}")
print(f"{count} changes, {bad} not noticed as they have to be")
sys.exit(1 if bad else 0)
