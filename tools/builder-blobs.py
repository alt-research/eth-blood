#!/usr/bin/env python3
"""Check the contents and order of blobs when a transaction is replaced during a build.

    python3 -I tools/builder-blobs.py ETHBLOOD SETUP

SETUP is trusted_setup.txt from c-kzg-4844. Two clients run on loopback. Only the builder
gets transactions. The other client checks each block with the hashes of the returned
commitments. We also compare the complete bundle with the original input, including proofs.
"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive  # noqa: E402
import traffic  # noqa: E402
from drive import hexed, keccak, rlp  # noqa: E402


@contextlib.contextmanager
def client(program):
    with tempfile.TemporaryDirectory() as folder:
        node = drive.Client(program, folder, drive.NEWER)
        try:
            yield node
        finally:
            node.kill()


def versioned(commitment):
    return b"\x01" + hashlib.sha256(commitment).digest()[1:]


def send(builder, nonce, blobs, price=1):
    """Double all three fees on replacement. Return the transaction as it goes into the block."""
    fields = [drive.CHAIN, nonce, price * 10**9, price * 10**11, 30_000, b"\x11" * 20, 0, b"", [], price * 100,
              [versioned(commitment) for _, commitment, _ in blobs]]
    fields += drive.sign(1, keccak(b"\x03" + rlp(fields)))
    raw = b"\x03" + rlp(fields)
    body = [fields, 1, [b for b, _, _ in blobs], [c for _, c, _ in blobs], [p for _, _, cells in blobs for p in cells]]
    sent = builder.public("eth_sendRawTransaction", hexed(b"\x03" + rlp(body)))
    assert sent == hexed(keccak(raw)), "another transaction was accepted"
    return hexed(raw), blobs


def validate(other, built, root, amsterdam):
    hashes = [hexed(versioned(bytes.fromhex(c[2:]))) for c in built["blobsBundle"]["commitments"]]
    method = "engine_newPayloadV5" if amsterdam else "engine_newPayloadV4"
    return other.engine(method, built["executionPayload"], hashes, root, built["executionRequests"])


def prepare(builder, other):
    first, at = builder.first()
    assert other.first() == (first, at)
    # The three long calls from drive.py busy leave time to change the pool after selection.
    code = bytes.fromhex("5b" + "6102005f2050" * 16 + "5f56")
    deploy = b"\x61" + len(code).to_bytes(2, "big") + bytes.fromhex("80600a5f395ff3") + code
    address = keccak(rlp([bytes.fromhex(drive.ME[2:]), 0]))[12:]
    builder.public("eth_sendRawTransaction", drive.transaction(0, b"", data=deploy, gas=300_000))
    one = builder.make(first, at + 12)
    head = one["executionPayload"]["blockHash"]
    assert validate(other, one, one["root"], False)["status"] == "VALID"
    other.choose(head, safe=first)
    calls = [drive.transaction(i, address, gas=2**24) for i in range(1, 4)]
    for tx in calls:
        builder.public("eth_sendRawTransaction", tx)
    return head, at, calls


def pair(builder, other, head, when, calls, waiting, replacement, price):
    amsterdam = when >= builder.amsterdam
    fork = "Amsterdam" if amsterdam else "Osaka"
    # The last transaction would take the count from 4 to 10. This network allows 9 before the fork and 21 after.
    for turn in range(2):
        chosen = waiting[:] if amsterdam else waiting[:-1]
        at = when + turn
        root = "0x%064x" % at
        attributes = dict(timestamp=hex(at), prevRandao=root, suggestedFeeRecipient=drive.TO, withdrawals=[], parentBeaconBlockRoot=root)
        if amsterdam:
            attributes.update(slotNumber=hex(at // 12), targetGasLimit=hex(builder.gas_target))
        order = builder.choose(head, attributes)
        with concurrent.futures.ThreadPoolExecutor(1) as worker:
            job = worker.submit(builder.engine, "engine_getPayloadV6" if amsterdam else "engine_getPayloadV5", order)
            if turn == 0:
                time.sleep(0.025)
                waiting[1] = send(builder, 5, replacement, price)
                if job.done():
                    job.result()
                    raise RuntimeError("build ended before the replacement was confirmed, so overlap is unproven")
            built = job.result()
        payload, bundle = built["executionPayload"], built["blobsBundle"]
        assert payload["parentHash"] == head and payload["transactions"] == calls + [tx for tx, _ in chosen], "unexpected selection"
        blobs = [item for _, items in chosen for item in items]
        expected = dict(blobs=[hexed(b) for b, _, _ in blobs], commitments=[hexed(c) for _, c, _ in blobs],
                        proofs=[hexed(p) for _, _, cells in blobs for p in cells])
        differences = [key for key in expected if expected[key] != bundle[key]]
        status = validate(other, built, root, amsterdam)
        ok = not differences and status["status"] == "VALID" and status["latestValidHash"] == payload["blockHash"]
        drive.check("%s build %d, %d blobs and %d proofs in order" % (fork, turn + 1, len(blobs), len(expected["proofs"])),
                    ok, (differences, status))


def main():
    parser = argparse.ArgumentParser(usage=__doc__)
    parser.add_argument("program", type=os.path.abspath)
    parser.add_argument("setup")
    args = parser.parse_args()
    traffic.dice.seed(306271)
    setup = traffic.read_setup(args.setup)
    blobs = [traffic.make_blob(setup) for _ in range(12)]
    assert len({c for _, c, _ in blobs}) == len(blobs) and all(len(set(proofs)) == 128 for _, _, proofs in blobs)
    with client(args.program) as builder, client(args.program) as other:
        head, at, calls = prepare(builder, other)
        waiting = [send(builder, i, group) for i, group in enumerate((blobs[:1], blobs[1:3], blobs[3:4], blobs[6:]), 4)]
        pair(builder, other, head, at + 26, calls, waiting, blobs[4:6], 2)
        pair(builder, other, head, at + 36, calls, waiting, blobs[4:6][::-1], 4)
    return int(drive.failed > 0)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run with assertions enabled")
    sys.exit(main())
