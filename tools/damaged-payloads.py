#!/usr/bin/env python3
"""Gives ethblood right blocks with random damage, and looks whether it ever takes a wrong one.

    tools/damaged-payloads.py ETHBLOOD COUNT SEED FILE...      FILE is a chain of tools/chains
    tools/damaged-payloads.py ETHBLOOD COUNT SEED blobs        COUNT transactions with blobs for the pool

Before each right block of a chain come COUNT others made of it: other values in the payload, in the withdrawals, the requests, the blob hashes
and the access list, and transactions of all kinds with other fields, bytes, order or number. Most of them get the hash that they have now, since
nobody looks further at a block with a wrong one. The client has to answer each time, without an error of its own. It may call such a
block valid only if all that follows from its transactions is as in the right one. After that the right block has to be valid.

With `blobs`, a transaction with two blobs, its commitments and its proofs are damaged instead. The pool may take only the right one.
"""
import importlib.util
import json
import os
import random
import signal
import sys
import tempfile
import time
from collections import Counter

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import drive  # noqa: E402
from drive import hexed, rlp  # noqa: E402

spec = importlib.util.spec_from_file_location("random_chains", os.path.join(here, "random-chains.py"))
chains = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chains)
raw = chains.raw

# What follows from the parent and the transactions. All other fields are free, as long as they are within their limits.
FIXED = ["parentHash", "stateRoot", "receiptsRoot", "logsBloom", "blockNumber", "gasUsed", "baseFeePerGas", "blobGasUsed", "excessBlobGas", "blockAccessList"]
ODD = [None, 0, -1, True, [], {}, "", "0x", "0x0", "0x00", "0x1", "0xffffffffffffffff", "0x10000000000000000", "0x" + "ff" * 32, "0x" + "00" * 32, "0xc0", "0x03", "latest"]


def odd(dice, more=()):
    """One of them, and never the same list twice, since it may be put into itself"""
    return json.loads(json.dumps(dice.choice(ODD + list(more))))


def spoil_bytes(dice, data):
    data = bytearray(data)
    for _ in range(dice.choice([1, 1, 1, 2, 4])):
        at = dice.randrange(len(data) + 1)
        way = dice.randrange(5)
        if way == 0 and at < len(data):
            data[at] ^= 1 << dice.randrange(8)
        elif way == 1 and at < len(data):
            data[at] = dice.choice([0, 1, 0x7F, 0x80, 0x81, 0xA0, 0xB7, 0xB8, 0xBF, 0xC0, 0xC1, 0xF7, 0xF8, 0xFB, 0xFF])
        elif way == 2:
            del data[at : at + dice.choice([1, 2, 20, 32, 1000])]
        elif way == 3:
            data[at:at] = dice.randbytes(dice.choice([1, 2, 20, 32]))
        else:
            data[at:at] = data[dice.randrange(len(data) + 1) :][: dice.choice([1, 21, 33, 200])]
    return bytes(data)


def spoil_parts(dice, it):
    """Changes one part of a list of lists of bytes, wherever it is."""
    if isinstance(it, bytes):
        return dice.choice([b"", b"\0", b"\1", b"\xff" * len(it), b"\xff" * 32, it + b"\0", b"\0" + it, it[1:], it[:-1], bytes([(it or b"\0")[0] ^ 1]) + it[1:], [], [it], dice.randbytes(len(it))])
    if not it:
        return dice.choice([[b""], [[]], b"", [b"\1" * 20], [[b"\1" * 20, [b"\2" * 32]]]])
    out, i = list(it), dice.randrange(len(it))
    way = dice.randrange(10)
    if way == 0:
        del out[i]
    elif way == 1:
        out.insert(i, out[dice.randrange(len(out))])
    elif way == 2:
        j = dice.randrange(len(out))
        out[i], out[j] = out[j], out[i]
    else:
        out[i] = spoil_parts(dice, out[i])
    return out


def spoil_encoded(dice, text, has_type):
    """Changes something that is encoded: its bytes, or a part of what they mean."""
    data = raw(text)
    kind = data[:1] if has_type and data[:1] < b"\x80" else b""
    if dice.randrange(4) == 0:
        return hexed(spoil_bytes(dice, data))
    return hexed(kind + rlp(spoil_parts(dice, chains.parts_of(data[len(kind) :]))))


