#!/usr/bin/env python3
"""Takes a real ethblood with a large made state through a long chain, as a consensus client does, and kills it now and then.

    bigstate make FOLDER GENESIS ACCOUNTS SLOTS SEED
    bigstate blocks COPY GENESIS ACCOUNTS SLOTS SEED COUNT FILE
    tools/big-chain.py ./ethblood FOLDER FILE ACCOUNTS SLOTS_OF_THE_LARGEST [--every 100] [--kills 5] [--readers 2] [--pause 0]
        [--old BLOCKS,SLACK,IN_FILE] [--genesis FILE] [--next ETHBLOOD --next-after 1]

GENESIS is apps/ethblood/amsterdam-genesis.json, whose third block is the first one of Amsterdam, unless `--genesis` names another one.
With `--next`, another version of the client goes on with the folder after that kill, and stays until the end. It says how many files of the
database have a filter without a key of its own, which are those from before format 7.
With `--old` the client keeps only so many blocks (its own `--test-history`), so that blocks get packed and given up on the way.

Meanwhile readers ask for balances and slots at random places, and for older blocks with their receipts. After each EVERY blocks it says how long blocks and answers took, how
much memory and disk the client uses, and how much it has written. After a kill the client has to have the last chosen head. At the end
it compares balances with their proofs, looks for all blocks that have to be there with their receipts and lists of accesses, and lets the client examine everything. It fails if anything is wrong; times it only shows.
"""
import argparse
import atexit
import os
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive
from drive import ZERO, Port, hexed

BASE = 0xB1 << 152


def parts(raw):
    """What is in an RLP list: bytes for each string, and whole items for lists in it"""

    def item(at):
        first = raw[at]
        if first < 0x80:
            return at, at + 1, False  # The byte itself
        many = first - (0x80 if first < 0xC0 else 0xC0)
        start = at + 1
        if many > 55:
            start = at + 1 + many - 55
            many = int.from_bytes(raw[at + 1 : start], "big")
        return start, start + many, first >= 0xC0

    at, end, _ = item(0)
    out = []
    while at < end:
        start, after, is_list = item(at)
        out.append(raw[at if is_list else start : after])
        at = after
    return out


def payload(block, accesses):
    """A block as `engine_newPayloadV4` wants it, or V5 if it has a list of accesses, and its parent's beacon root"""
    head, sent, _, returned = parts(block)
    h = parts(head)
    number = lambda b: hex(int.from_bytes(b, "big"))
    names = [("parentHash", 0), ("feeRecipient", 2), ("stateRoot", 3), ("receiptsRoot", 5), ("logsBloom", 6), ("extraData", 12), ("prevRandao", 13)]
    counts = [("blockNumber", 8), ("gasLimit", 9), ("gasUsed", 10), ("timestamp", 11), ("baseFeePerGas", 15), ("blobGasUsed", 17), ("excessBlobGas", 18)]
    out = {name: hexed(h[i]) for name, i in names} | {name: number(h[i]) for name, i in counts}
    out["blockHash"] = hexed(drive.keccak(head))
    out["transactions"] = [hexed(t) for t in parts(sent)]
    out["withdrawals"] = [
        {"index": number(w[0]), "validatorIndex": number(w[1]), "address": hexed(w[2]), "amount": number(w[3])}
        for w in map(parts, parts(returned))
    ]
    if accesses:
        out |= {"blockAccessList": hexed(accesses), "slotNumber": number(h[22])}
    return out, hexed(h[19])


def read_blocks(path):
    raw, at, out = open(path, "rb").read(), 0, []
    while at < len(raw):
        size = int.from_bytes(raw[at : at + 8], "big")
        out.append(raw[at + 8 : at + 8 + size])
        at += 8 + size
    return list(zip(out[::2], out[1::2]))


def spread(times):
    all = sorted(t * 1000 for t in times)
    if not all:
        return "none"
    at = lambda part: all[min(len(all) - 1, int(len(all) * part))]
    return "half under %.1f, 95 of 100 under %.1f, 99 under %.1f, longest %.1f ms" % (at(0.5), at(0.95), at(0.99), all[-1])