def spoil(dice, call, others):
    """Changes one to three things in the parameters of a call."""
    call = json.loads(json.dumps(call))
    p = call[0]
    for _ in range(dice.choice([1, 1, 2, 3])):
        # Without a field, or with a value of another kind, a block isn't read at all, so that comes seldom.
        way = dice.choice([0, 1, 2] + [3, 4, 5, 6, 7, 8, 9, 10, 11] * 3)
        name = dice.choice(list(p))
        sent, gifts = p.get("transactions"), p.get("withdrawals")
        if way == 0:
            p[name] = odd(dice)
        elif way == 1:
            p[name] = p[dice.choice(list(p))]
        elif way == 2:
            del p[name]
        elif way == 3 and isinstance(p[name], str) and len(p[name]) > 3:
            at = dice.randrange(2, len(p[name]))
            p[name] = p[name][:at] + dice.choice("0123456789abcdefxg") + p[name][at + 1 :]
        elif way == 4 and isinstance(p[name], str) and 3 <= len(p[name]) <= 18:
            try:
                p[name] = hex(max(0, int(p[name], 16) + dice.choice([-1, 1, 12, -1000, 1 << 32])))
            except ValueError:
                pass
        elif way in (5, 6, 7) and isinstance(sent, list) and sent:
            i = dice.randrange(len(sent))
            if isinstance(sent[i], str) and len(sent[i]) > 6:
                try:
                    sent[i] = spoil_encoded(dice, sent[i], True)
                except (ValueError, IndexError):
                    pass
        elif way == 8 and isinstance(sent, list):
            i, act = dice.randrange(len(sent) + 1), dice.randrange(3)
            if act == 0:
                del sent[i : i + 1]
            elif act == 1:
                sent.insert(i, dice.choice(others))
            else:
                dice.shuffle(sent)
        elif way == 9 and isinstance(gifts, list):
            if gifts and isinstance(one := dice.choice(gifts), dict) and one:
                key = dice.choice(list(one))
                one[key] = odd(dice, ["0x2", "0x" + "aa" * 20])
            else:
                gifts.append({"index": "0x0", "validatorIndex": "0x1", "address": "0x" + "ab" * 20, "amount": "0x1"})
        elif way == 10:
            i = dice.choice([1, 2, 3])
            if isinstance(call[i], list) and dice.randrange(4):
                if call[i] and dice.randrange(2):
                    call[i][dice.randrange(len(call[i]))] = odd(dice, ["0x01" + "11" * 31, "0x00", "0x0011", "0x01" + "22" * 76, "0x02" + "33" * 116])
                else:
                    call[i].append(odd(dice, ["0x01" + "11" * 31, "0x0011", "0x01" + "22" * 76]))
            else:
                call[i] = odd(dice, ["0x" + "12" * 32])
        elif way == 11 and isinstance(p.get("blockAccessList"), str) and len(p["blockAccessList"]) > 6:
            try:
                p["blockAccessList"] = spoil_encoded(dice, p["blockAccessList"], False)
            except (ValueError, IndexError):
                pass
    return call


def given(call):
    sums = Counter()
    for it in call[0]["withdrawals"]:
        sums[it["address"].lower()] += int(it["amount"], 16)
    return sums


def wrong_in(call, right):
    """What a valid block has that can't be. The order of transactions that don't depend on each other may be another one."""
    same = lambda a, b: a == b if isinstance(a, list) else a.lower() == b.lower()
    out = [name for name in FIXED if name in right[0] and not same(call[0][name], right[0][name])]
    if sorted(t.lower() for t in call[0]["transactions"]) != sorted(t.lower() for t in right[0]["transactions"]):
        out.append("transactions")
    if given(call) != given(right):
        out.append("withdrawals")
    # Blob hashes follow from the transactions in their order.
    if sorted(call[1]) != sorted(right[1]):
        out.append("blob hashes")
    if [r.lower() for r in call[3]] != [r.lower() for r in right[3]]:
        out.append("requests")
    return out


def send(client, call):
    body = {"jsonrpc": "2.0", "id": 1, "method": chains.method_of(call) if isinstance(call[0], dict) else "engine_newPayloadV4", "params": call}
    status, answer = client.engine.post(json.dumps(body))
    said = json.loads(answer)
    if status != 200 or "result" not in said and said.get("error", {}).get("code") in (None, -32603):
        raise chains.Wrong("status %d: %s" % (status, answer[:300]))
    return said["result"]["status"] if "result" in said else "error %d" % said["error"]["code"]