class Client(drive.Client):
    def __init__(self, program, folder, more, genesis):
        self.more = more
        super().__init__(program, folder, genesis)

    def start(self):
        engine, public, secret = drive.free_port(), drive.free_port(), self.folder + "/jwt.hex"
        begin = time.time()
        self.process = subprocess.Popen(
            [self.program, "--genesis", self.genesis, "--folder", self.folder, "--jwt-secret", secret]
            + ["--engine-port", str(engine), "--port", str(public)]
            + self.more,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        atexit.register(self.process.kill)
        self.said = []
        for line in self.process.stderr:
            self.said.append(line.strip())
            if "engine on" in line:
                break
        else:
            raise SystemExit("WRONG: the client doesn't start: " + " / ".join(self.said))
        for port in [engine, public]:
            while True:  # It says so just before it listens.
                try:
                    socket.create_connection(("127.0.0.1", port), 1).close()
                    break
                except ConnectionRefusedError:
                    if self.process.poll() is not None:
                        raise SystemExit("WRONG: the client ended at once: " + " / ".join(self.said))
                    time.sleep(0.005)
        self.started, self.told = time.time() - begin, len(self.said)
        threading.Thread(target=self.listen, args=(self.process.stderr,), daemon=True).start()
        self.key = bytes.fromhex(open(secret).read().strip().removeprefix("0x"))
        self.engine, self.public, self.number = Port(engine, self.key), Port(public), public

    def listen(self, lines):
        for line in lines:
            self.said.append(line.strip())

    def use(self):
        """Memory of its own, with files and at most, and what was read from the disk and written, all in MB"""
        read = lambda name: dict(line.split(":", 1) for line in open("/proc/%d/%s" % (self.process.pid, name)))
        s, io = read("status"), read("io")
        kb = lambda name: int(s[name].split()[0]) / 1000
        return kb("RssAnon"), kb("VmRSS"), kb("VmHWM"), int(io["read_bytes"]) / 1e6, int(io["write_bytes"]) / 1e6


def on_disk(folder):
    """MB of the database, how many tables that are, MB of the blocks beside it, and how many files these have, new and packed"""
    sizes, names = [0, 0], [[], []]
    for i, at in enumerate([folder + "/state", folder + "/state/history"]):
        names[i] = os.listdir(at) if os.path.isdir(at) else []
        for name in names[i]:
            try:
                sizes[i] += os.path.getsize(at + "/" + name) if name != "history" else 0
            except FileNotFoundError:
                pass  # It was merged or packed meanwhile.
    count = lambda of, end: sum(n.endswith(end) for n in of)
    return sizes[0] / 1e6, count(names[0], ".sst"), sizes[1] / 1e6, count(names[1], ".raw"), count(names[1], ".old")


def tell_more(client):
    """What the client has said since its start, such as that a block had to wait for the disk"""
    for line in client.said[client.told :]:
        print("  the client said: " + line, flush=True)
    client.told = len(client.said)


def without_key(folder):
    """How many files of the database have a filter without a key of its own (`FLAG_KEYED_FILTER` in vendor/kv), and how many there are"""
    count = old = 0
    for name in os.listdir(folder + "/state"):
        if not name.endswith(".sst"):
            continue
        try:
            with open(folder + "/state/" + name, "rb") as f:
                if os.fstat(f.fileno()).st_size > 120:
                    f.seek(-120, 2)
                    count, old = count + 1, old + (not f.read(16)[12] & 8)
        except FileNotFoundError:
            pass
    return old, count


def main():
    p = argparse.ArgumentParser()
    for name in ["program", "folder", "blocks"]:
        p.add_argument(name)
    for name in ["accounts", "largest"]:
        p.add_argument(name, type=int)
    for name, value in [("--every", 100), ("--kills", 0), ("--readers", 2), ("--seed", 1), ("--most", 10**9)]:
        p.add_argument(name, type=int, default=value)
    p.add_argument("--pause", type=float, default=0, help="seconds to wait after each block")
    p.add_argument("--more", default="", help="more settings for the client")
    p.add_argument("--quick", action="store_true", help="don't let the client examine everything at the end, which takes long on a large state")
    p.add_argument("--genesis", default=drive.NEWER)
    p.add_argument("--next", default="", help="the program that goes on after a kill")
    p.add_argument("--next-after", type=int, default=1, help="after which kill")
    p.add_argument("--old", default="", help="how many blocks stay, how far behind the head old ones are, and how many are in a file")
    a = p.parse_args()
    dice = random.Random(a.seed)
    blocks = read_blocks(a.blocks)
    client = Client(os.path.abspath(a.program), a.folder, a.more.split() + (["--test-history", a.old] if a.old else []), a.genesis)
    begun_with = on_disk(a.folder)
    print("started in %.2f s with %.0f MB in %d tables. %s" % (client.started, *begun_with[:2], " / ".join(client.said[:-1])), flush=True)
    wrong, asked, over, lock = [], [], threading.Event(), threading.Lock()
    # The numbers of blocks that surely have to be here, with their hashes
    window, hashes = int(a.old.split(",")[0]) if a.old else 10**9, {}

    def looks_right(port, number):
        """Whether a block is here with its transactions and receipts"""
        block, given = port("eth_getBlockByNumber", hex(number), False), port("eth_getBlockReceipts", hex(number))
        return block["hash"] == hashes[number] and [it["transactionHash"] for it in given] == block["transactions"]
    turn, new_ones = [client.number], []

    def reader(seed):
        own, port, number = random.Random(seed), None, None
        while not over.is_set():
            if number != turn[0]:
                number = turn[0]
                port = Port(number) if number else None
            if not port:
                time.sleep(0.01)
                continue
            begin = time.time()
            try:
                kind, last = own.random(), len(new_ones) and new_ones[-1]
                if kind < 0.05 and last:
                    # The oldest ones may go while this asks.
                    at = own.randrange(max(new_ones[0], last - window + 20), last + 1)
                    if not looks_right(port, at):
                        wrong.append("a reader got another block %d" % at)
                        return
                elif kind < 0.5:
                    port("eth_getBalance", "0x%040x" % (BASE + own.randrange(a.accounts)), "latest")
                else:
                    k = int(2 ** (own.random() * 10)) - 1
                    slot = own.randrange(max(1, a.largest // (k + 1)))
                    port("eth_getStorageAt", "0x%040x" % (BASE + k), hex(slot), "latest")
                with lock:
                    asked.append(time.time() - begin)
            except AssertionError as e:
                wrong.append("a reader got %s" % e)
                return
            except Exception:
                number = -1  # The client was killed, or its port is a new one.
            time.sleep(0.002)

    for i in range(a.readers):
        threading.Thread(target=reader, args=(a.seed * 100 + i,), daemon=True).start()

    head = int(client.public("eth_blockNumber"), 16)
    number_of = lambda b: int.from_bytes(parts(parts(b[0])[0])[8], "big")
    wanted = [b for b in blocks if number_of(b) > head][: a.most]
    first, new_ones[:] = head + 1, []
    hashes[head] = client.public("eth_getBlockByNumber", hex(head), False)["hash"]
    kills = set(dice.sample(range(first, first + len(wanted)), min(a.kills, len(wanted))))
    new, chosen, whole, starts, peak = [], [], [[], [], []], [], 0
    since, disk, begin = client.use(), begun_with, time.time()
    i, sent, foreign, counted = 0, 0, [], 0
    while i < len(wanted) and not wrong:
        body, root = payload(*wanted[i])
        number = first + i
        if number in kills:
            kills.discard(number)
            # At any time while the block runs, or while it is chosen, or during the housekeeping after that
            threading.Timer(dice.random() * 0.4, client.process.send_signal, [signal.SIGKILL]).start()
            sent += 1
        try:
            t = time.time()
            status = client.engine("engine_newPayloadV5" if "blockAccessList" in body else "engine_newPayloadV4", body, [], root, [])
            t1 = time.time()
            if status["status"] != "VALID":
                wrong.append("block %d: %s" % (number, status))
                break
            hashes[number] = body["blockHash"]
            client.choose(body["blockHash"], safe=hashes.get(number - 32, ZERO), finalized=hashes.get(number - 64, ZERO))
            new.append(t1 - t)
            if t1 - t > 1:
                print("  block %d took %.1f s, until %.1f" % (number, t1 - t, time.time()), flush=True)
            chosen.append(time.time() - t1)
            new_ones.append(number)
            i, counted = i + 1, counted + 1
        except AssertionError as e:
            wrong.append("block %d: %s" % (number, e))
            break
        except Exception as e:
            turn[0] = None
            try:
                code = client.process.wait(30)
            except subprocess.TimeoutExpired:
                wrong.append("block %d: the client didn't answer: %r" % (number, e))
                break
            if code != -signal.SIGKILL:
                wrong.append("the client ended by itself with %s at block %d: %s" % (code, number, client.said[-3:]))
                break
            if len(starts) >= sent:
                foreign.append(number)  # This tool didn't do it. The system does, if there is a limit of memory.
                sent += 1
            tell_more(client)
            program = os.path.abspath(a.next) if a.next and len(starts) + 1 >= a.next_after else client.program
            if program != client.program:
                print("now the other version goes on. %d of %d tables have no key for their filter" % without_key(a.folder), flush=True)
            client = Client(program, a.folder, client.more, client.genesis)
            starts.append(client.started)
            at = int(client.public("eth_blockNumber"), 16)
            hash = client.public("eth_getBlockByNumber", hex(at), False)["hash"]
            print("killed at block %d. Started again in %.2f s with block %d. %s" % (number, client.started, at, " / ".join(client.said[:-1])), flush=True)
            # The block that ran just then may be here or not. All that was chosen before has to be. If the kill came while a batch was
            # written, the client says that blocks may be lost. That one was, and nobody had an answer for it.
            if at < number - 1 or hash != hashes.get(at, body["blockHash"]) or any(re.search("(is|are|was) lost", s) for s in client.said):
                wrong.append("after the kill at block %d the head is %d %s: %s" % (number, at, hash, client.said))
            turn[0] = client.number
            i = at + 1 - first
            since, counted = client.use(), 0
        if a.pause:
            time.sleep(a.pause)
        if len(new) >= a.every:
            now, grown = client.use(), on_disk(a.folder)
            with lock:
                answers = asked[:]
                asked.clear()
            peak = max(peak, now[2])
            if a.next:
                print("%d of %d tables have no key for their filter" % without_key(a.folder))
            count = len(new)
            print("block %d, %.0f s: new block: %s" % (first + i - 1, time.time() - begin, spread(new)))
            print("  its choice: %s" % spread(chosen))
            print("  %d answers to readers: %s" % (len(answers), spread(answers)))
            print("  memory %.0f MB of its own, %.0f with files, at most %.0f. Load %.1f" % (*now[:3], os.getloadavg()[0]))
            print(
                "  disk: %.0f MB in %d tables, and %.1f MB of blocks in %d new and %d packed files. %.0f and %.0f kB more for each block, %.1f MB read and %.1f MB written"
                # The system counts what a process reads and writes, so after a kill it's only that of the blocks since.
                % (*grown, *((grown[k] - disk[k]) * 1000 / count for k in (0, 2)), *((now[k] - since[k]) / max(counted, 1) for k in (3, 4))),
                flush=True,
            )
            for all, some in zip(whole, [new, chosen, answers]):
                all.extend(some)
            new, chosen, since, disk, counted = [], [], now, grown, 0
    over.set()
    if not wrong:
        ask, count = client.public, 0
        for _ in range(200):
            address = "0x%040x" % (BASE + dice.randrange(a.accounts))
            proof = ask("eth_getProof", address, [], "latest")
            count += (proof["balance"], proof["nonce"]) == (ask("eth_getBalance", address, "latest"), ask("eth_getTransactionCount", address, "latest"))
        print("%d of 200 accounts are the same with their proofs" % count)
        if count != 200:
            wrong.append("accounts differ from their proofs")
        last = first + i - 1
        here, gone = range(max(first, last - window + 1), last + 1), 0
        bad = [k for k in here if not looks_right(ask, k)]
        kept = 0
        for k in here:
            body = client.engine("engine_getPayloadBodiesByHashV2", [hashes[k]])[0]
            block, accesses = wanted[k - first]
            if body["transactions"] != [hexed(t) for t in parts(parts(block)[1])] or body["blockAccessList"] != (hexed(accesses) if accesses else None):
                bad.append(k)
            kept += bool(accesses)
        for k in range(first, here[0] if here else first):
            answer = ask.full("eth_getBlockByNumber", hex(k), False)
            gone += answer.get("error", {}).get("code") == 4444
            if "error" not in answer and answer["result"]["hash"] != hashes[k]:
                bad.append(k)
        print("%d blocks have to be here, and %d of them aren't right. Of the %d before them %d are gone. %d have a list of accesses" % (len(here), len(bad), len(hashes) - 1 - len(here), gone, kept))
        if bad:
            wrong.append("blocks that aren't right: %s" % bad[:10])
    tell_more(client)
    code = client.process.poll()
    if code is None:
        client.process.send_signal(signal.SIGTERM)
        try:
            code = client.process.wait(60)
        except subprocess.TimeoutExpired:
            wrong.append("the client doesn't end")
            client.kill()
        if not a.quick:
            args = [client.program, "--genesis", client.genesis, "--folder", a.folder, "--jwt-secret", a.folder + "/jwt.hex", *client.more]
            out = subprocess.run(args + ["--examine", "on"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            print("examined: " + out.stdout.strip().split("\n")[-1])
            if out.returncode:
                wrong.append("a look at everything finds a fault")
    print("%d blocks in %.0f s. New blocks: %s" % (i, time.time() - begin, spread(whole[0])))
    print("  readers: %s" % spread(whole[2]))
    ready = ", then ready in %.2f to %.2f s" % (min(starts), max(starts)) if starts else ""
    print("  %d kills%s. Memory at most %.0f MB. The disk has %.0f MB more, and %.0f MB of blocks. The client ended with %s" % (len(starts), ready, peak, on_disk(a.folder)[0] - begun_with[0], on_disk(a.folder)[2], code))
    if foreign:
        wrong.append("something else killed the client at blocks %s. Has it too little memory?" % foreign)
    for it in wrong:
        print("WRONG: " + it)
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