def play(program, count, seed, path, folder):
    tree, dice, counts = chains.Tree(path), random.Random("%s %d" % (path, seed)), Counter()
    client = chains.Client("ethblood", program, chains.write_genesis(tree, folder), folder + "/data")
    assert client.start(), client.said
    others = [t for k in tree.valid if tree.blocks[k]["call"] for t in tree.blocks[k]["call"][0]["transactions"]]
    call = None
    try:
        for key in tree.valid:
            right = tree.blocks[key]["call"]
            if not right:
                continue
            for _ in range(count):
                call = spoil(dice, right, others)
                if call == right:
                    continue
                if dice.randrange(8):
                    try:
                        call[0]["blockHash"] = chains.hash_of(call)
                    except Exception:  # It can't be read, and the client has to say so.
                        pass
                said = send(client, call)
                counts[said] += 1
                if said == "VALID" and (found := wrong_in(call, right)):
                    raise chains.Wrong("a block made of number %s is valid with another %s" % (tree.blocks[key]["number"], ", ".join(found)))
            call = right
            if (said := send(client, right)) != "VALID":
                raise chains.Wrong("the right block %s is %s after that" % (tree.blocks[key]["number"], said))
            state = {"headBlockHash": key, "safeBlockHash": chains.hexed(bytes(32)), "finalizedBlockHash": chains.hexed(bytes(32))}
            client.engine("engine_forkchoiceUpdatedV3", state, None)
    except (chains.Wrong, OSError, ValueError, KeyError, chains.drive.http.client.HTTPException) as why:
        time.sleep(0.5)
        with open("damaged-%d.json" % seed, "w") as f:
            json.dump(call, f)
        ended = client.process.poll()
        return counts, "%s: %s; the client %s. The last call is in damaged-%d.json. %s" % (type(why).__name__, why, "runs" if ended is None else "ended with %d" % ended, seed, client.tail()[-600:])
    finally:
        client.end(signal.SIGKILL)
    return counts, None


def play_blobs(program, count, seed, folder):
    dice, counts = random.Random("blobs %d" % seed), Counter()
    client = drive.Client(program, folder)
    right = drive.with_blobs(0, 2)
    data = raw(right)
    parts = chains.parts_of(data[1:])
    own = hexed(drive.keccak(b"\x03" + rlp(parts[0])))
    sent = None
    try:
        for _ in range(count):
            way = dice.randrange(10)
            if way == 0:
                sent = hexed(spoil_bytes(dice, data))
            else:
                i = 0 if way < 4 else dice.randrange(len(parts))
                sent = hexed(b"\x03" + rlp([spoil_parts(dice, it) if i == k else it for k, it in enumerate(parts)]))
            if sent == right:
                continue
            # The engine port reads it in the client itself.
            out = client.engine.full("eth_sendRawTransaction", sent)
            if "result" in out:
                raise chains.Wrong("the pool has taken a damaged one, %s" % out["result"])
            if out["error"]["code"] == -32603:
                raise chains.Wrong(str(out)[:300])
            counts[out["error"]["message"].split(":")[0][:50]] += 1
        out = client.engine.full("eth_sendRawTransaction", right)
        if out.get("result") != own:
            raise chains.Wrong("the right one isn't taken after that: %s" % str(out)[:300])
    except (chains.Wrong, OSError, ValueError, KeyError, drive.http.client.HTTPException) as why:
        with open("damaged-%d.json" % seed, "w") as f:
            json.dump(sent, f)
        return counts, "%s: %s. The last one is in damaged-%d.json" % (type(why).__name__, why, seed)
    finally:
        client.kill()
    return counts, None


def main():
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    program, count, seed, failed = os.path.abspath(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), 0
    for path in sys.argv[4:]:
        with tempfile.TemporaryDirectory() as folder:
            counts, wrong = play_blobs(program, count, seed, folder) if path == "blobs" else play(program, count, seed, path, folder)
        failed += wrong is not None
        print("%-7s %s: %d damaged, %s%s" % ("FAILED" if wrong else "ok", os.path.basename(path), sum(counts.values()), dict(counts), "\n        " + wrong if wrong else ""), flush=True)
    sys.exit(failed > 0)


if __name__ == "__main__":
    main()
