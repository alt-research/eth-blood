#!/usr/bin/env python3
"""What does ethblood make of its files after a power cut, or if they don't belong together?

    tools/torn-store.py cuts ETHBLOOD COUNT [SEED]
    tools/torn-store.py branches ETHBLOOD COUNT [SEED]
    tools/torn-store.py kills ETHBLOOD COUNT [SEED]
    tools/torn-store.py logs ETHBLOOD COUNT [SEED]
    tools/torn-store.py mixed ETHBLOOD COUNT [SEED]
    tools/torn-store.py logs-branches|mixed-branches ETHBLOOD COUNT [SEED]

First a client builds a chain that goes over the fork to Amsterdam, with kills and starts on the way, and with small tables, so that the database saves and merges its
files all the time.

`cuts` has strace write down each call of the client that changes a file. From that it makes the folder as a disk could have it if
the power went away at some moment: what was synced is there, and of the rest any part, by pages or sectors, or all but one write
in the middle. The same goes for the names in a folder, of which any number of the last ones that weren't synced may be missing.
With `names`, any of those may be missing, and not only the last ones. No usual file system is so bad, but only that shows whether a
client leaves out the sync of a folder.

A client answers before a block is synced, so a cut may cost the last blocks. After each cut the client has to start, know the right
state, and go on with the next blocks. The last WINDOW blocks have to be there with their transactions and receipts, and older ones have to
be right or gone: the client keeps so few here, in files of 4, or of 16 if the seed is even, so that it packs some and gives some up on
the way. No block may be gone that was the head before a sync of the log and one of its own file began, if both ended before the cut: the
calls say so, not the client. At most 16 blocks may be gone (MOST_LOST), and at no call may more than that wait for a sync, whether a cut comes there or not.
The client has to say that something is lost if a write in the middle was missing and blocks are gone, and also if its note of what was
written last speaks of later blocks. If the note was lost with them, nobody can see that, so the lines count how often it said so. The
blocks are small: that no more than 64 MB wait is a test of pkg/store.

This needs Linux and strace, but no root and no disk of its own. What a drive loses although it has called it written isn't covered.

`branches` does the same with a chain that has them: after every third block or so the head goes one to three blocks back, gets up to one block
more on another branch, with other transactions, and comes back. So a cut can also leave the head on the other branch, or where they
part. The state has to be right there too, and the way back to the first branch has to work.

`kills` takes the folder of the same chain as it was between two calls, with all that was written until then, synced or not. That is what a
kill at that moment leaves. Each write takes up to 30 ms there. Most of the moments are at the answer to a block or to a choice of the head,
before the client has written anything more: it leaves some things for later (`pkg/store/late.blood`), and a kill finds out whether it
can do without them. The lines say how many kills came while something was left. Nothing that was chosen may be gone then, the client may not
say that something is, and it has to take the next block. Before that, `--examine on` has to find nothing wrong in a copy.

`logs` cuts off the end of one of the database's logs at any byte, or removes it, with everything else as it was at some moment. There can
be two: the older one while its table goes to a file, and a newer one for what comes meanwhile. The older one was on the disk before
anything went into the newer one, so if it isn't whole, the client has to refuse, and leave it as it is. If the newest one is cut or
gone, the client has to say that something is lost if it is, wherever the cut is. It starts, unless its list of files says that the log
goes on.

The log also says when an older block has moved to another file. If a log is cut that was synced, the older place counts again, so the file
there may not be gone: the blocks have to be there and right here too.

`mixed` puts files of two moments together, or changes two files. Then the client may refuse to start if it says why, and it may
come back with an older head. What it may never do is to give a wrong answer or to call a right block invalid.

`logs-branches` and `mixed-branches` do the same with the chain of `branches`. So a log can end where the head has just gone back, and files
from before that can lie beside those from after it.

With FIRST=ETHBLOOD, another version of the client writes the files until the first start is over, which are the first 12 or 28 blocks. The other
one goes on with them. So most of the first cuts and kills leave a folder of the older version, and later ones one with files of both.

THREADS says how many clients run at once (8). The end is 1 if anything was wrong, and KEEP=1 keeps the folders of such cases.
"""
import bisect
import collections
import concurrent.futures
import functools
import glob
import http.client
import itertools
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
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from drive import NEWER as GENESIS, ZERO, Client, Port, free_port, hexed, keccak, transaction

ME = "0x7e5f4552091a69125d5dfcb7b8c2659029395bdf"
SLOTS = (1, 40, 77, 400)
# For i from 40 to 1: slot i * input becomes i + the number of the block
WRITER = bytes.fromhex("60285b8043018160003502556001900380600257" + "00")
CREATE = b"\x60" + bytes([len(WRITER)]) + b"\x80\x60\x09\x5f\x39\x5f\xf3" + WRITER
CALLS = "openat,creat,write,pwrite64,writev,pwritev,pwritev2,fsync,fdatasync,rename,renameat,renameat2,unlink,unlinkat,rmdir"
CALLS += ",mkdir,mkdirat,ftruncate,truncate,fallocate,close,lseek,dup,dup2,dup3,link,linkat,copy_file_range,sendfile"
# These say which thread belongs to which process.
STARTS = "clone", "clone3", "fork", "vfork"
CALLS += "," + ",".join(STARTS)


# How many blocks the client keeps at least
WINDOW = 20


def history(seed):
    """That, how far behind the head a file has to be before it is packed, and how many blocks are in one. With 4, some file gets old all the
    time. But each time the client syncs what it notes about that, and all before it. So with 16 a missing sync elsewhere shows sooner."""
    return "%d,5,%d" % (WINDOW, 4 if seed % 2 else 16)


HISTORY = history(1)


# How long a sync of the log takes longer than on this disk, in microseconds, for each of the four starts
DELAYS = 0, 100_000, 700_000, 3_000_000
# The same for each write where the program is killed. What the client leaves for later would be there before anybody can ask for the next thing.
WRITES = 0, 2_000, 10_000, 30_000


class Quiet(Client):
    """A client that writes its news into a file, with small tables, and maybe under strace. Its first two blocks are of Osaka, the others of
    Amsterdam, with lists of accesses."""

    calls, delay, tables, slow = None, 0, 20_000, 0
    amsterdam, gas_target = json.load(open(GENESIS))["config"]["amsterdamTime"], 60_000_000

    def start(self):
        engine, public, secret = free_port(), free_port(), self.folder + "/jwt.hex"
        args = [self.program, "--genesis", self.genesis, "--folder", self.folder + "/data", "--jwt-secret", secret]
        args += ["--engine-port", str(engine), "--port", str(public), "--test-tables", str(self.tables), "--test-history", HISTORY]
        if self.calls:
            # With a slow disk, more blocks wait for their sync.
            held = ["-e", "inject=fdatasync:delay_enter=%d" % self.delay] if self.delay else []
            held += ["-e", "inject=pwrite64:delay_enter=%d" % self.slow] if self.slow else []
            args = ["strace", *held, "-f", "-qq", "-ttt", "-T", "-xx", "-s", "1000000000", "-e", "trace=" + CALLS, "-o", self.calls] + args
        with open(self.folder + "/said.txt", "w") as said:
            self.process = subprocess.Popen(args, stderr=said, stdout=said)
        until = time.time() + 60
        while True:
            if self.process.poll() is not None:
                raise SystemError(self.said())
            try:
                # The client opens both at the same time, so either can be the later one.
                for port in (engine, public):
                    socket.create_connection(("127.0.0.1", port), timeout=5).close()
                break
            except ConnectionRefusedError:
                assert time.time() < until, "it doesn't open its ports"
                time.sleep(0.02)
        self.key = bytes.fromhex(open(secret).read().strip().removeprefix("0x"))
        self.engine, self.public = Port(engine, self.key), Port(public)

    def said(self):
        return open(self.folder + "/said.txt").read()

    def stop(self, how):
        pid = self.process.pid
        if self.calls:
            pid = int(open("/proc/%d/task/%d/children" % (pid, pid)).read().split()[0])
            if how == signal.SIGKILL:
                # It stops first, so that no call is halfway at the end: strace couldn't say whether that one did anything.
                os.kill(pid, signal.SIGSTOP)
                still = 0
                while still < 5:
                    time.sleep(0.05)
                    states = [open(it).read().rsplit(")", 1)[1].split()[0] for it in glob.glob("/proc/%d/task/*/stat" % pid)]
                    still = still + 1 if set(states) <= {"t", "T"} else 0
        os.kill(pid, how)
        self.process.wait()


def give(client, built):
    """Hands a block to the client, and gives the whole answer."""
    given = [built["executionPayload"], built["hashes"], built["root"], built["executionRequests"]]
    return client.engine.full("engine_newPayloadV5" if "blockAccessList" in given[0] else "engine_newPayloadV4", *given)


def state_of(client):
    """What the client says of a few things at its head, and None for an error"""
    ask = [client.public.full("eth_getBalance", ME, "latest")]
    ask += [client.public.full("eth_getStorageAt", client.contract, hex(k), "latest") for k in SLOTS]
    return [it.get("result") for it in ask]


def differs(client, state):
    for got, right in zip(state_of(client), state):
        if got is not None and got != right:
            return "%s and not %s" % (got, right)
    return ""


def look_at_all(program, folder):
    """What `--examine on` finds wrong, or nothing"""
    args = [program, "--genesis", GENESIS, "--folder", folder + "/data", "--jwt-secret", folder + "/jwt.hex", "--test-history", HISTORY]
    out = subprocess.run(args + ["--examine", "on"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return re.sub(r"/\S+|\d+", "#", out.stdout.strip())[-110:] if out.returncode else ""


class Chain:
    """Blocks with their payloads, and what is true after each. `after` is called after each of them. With `forks` there are other branches."""

    def __init__(self, client, count, dice, after, forks=False):
        self.blocks, self.at = [], {}
        # Blocks of other branches: which block of ours is the last before the branch, their number, and what is true there
        self.aside = {}
        # Each choice of a head in turn: which block, when the client had said yes, and whether it was a new one
        self.choices = []
        # When each block had its answer
        self.valid = []
        # The account's nonce after each block, and how much more the last transaction with a nonce has paid than the first one
        nonces, self.times = [], {}
        head, time_of = client.first()
        client.public("eth_sendRawTransaction", transaction(0, b"", data=CREATE, gas=300_000))
        nonce = 1
        for i in range(count):
            for _ in range(dice.randrange(1, 5)):
                to = bytes.fromhex(self.contract[2:]) if i and dice.random() < 0.7 else dice.randbytes(20)
                data = dice.randrange(1, 40).to_bytes(32, "big")
                client.public("eth_sendRawTransaction", transaction(nonce, to, 0, data, 10_000_000 if i else 30_000))
                nonce += 1
            time_of += 12
            built = client.build(head, time_of)
            self.valid.append(time.time())
            head = built["executionPayload"]["blockHash"]
            safe = self.blocks[-1][0] if self.blocks else ZERO
            # To check a final block that is named, the client looks into the database, and so the state after the block gets there first.
            client.choose(head, safe=safe, finalized=self.blocks[-5][0] if i >= 5 and dice.random() < 0.4 else ZERO)
            told = time.time()
            if i == 0:
                raw = bytes.fromhex(built["executionPayload"]["transactions"][0][2:])
                self.contract = client.public("eth_getTransactionReceipt", hexed(keccak(raw)))["contractAddress"]
                client.contract = self.contract
            self.at[head] = i
            self.blocks.append((head, built, state_of(client), told))
            self.choices.append((head, told, True))
            nonces.append(nonce)
            if forks and i > 4 and dice.random() < 0.35:
                self.fork(client, i, dice, nonces, time_of)
            after(i)

    def fork(self, client, i, dice, nonces, time_of):
        """Goes back from block `i`, on another branch, and back to block `i`."""
        back = dice.randrange(1, 4)
        start, many = i - back, dice.randrange(1, back + 2)
        head, finalized = self.blocks[start][0], self.blocks[i - 5][0] if dice.random() < 0.4 else ZERO
        client.choose(head, finalized=finalized)
        self.choices.append((head, time.time(), False))
        assert state_of(client) == self.blocks[start][2], "going back leads to another state"
        # No more of them than the first branch has, or some would still wait for a block when it goes on.
        last = nonces[i]
        for k in range(many):
            # The client puts all that waits into a block, also what the first branch had.
            nonce = int(client.public("eth_getTransactionCount", ME, "latest"), 16)
            while nonce < last and dice.random() < 0.7:
                # The client has the one from the first branch waiting again, so this one has to pay more.
                self.times[nonce] = 2 * self.times.get(nonce, 1)
                data = dice.randrange(1, 40).to_bytes(32, "big")
                client.public("eth_sendRawTransaction", transaction(nonce, bytes.fromhex(self.contract[2:]), 0, data, 10_000_000, times=self.times[nonce]))
                nonce += 1
            built = client.build(head, time_of - 12 * back + 12 * k + 13)
            self.valid.append(time.time())
            head = built["executionPayload"]["blockHash"]
            client.choose(head, finalized=finalized)
            self.choices.append((head, time.time(), True))
            self.aside[head] = start, start + k + 2, state_of(client)
        client.choose(self.blocks[i][0], safe=self.blocks[i - 1][0], finalized=finalized)
        self.choices.append((self.blocks[i][0], time.time(), False))
        assert state_of(client) == self.blocks[i][2], "the way back leads to another state"

    def judge(self, program, folder, more, until=None):
        """Starts a client on a folder. Gives what became of it, and which choice its head is, or None. `until` is the last one that the
        client can know. If a block was chosen twice, the later choice counts."""
        client = Quiet.__new__(Quiet)
        client.program, client.folder, client.genesis, client.contract = program, folder, GENESIS, self.contract

        def end():
            why = client.said().strip().split("\n")[-1]
            if not why or "panic" in why:
                return "WRONG: it stops without a reason", None
            return "doesn't start: " + re.sub(r"/\S+|[0-9a-f]{6,}|\d+", "#", why)[:110], None

        try:
            try:
                client.start()
                return self.judge_running(client, more, until)
            except SystemError:
                return end()
            except (OSError, http.client.HTTPException) as why:
                # It can end just after its ports are open.
                time.sleep(1)
                return ("no answer: %r" % why, None) if client.process.poll() is None else end()
        finally:
            if hasattr(client, "process"):
                client.kill()

    def judge_running(self, client, more, until):
        now = client.public.full("eth_getBlockByNumber", "latest", False).get("result")
        if not now:
            return "an error for its head", None
        known = [k for k, it in enumerate(self.choices) if it[0] == now["hash"] and (until is None or k <= until)]
        if not known and now["number"] != "0x0":
            return "WRONG: a head that nobody has chosen", None
        first = known[-1] if known else -1
        if now["hash"] in self.aside:
            i, number, state = self.aside[now["hash"]]
        else:
            i = self.at.get(now["hash"], -1)
            number, state = i + 1, self.blocks[i][2] if i >= 0 else None
        if int(now["number"], 16) != number:
            return "WRONG: another number of its head", first
        if state and differs(client, state):
            return "WRONG: another state at its head: " + differs(client, state), first
        errors = 0
        for k in range(i + 1, min(i + 1 + more, len(self.blocks))):
            head, built, _, _ = self.blocks[k]
            answer = give(client, built)
            if "error" in answer:
                return "a payload gets an error", first
            if answer["result"]["status"] == "INVALID":
                return "WRONG: a right block is invalid: " + str(answer["result"]), first
            if answer["result"]["status"] != "VALID":
                return "a payload gets " + answer["result"]["status"], first
            final = self.blocks[k - 5][0] if k >= 5 else ZERO
            state = {"headBlockHash": head, "safeBlockHash": final, "finalizedBlockHash": final}
            if "error" in client.engine.full("engine_forkchoiceUpdatedV3", state, None):
                return "a choice gets an error", first
            if differs(client, self.blocks[k][2]):
                return "WRONG: another state after the next blocks: " + differs(client, self.blocks[k][2]), first
            i = k
        # Some older ones, and all that have to be there
        for k in sorted({*range(0, i + 1, max(1, i // 8)), *range(max(0, i + 1 - WINDOW), i + 1)}):
            must, own = k + WINDOW > i, self.blocks[k]
            answer = client.public.full("eth_getBlockByNumber", hex(k + 1), False)
            if "error" in answer or not answer["result"]:
                errors += must
            elif answer["result"]["hash"] != own[0]:
                return "WRONG: another block %d" % (k + 1), first
            sent = own[1]["executionPayload"]["transactions"]
            answer = client.public.full("eth_getTransactionReceipt", hexed(keccak(bytes.fromhex(sent[-1][2:]))))
            if "error" in answer or not answer["result"]:
                errors += must
            elif (answer["result"]["blockHash"], int(answer["result"]["transactionIndex"], 16)) != (own[0], len(sent) - 1):
                return "WRONG: another receipt in block %d" % (k + 1), first
        # The same as payloads, with their lists of accesses
        recent = range(max(0, i + 1 - WINDOW), i + 1)
        answer = client.engine.full("engine_getPayloadBodiesByHashV2", [self.blocks[k][0] for k in recent])
        errors += "error" in answer
        for k, body in zip(recent, answer.get("result") or []):
            sent = self.blocks[k][1]["executionPayload"]
            errors += body is None
            if body and (body["transactions"], body["blockAccessList"]) != (sent["transactions"], sent.get("blockAccessList")):
                return "WRONG: another body or list of accesses of block %d" % (k + 1), first
        client.kill()
        fault = look_at_all(client.program, client.folder)
        if fault:
            return "goes on, but a look at everything finds a fault: " + fault, first
        return "an error for an older block" if errors else "all right", first

    def number(self, choice):
        """The number of the block that was chosen then"""
        head = self.choices[choice][0] if choice >= 0 else None
        return self.aside[head][1] if head in self.aside else self.at.get(head, -1) + 1

    def new_ones(self, after, last):
        """How many new blocks the choices after one have, up to another one"""
        return sum(is_new for _, _, is_new in self.choices[after + 1 : last + 1])


class File:
    def __init__(self, folder=False):
        # What is safe, and the changes since then. A folder has names, and a file has bytes.
        self.is_folder, self.safe, self.later = folder, {} if folder else b"", []
        # How many changes are safe
        self.done = 0

    def with_changes(self, count):
        """What is there after the first `count` changes"""
        if self.is_folder:
            out = dict(self.safe)
            for old, new, what in self.later[:count]:
                if old is not None:
                    out.pop(old, None)
                if new is not None:
                    out[new] = what
            return out
        out = bytearray(self.safe)
        for at, data in self.later[:count]:
            if data is None:
                out = out[:at] + bytes(max(0, at - len(out)))
            else:
                out += bytes(max(0, at - len(out)))
                out[at : at + len(data)] = data
        return bytes(out)

    def sync(self, count):
        self.safe = self.with_changes(count)
        self.done += count
        del self.later[:count]


class Disk:
    """The files below a folder as the calls leave them, with what is certainly on the disk"""

    def __init__(self, top):
        self.top, self.root, self.open, self.unknown = top, File(True), {}, collections.Counter()
        # How many files have got a hole
        self.holes = 0
        # How many files with old blocks have come, and how many files with blocks have gone
        self.packed, self.gone = 0, 0
        # What the client is about to do with old blocks. Each is a step in docs/DESIGN.md.
        self.step = ""

    def find(self, path):
        """The folder of a path and its name there, or nothing if it isn't one of ours"""
        if path != self.top and not path.startswith(self.top + "/"):
            return None, None
        parts, at = path[len(self.top) + 1 :].split("/") if path != self.top else [""], self.root
        for part in parts[:-1]:
            at = at.with_changes(len(at.later)).get(part) if at else None
        return at, parts[-1]

    def get(self, path):
        folder, name = self.find(path)
        if folder is None:
            return None
        return folder if name == "" else folder.with_changes(len(folder.later)).get(name)

    def take(self, name, args, result, began):
        """One call that is over. `began` has how many changes each file had when it began."""
        text = [bytes.fromhex(s.replace("\\x", "")) for s in re.findall(r'"((?:\\x[0-9a-f]{2})*)"', args)]
        path = text[0].decode() if text and name not in ("write", "pwrite64", "writev", "pwritev", "pwritev2") else ""
        numbers = [int(n) for n in re.findall(r"(?<![\w.])-?\d+(?![\w.])", re.sub(r'"[^"]*"(?:\.\.\.)?', "", args))]
        if name in ("openat", "creat"):
            here = self.get(path)
            if here is None:
                folder, short = self.find(path)
                if folder is None:
                    return self.open.pop(result, None)
                assert "O_CREAT" in args, args
                here = File()
                if path.endswith(".tmp") and "/history/" in path:
                    self.step = "a file is written with packed blocks"
                folder.later.append((None, short, here))
            elif "O_TRUNC" in args:
                here.later.append((0, None))
            self.open[result] = [here, len(here.with_changes(len(here.later))) if "O_APPEND" in args else 0]
        elif name in ("mkdir", "mkdirat"):
            if path == self.top:
                return
            folder, short = self.find(path)
            if folder is not None:
                folder.later.append((None, short, File(True)))
        elif name in ("rename", "renameat", "renameat2"):
            (old, a), (new, b) = self.find(path), self.find(text[1].decode())
            if old is not None or new is not None:
                assert old is new, "a rename from folder to folder"
                old.later.append((a, b, self.get(path)))
                self.packed += b.endswith(".old")
                if b.endswith(".old"):
                    self.step = "it has its name, but the folder has no sync"
        elif name in ("unlink", "unlinkat", "rmdir"):
            folder, short = self.find(path)
            if folder is not None:
                folder.later.append((short, None, None))
                self.gone += short.endswith((".raw", ".old"))
                if short.endswith((".raw", ".old")):
                    self.step = "a file has gone, and the folder has no sync"
        elif numbers and numbers[0] in self.open:
            here = self.open[numbers[0]]
            if name == "close":
                del self.open[numbers[0]]
            elif name in ("fsync", "fdatasync"):
                here[0].sync(min(began.get(id(here[0]), 0), len(here[0].later)))
                if here[0] is self.get(self.top + "/data/state/history"):
                    # A new file for new blocks also needs such a sync.
                    if self.step.startswith("it has"):
                        self.step = "the rows change, and both files are there"
                    elif self.step.startswith("a file has gone"):
                        self.step = ""
                # What others have counted must stay right.
                return here[0]
            elif name == "pwrite64":
                here[0].later.append((numbers[-1], text[0][:result]))
            elif name in ("write", "writev"):
                here[0].later.append((here[1], b"".join(text)[:result]))
                here[1] += result
            elif name == "lseek":
                here[1] = result
            elif name == "ftruncate":
                here[0].later.append((numbers[-1], None))
            else:
                self.unknown[name] += 1
        elif name in ("truncate", "link", "linkat") and any(self.find(t.decode())[0] is not None for t in text):
            self.unknown[name] += 1

    def torn(self, here, dice, how):
        """What the disk could have of a file or a folder"""
        count = len(here.later)
        if how == "names" and here.is_folder:
            some = File(True)
            some.safe, some.later = here.safe, [it for it in here.later if dice.random() < 0.5]
            return some.with_changes(len(some.later))
        if how == "names":
            how = dice.choice(("none", "all", "some"))
        if how == "hole" and not here.is_folder:
            # The bytes of one write are missing, though the file is as long as it was.
            gone = dice.randrange(count - 1) if count > 1 else count
            some, holed = File(), [(at, data and bytes(len(data))) if i == gone else (at, data) for i, (at, data) in enumerate(here.later)]
            some.safe, some.later = here.safe, holed
            self.holes += count > 1
            return some.with_changes(count)
        if how == "none":
            count = 0
        elif how not in ("all", "hole"):
            count = dice.randint(0, count)
        new = here.with_changes(count)
        if here.is_folder or how in ("none", "all", "some", "hole"):
            return new
        old, size = here.safe, 4096 if how == "pages" else 512
        out = bytearray(new)
        for at in range(0, len(new), size):
            if dice.random() < 0.5:
                was = old[at : at + size]
                out[at : at + size] = was + bytes(len(out[at : at + size]) - len(was)) if len(was) < size else was
        if len(new) > len(old) and dice.random() < 0.3:
            del out[dice.randrange(len(old), len(new)) :]
        return bytes(out)

    def write(self, to, dice, how, here=None):
        os.makedirs(to)
        for name, what in self.torn(here or self.root, dice, how).items():
            if what.is_folder:
                self.write(to + "/" + name, dice, how, what)
            else:
                with open(to + "/" + name, "wb") as f:
                    f.write(self.torn(what, dice, how if how != "any" else dice.choice(("none", "all", "some", "pages", "sectors", "hole"))))

    def whole(self, here=None, before=""):
        out, here = {}, here or self.root
        for name, what in here.with_changes(len(here.later)).items():
            out |= self.whole(what, before + name + "/") if what.is_folder else {before + name: what.with_changes(len(what.later))}
        return out


def others_in(path):
    """The threads of all processes but the first one. The public port has a process of its own, whose files have the same numbers."""
    parts, begun = {}, {}  # Of each thread the one that has started it, and whether both are one process
    first = None
    for line in open(path):
        first = first or line.split(" ", 1)[0]
        if not re.match(r"\d+ +[\d.]+ (<\.\.\. )?(clone|clone3|fork|vfork)\b", line):
            continue
        pid, text = line.split(" ", 1)[0], line.rstrip("\n")
        if text.endswith("<unfinished ...>"):
            begun[pid] = text
            continue
        text = begun.pop(pid, "") + text if " resumed>" in text else text
        new = re.search(r"\) += (\d+)", text)
        if new:
            parts[new[1]] = pid, "CLONE_FILES" in text or "CLONE_THREAD" in text

    def is_own(pid):
        while pid != first:
            if pid not in parts:
                raise SystemError("nobody has started the thread " + pid)
            pid, is_same = parts[pid]
            if not is_same:
                return False
        return True

    return {pid for pid in parts if not is_own(pid)}


def calls_in(path):
    """The calls of the client in a file of strace, in the order of their ends, each with the time of its end and the name, and before that its
    begin. What the process of the public port does isn't there, since it has nothing to do with the folder."""
    begun, others = {}, others_in(path)
    for line in open(path):
        m = re.match(r"(\d+) +([\d.]+) (.*)\n", line)
        if not m or m[3].startswith(("---", "+++")) or m[1] in others:
            continue
        pid, now, text = m[1], float(m[2]), m[3]
        if re.match(r"(<\.\.\. )?(clone|clone3|fork|vfork)\b", text):
            continue
        if text.endswith("<unfinished ...>"):
            begun[pid] = text[: -len("<unfinished ...>")]
            yield now, "begin", pid, None
            # Another thread may get the same number for a file before this line has its end.
            if text.startswith("close("):
                yield now, "close", pid, (begun[pid][6:].strip(), 0)
            continue
        rest = re.match(r"<\.\.\. \w+ resumed>(.*)", text)
        if rest:
            text = begun.pop(pid) + rest[1]
            if text.startswith("close("):
                continue
        else:
            yield now, "begin", pid, None
            took = re.search(r" <([\d.]+)>$", text)
            now += float(took[1]) if took else 0
        call = re.match(r"(\w+)\((.*)\) += (-?\d+)", text)
        if call and int(call[3]) >= 0:
            yield now, call[1], pid, (call[2], int(call[3]))


def files_in(top):
    return {os.path.relpath(os.path.join(d, f), top): open(os.path.join(d, f), "rb").read() for d, _, fs in os.walk(top) for f in fs}


def tell(counts, wrong):
    for (kind, what), n in sorted(counts.items()):
        print("%6d  %-20s %s" % (n, kind, what))
    print("%d wrong" % wrong)
    return 1 if wrong else 0


def watched(program, dice, top, forks=False, slow=False):
    """A chain of 64 blocks, with all calls that made its files, and the moment of the first start's end"""
    client = Quiet.__new__(Quiet)
    os.mkdir(top + "/first")
    client.program, client.folder, client.genesis, client.calls = os.path.abspath(os.environ.get("FIRST") or program), top + "/first", GENESIS, top + "/calls0"
    delays, writes = dice.sample(DELAYS, len(DELAYS)), dice.sample(WRITES, len(WRITES)) if slow else [0] * len(DELAYS)
    # Each start gets twelve blocks, and the one with the slowest disk gets 28, so that more would wait there than may.
    ends = list(itertools.accumulate(28 if it == max(DELAYS) else 12 for it in delays))[:-1]

    def start():
        # A table that becomes a file has the log synced before. So there are few of them where many blocks shall wait, and none with
        # the slowest disk.
        client.delay, client.slow = delays.pop(0), writes.pop(0)
        client.tables = 20_000 if client.delay < 200_000 else 1_000_000 if client.delay < max(DELAYS) else 16_000_000
        client.start()

    start()
    logs, ready = [client.calls], time.time()

    def after(i):
        # Three times it ends and starts again, once in an orderly way.
        if i + 1 in ends:
            client.stop(signal.SIGTERM if i + 1 == ends[1] else signal.SIGKILL)
            client.calls = top + "/calls%d" % len(logs)
            logs.append(client.calls)
            client.program = program
            start()

    chain = Chain(client, 64, dice, after, forks)
    client.stop(signal.SIGKILL)
    return chain, logs, ready


def replay(logs, first):
    """The disk after each call, with its number, its time and whether it changed a name"""
    disk, seen = Disk(first), 0
    for log in logs:
        disk.open, began = {}, {}
        for now, name, pid, call in calls_in(log):
            if name == "begin":
                began[pid] = {id(here[0]): len(here[0].later) for here in disk.open.values()}
                continue
            synced = disk.take(name, *call, began.get(pid, {}))
            if synced:
                left = len(synced.later)
                for other in began.values():
                    other[id(synced)] = min(other.get(id(synced), 0), left)
            names = name.startswith(("rename", "unlink", "mkdir")) or "O_CREAT" in call[0]
            yield disk, seen, now, names
            seen += 1
    # Does the list of calls have everything? Then it leads to the same files.
    assert not disk.unknown, disk.unknown
    here, there = disk.whole(), files_in(first)
    # That one is mine.
    del there["said.txt"]
    # The process for other nodes writes the node's key, and what other processes do isn't in the list (`others_in`). It is the only such file.
    if "data/node.key" not in here:
        there.pop("data/node.key", None)
    differs = sorted(here.keys() ^ there.keys()) + ["%s: %d and %d bytes, from %d on" % (
        k, len(here[k]), len(there[k]), next((i for i, (a, b) in enumerate(zip(here[k], there[k])) if a != b), min(len(here[k]), len(there[k])))
    ) for k in sorted(here.keys() & there.keys()) if here[k] != there[k]]
    assert not differs, "strace has missed something: " + ", ".join(differs)


HEAD = 32


def logs_in(files):
    """The database's logs that have more than their heads, the oldest first"""
    return sorted(f for f, data in files.items() if re.fullmatch(r"data/state/wal-[0-9a-f]{8}\.log", f) and len(data) > HEAD)


def in_turns(jobs, finish):
    """Runs the jobs, many at once, and gives each to `finish` when it is done, in their order"""
    waiting = []
    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("THREADS", 8))) as pool:
        for job in jobs:
            waiting.append(pool.submit(*job))
            while len(waiting) > 32:
                finish(*waiting.pop(0).result())
        for it in waiting:
            finish(*it.result())


def note_of(folder):
    try:
        return last_noted(open(folder + "/data/state/last", "rb").read())
    except OSError:
        return None


def last_noted(data):
    """How far the client's note says that the database goes: the log and its last entry, or None"""
    best = None
    for at in (0, 512):
        words = [int.from_bytes(data[at + i : at + i + 8], "big") for i in range(0, 40, 8)]
        sum_of = 0xCBF29CE484222325
        for b in data[at : at + 32]:
            sum_of = (sum_of ^ b) * 0x100000001B3 % 2**64
        if len(data) >= at + 40 and sum_of == words[4] and (best is None or words[1:3] > best[1:3]):
            best = words
    return best and tuple(best[:2])


def says_so(folder):
    """Whether the client says that something is lost"""
    return re.search("lost|put aside|damaged", open(folder + "/said.txt").read()) is not None


def chosen_before(chain, now):
    return max([k for k, it in enumerate(chain.choices) if it[1] < now], default=-1)


MOST_LOST = 16


def plain(it, many):
    """What a log says after that many of its changes. Each of its sectors but the first begins with a byte of its own."""
    data = it.with_changes(many)
    return bytes(data[:512]) + b"".join(data[i + 1 : i + 512] for i in range(512, len(data), 512))


def choices_in(file):
    """The choices in the file `choices`, each with its number. What was there before stays until something is written over it, and then the
    numbers don't follow one another."""
    at, last = 0, None
    while at + 56 <= len(file):
        size, number = (int.from_bytes(file[at + i : at + i + 8], "big") for i in (0, 8))
        if size > 4096 or at + 56 + size > len(file) or last is not None and number != last + 1:
            return
        yield number, bytes(file[at + 56 : at + 56 + size])
        at, last = at + 56 + size, number


def logs_of(disk):
    """The logs of the client's database, the older one first"""
    data = disk.get(disk.top + "/data")
    folder = data and data.with_changes(len(data.later)).get("state")
    names = folder.with_changes(len(folder.later)) if folder else {}
    return [it for name, it in sorted(names.items()) if name.startswith("wal-")]


class Safe:
    """Which choices can't be lost anymore: those that were in the log before a sync of it began that has ended, and the same for the files
    in which blocks lie, and for the names of these. A choice can be answered while it is only in the file `choices`, which nobody syncs. It
    counts from when the log has it too."""

    def __init__(self, chain):
        self.told, self.waiting, self.last = [(bytes.fromhex(it[0][2:]) + chain.number(k).to_bytes(8, "big"), it[1]) for k, it in enumerate(chain.choices)], [], -1
        # How long each one could be lost after its answer, in seconds, and how many were only in that file at first
        self.times, self.aside, self.number = [], 0, 0
        # How many changes each log had before the call that comes now
        self.before = {}
        # The last choice that the log had when the client noted how far it goes, for each of its notes
        self.noted, self.changes = {}, None

    def look(self, disk, now):
        folder = disk.get(disk.top + "/data")
        folder = folder and folder.with_changes(len(folder.later)).get("state")
        names = folder.with_changes(len(folder.later)) if folder else {}
        logs = {id(it): it for name, it in names.items() if name.startswith("wal-")}
        if "history" in names:
            blocks = names["history"]
            logs |= {id(it): it for it in (blocks, *blocks.with_changes(len(blocks.later)).values())}
        own = [it for name, it in names.items() if name.startswith("wal-")]
        while self.told and self.told[0][1] < now:
            head, told = self.told.pop(0)
            record = names["choices"].with_changes(len(names["choices"].later)) if "choices" in names else b""
            # The choice begins with the head and its number, and the safe block follows.
            choice = None
            for number, batch in choices_in(record):
                if number > self.number:
                    self.number, at = number, batch.find(b"xh" + head)
                    choice = batch[at + 2 : at + 82] if at >= 0 else None
            self.waiting.append([[(it, it.done + self.needed(it)) for it in logs.values()], choice, told])
            place = self.place(own, choice) if choice else (own, 0)
            self.aside += place is None or place[1] > self.before.get(id(place[0]), 0)
        for it in self.waiting:
            place = self.place(own, it[1]) if it[1] else None
            if place:
                it[0].append(place)
                it[1] = None
        self.before = {id(it): it.done + len(it.later) for it in own}
        note = names.get("last")
        if note and self.changes != (id(note), note.done + len(note.later)):
            self.changes = id(note), note.done + len(note.later)
            in_log = self.last + len(list(itertools.takewhile(lambda it: not it[1], self.waiting)))
            self.noted.setdefault(last_noted(note.with_changes(len(note.later))), in_log)
        # A file goes only when all of it is in others, and those are safe.
        while self.waiting and not self.waiting[0][1] and all(id(it) not in logs or it.done >= many for it, many in self.waiting[0][0]):
            self.times.append(now - self.waiting.pop(0)[2])
            self.last += 1
        return self.last

    @staticmethod
    def needed(it):
        """How many of the changes that aren't safe have to be. A file that has only gone may come back."""
        return max((i + 1 for i, change in enumerate(it.later) if change[1] is not None), default=0) if it.is_folder else len(it.later)

    @staticmethod
    def place(logs, choice):
        """In which log a choice is, and how many of its changes have to be safe for that"""

        for it in logs:
            if choice in plain(it, len(it.later)):
                # A choice can be in two writes, one part in each.
                return it, it.done + next(i for i in range(len(it.later) + 1) if choice in plain(it, i))
        return None


def branches(program, count, dice, top):
    return cuts(program, count, dice, top, True)


def cuts(program, count, dice, top, forks=False):
    chain, logs, ready = watched(program, dice, top, forks)
    first = top + "/first"
    safe, calls, risky, most, steps = Safe(chain), [], [], 0, collections.defaultdict(list)
    for disk, seen, now, names in replay(logs, first):
        calls.append((now, names))
        steps[disk.step].append(seen)
        waiting = chain.new_ones(safe.look(disk, now), chosen_before(chain, now))
        if waiting > 0:
            risky.append(seen)
            most = max(most, waiting)
    # The first start makes all files in a few calls, so every fourth cut is there. Names change rarely, and that is where a fault of
    # their order would be, so another fourth is right before or after such a call. A third one is where blocks wait for their sync, or at a
    # step of the way of old blocks, each step as often as the others.
    total, early = len(calls), sum(1 for now, _ in calls if now < ready)
    changes, moments = [i for i, (_, names) in enumerate(calls) if names], collections.Counter()
    for i in range(count):
        near = min(max(dice.choice(changes) + dice.randrange(-2, 3), 0), total - 1)
        moments[dice.randrange(early) if i % 4 == 0 else near if i % 4 == 1 else dice.choice(steps[dice.choice(sorted(steps))]) if i % 8 == 2 else dice.choice(risky) if i % 8 == 6 and risky else dice.randrange(total)] += 1
    counts, wrong, two, gone, number = collections.Counter(), 0, collections.Counter(), collections.Counter(), 0
    where, heads = collections.Counter(), collections.Counter()
    noted = safe.noted

    def one(number, how, had, safe, is_holed):
        note = note_of(top + "/cut%d" % number)
        # The next choice may have been in the log already, although the client hadn't said so.
        what, first = chain.judge(program, top + "/cut%d" % number, 6, had + 1)
        if first is None:
            return number, how, what, 0, False
        speaks = says_so(top + "/cut%d" % number)
        if first < safe:
            what += ", but %d choices are gone that had been synced" % (safe - first)
        elif chain.new_ones(first, had) > MOST_LOST:
            what += ", but %d blocks are gone" % chain.new_ones(first, had)
        elif had > first and is_holed and not speaks:
            what += ", but blocks are gone behind a hole, and it says nothing"
        elif note is not None and noted[note] > first and not speaks:
            what += ", but by its note the log had %d more choices, and it says nothing" % (noted[note] - first)
        elif what == "all right" and had > first:
            what += ", without the last blocks" + (", as it says" if speaks else "")
        heads["on another branch" if first >= 0 and chain.choices[first][0] in chain.aside else "on the first branch"] += 1
        return number, how, what, chain.new_ones(first, had), what.startswith("all right") and ", but" not in what

    def jobs():
        nonlocal number
        safe = Safe(chain)
        for disk, seen, now, _ in replay(logs, first):
            sure = safe.look(disk, now)
            for _ in range(moments[seen]):
                how = dice.choice(("none", "all", "some", "pages", "sectors", "hole", "hole", "names", "names", "any", "any", "any"))
                folder = top + "/cut%d" % number
                where[disk.step or "nothing happens with old blocks"] += 1
                disk.holes = 0
                disk.write(folder, dice, how)
                files = files_in(folder)
                both = [f for f in files if re.fullmatch(r"data/state/wal-[0-9a-f]{8}\.log", f)]
                two["two logs" if len(logs_in(files)) > 1 else "a second log without a batch" if len(both) > 1 else "one log"] += 1
                yield one, number, how, chosen_before(chain, now), sure, how == "hole" and disk.holes > 0
                number += 1

    def finish(number, how, what, lost, is_right):
        nonlocal wrong
        is_wrong = not is_right
        gone["none" if lost <= 0 else "one" if lost == 1 else "2 to 4" if lost < 5 else "5 to 16" if lost < 17 else "more"] += 1
        counts[how, what] += 1
        wrong += is_wrong
        if is_wrong and wrong <= 10:
            print("cut %d, %s: %s" % (number, how, what), "| said:", open(top + "/cut%d/said.txt" % number).read()[-300:], flush=True)
        if not (is_wrong and os.environ.get("KEEP")):
            shutil.rmtree(top + "/cut%d" % number)

    in_turns(jobs(), finish)
    wrong += most > MOST_LOST
    print("%d calls, %d of them in the first start and %d while blocks waited, %d blocks, %d cuts" % (total, early, len(risky), len(chain.blocks), number))
    if forks:
        print("%d blocks on other branches. Heads after a cut: %s" % (len(chain.aside), ", ".join("%s %d" % it for it in sorted(heads.items()))))
    print("%d files with blocks were packed, and %d went" % (disk.packed, disk.gone))
    print("at most %d blocks waited for a sync" % most + (", which is WRONG" if most > MOST_LOST else ""))
    times = sorted(safe.times)
    print("a choice could be lost for %.1f ms after its answer in the middle, and for %.0f at most. %d of %d were answered before the log had them" % (
        1000 * times[len(times) // 2], 1000 * times[-1], safe.aside, len(chain.choices)))
    print("cuts with " + ", ".join("%s: %d" % it for it in sorted(two.items())))
    print("cuts while " + ", ".join("%s: %d" % it for it in sorted(where.items())))
    print("blocks that were gone: " + ", ".join("%s: %d" % it for it in sorted(gone.items())))
    return tell(counts, wrong)


# How the log says that a block comes next whose state isn't there, and that it is there now (`next_key` in pkg/store)
COMES, CAME = b"\x01\x02\0\0\0\x20\0\0\0m\x04", b"\x02\x02\0\0\0\0\0\0\0m\x04"


def kills(program, count, dice, top):
    chain, calls, _ = watched(program, dice, top, True, True)
    first, times = top + "/first", []
    for _, _, now, _ in replay(calls, first):
        times.append(now)
    last = len(times) - 1
    # The last call before each answer, and those of them after which the state of a block isn't in the log yet, or a choice isn't
    before = lambda told: bisect.bisect_left(times, told) - 1
    blocks = {before(told) for told in chain.valid}
    choices = {before(told): bytes.fromhex(head[2:]) + chain.number(k).to_bytes(8, "big") for k, (head, told, _) in enumerate(chain.choices)}
    no_state, no_choice = [], []
    for disk, seen, _, _ in replay(calls, first):
        if seen in blocks or seen in choices:
            log = b"".join(plain(it, len(it.later)) for it in logs_of(disk))
            if log.rfind(COMES) > log.rfind(CAME):
                no_state.append(seen)
            if seen in choices and b"xh" + choices[seen] not in log:
                no_choice.append(seen)
    moments, answers = collections.Counter(), sorted(blocks | set(choices))
    for i in range(count):
        near = dice.choice((no_state or answers) if i % 5 < 2 else (no_choice or answers) if i % 5 < 4 else answers)
        moments[dice.randrange(last) if i % 10 == 9 else min(near + dice.randrange(1, 4), last) if i % 10 == 4 else near] += 1
    counts, wrong, number = collections.Counter(), 0, 0

    def one(number, had):
        # First somebody looks at everything in a copy, before any block can cover up what is wrong.
        look = top + "/look%d" % number
        shutil.copytree(top + "/kill%d" % number, look)
        fault = look_at_all(program, look)
        shutil.rmtree(look)
        what, first = chain.judge(program, top + "/kill%d" % number, 6, had + 1)
        if fault:
            what += ", but a look at everything finds a fault: " + fault
        if first is not None and first < had:
            what += ", but %d choices are gone" % (had - first)
        elif says_so(top + "/kill%d" % number):
            what += ", but it says that something is lost"
        return number, what

    def jobs():
        nonlocal number
        for disk, seen, _, _ in replay(calls, first):
            for _ in range(moments[seen]):
                disk.write(top + "/kill%d" % number, dice, "all")
                # Nothing happens until the next call has its end.
                yield one, number, chosen_before(chain, times[seen + 1] if seen < last else float("inf"))
                number += 1

    def finish(number, what):
        nonlocal wrong
        counts["kill", what] += 1
        wrong += what != "all right"
        if what != "all right" and wrong <= 10:
            print("kill %d: %s" % (number, what), "| said:", open(top + "/kill%d/said.txt" % number).read()[:600], flush=True)
        if what == "all right" or not os.environ.get("KEEP"):
            shutil.rmtree(top + "/kill%d" % number)

    in_turns(jobs(), finish)
    print("%d calls, %d choices, %d of them of a block on another branch, %d kills" % (len(times), len(chain.choices), len(chain.aside), number))
    print("%d times the state wasn't in the log at an answer, and %d kills were there. %d times the choice wasn't, and %d kills were there" % (
        len(no_state), sum(moments[it] for it in set(no_state)), len(no_choice), sum(moments[it] for it in set(no_choice))))
    return tell(counts, wrong)


def logs(program, count, dice, top, forks=False):
    chain, calls, _ = watched(program, dice, top, forks)
    first = top + "/first"
    # Which moments have two logs? And where does each batch end? Each is one write.
    # And how long was each log when the list of files was written last? The list says how far the log goes.
    single, double, ends = [], [], collections.defaultdict(set)
    last, least = None, []
    for disk, seen, _, _ in replay(calls, first):
        data = disk.get(first + "/data")
        folder = data and data.with_changes(len(data.later)).get("state")
        if not folder:
            continue
        sizes, names = {}, folder.with_changes(len(folder.later))
        for name, it in names.items():
            if name.startswith("wal-") and name.endswith(".log"):
                sizes[name] = len(it.with_changes(len(it.later)))
                ends[name].add(sizes[name])
        now = names["CURRENT"].with_changes(len(names["CURRENT"].later)) if "CURRENT" in names else b""
        if last != now:
            last = now
            least.append((seen, sizes))
        many = sum(size > HEAD for size in sizes.values())
        if many:
            (double if many > 1 else single).append(seen)
    print("%d moments with one log, %d with two" % (len(single), len(double)))
    plan = collections.defaultdict(list)
    for i in range(count):
        which = ("newest", "older", "older gone", "newest gone")[dice.choice((0, 0, 0, 1, 1, 2, 3))] if double and i % 4 else "newest"
        plan[dice.choice(double if double and (which != "newest" or i % 2) else single)].append(which)
    counts, wrong, number = collections.Counter(), 0, 0

    def one(number, which, name, at, had, is_listed):
        folder = top + "/log%d" % number
        before = files_in(folder)
        what, first = chain.judge(program, folder, 6, had + 1)
        said, now = open(folder + "/said.txt").read(), files_in(folder)
        lost = had - first if first is not None else 0
        speaks = says_so(folder)
        is_right, starts = False, not what.startswith("doesn't start")
        if which in ("newest", "newest gone"):
            is_right = what == "all right" and (lost <= 0 or speaks)
            if what == "all right" and lost > 0:
                what = "an older head, " + ("and it says so" if speaks else "without a word")
            elif not starts and is_listed:
                what, is_right = what + ", as the list says that the log goes on", True
            elif not starts and at < HEAD:
                what, is_right = what + ", since the log hasn't even its head", True
        elif not starts:
            is_right = now.get(name) == before.get(name)
            what += "" if is_right else ", but the log isn't what it was"
        elif what == "all right" and lost <= 0 and not speaks:
            # The table was in a file already, and the list didn't name this log any more.
            what, is_right = "nothing is lost", True
        else:
            what += ", and it says that something is lost" if speaks else ", without a word"
        return number, which, what, is_right, "%s at %d" % (name, at)

    def jobs():
        nonlocal number
        for disk, seen, now, _ in replay(calls, first):
            for which in plan[seen]:
                folder = top + "/log%d" % number
                disk.write(folder, dice, "all")
                both = logs_in(files_in(folder))
                name = both[-1] if which.startswith("newest") else both[-2]
                size = os.path.getsize(folder + "/" + name)
                at = dice.randrange(HEAD, size) if dice.random() < 0.9 else dice.randrange(HEAD + 1)
                if dice.random() < 0.2:
                    at = dice.choice(sorted(it for it in ends[os.path.basename(name)] if HEAD <= it < size) or [at])
                if which.endswith("gone"):
                    at = 0
                    os.remove(folder + "/" + name)
                else:
                    os.truncate(folder + "/" + name, at)
                short = os.path.basename(name)
                said = [sizes for when, sizes in least if when <= seen][-1].get(short, 0)
                yield one, number, which, name, at, chosen_before(chain, now), at < said
                number += 1

    def finish(number, kind, what, is_right, where):
        nonlocal wrong
        counts[kind, ("" if is_right else "WRONG: ") + what] += 1
        wrong += not is_right
        if not is_right and wrong <= 10:
            print("log %d, %s, %s: %s" % (number, kind, where, what), "| said:", open(top + "/log%d/said.txt" % number).read()[-300:], flush=True)
        if is_right or not os.environ.get("KEEP"):
            shutil.rmtree(top + "/log%d" % number)

    in_turns(jobs(), finish)
    return tell(counts, wrong)


def mixed(program, count, dice, top, forks=False):
    client = Quiet.__new__(Quiet)
    os.mkdir(top + "/first")
    client.program, client.folder, client.genesis = program, top + "/first", GENESIS
    client.start()
    copies = []

    def after(i):
        if i % 12 == 11:
            client.stop(dice.choice((signal.SIGKILL, signal.SIGTERM)))
            copies.append(files_in(top + "/first/data"))
            client.start()

    chain = Chain(client, 60, dice, after, forks)
    client.stop(signal.SIGKILL)
    counts, wrong = collections.Counter(), 0

    def one(number, how, files):
        folder = top + "/mix%d" % number
        for name, data in files.items():
            os.makedirs(os.path.dirname(folder + "/data/" + name), exist_ok=True)
            with open(folder + "/data/" + name, "wb") as f:
                f.write(data)
        shutil.copyfile(top + "/first/jwt.hex", folder + "/jwt.hex")
        what, first = chain.judge(program, folder, len(chain.blocks))
        if what == "all right" and first is not None and first < len(chain.blocks) - 1:
            what += ", from an older head"
        return number, how, what

    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("THREADS", 8))) as pool:
        jobs = []
        for number in range(count):
            how = dice.choice(("old in new", "new in old", "half", "one old", "logs old", "two changed"))
            i, j = sorted(dice.sample(range(len(copies)), 2))
            old, new = copies[i], copies[j if dice.random() < 0.3 and how != "two changed" else -1]
            files, both = dict(old if how == "new in old" else new), [f for f in old if f in new and old[f] != new[f]]
            if how == "old in new":
                files |= {f: old[f] for f in old if dice.random() < 0.3}
            elif how == "new in old":
                files |= {f: new[f] for f in new if dice.random() < 0.5}
            elif how == "half":
                files = {f: (old if dice.random() < 0.5 else new).get(f) for f in old | new}
                files = {f: data for f, data in files.items() if data is not None}
            elif how == "one old":
                files |= {f: old[f] for f in dice.sample(both, min(1, len(both)))}
            elif how == "logs old":
                files |= {f: old[f] for f in both if "wal" in f or f.endswith("CURRENT")}
            else:
                for f in dice.sample(sorted(f for f in files if files[f]), 2):
                    data, at = bytearray(files[f]), dice.randrange(len(files[f]))
                    kind = dice.randrange(3)
                    if kind == 0:
                        data[at] ^= 1 << dice.randrange(8)
                    elif kind == 1:
                        del data[at:]
                    else:
                        data[at : at + 512] = bytes(len(data[at : at + 512]))
                    files[f] = bytes(data)
            jobs.append(pool.submit(one, number, how, files))
        for job in jobs:
            number, how, what = job.result()
            counts[how, what] += 1
            if what.startswith(("WRONG", "no answer")):
                wrong += 1
                said = open(top + "/mix%d/said.txt" % number).read()[-300:]
                print("mix %d, %s: %s" % (number, how, what), "| said:", said, flush=True)
                if os.environ.get("KEEP"):
                    continue
            shutil.rmtree(top + "/mix%d" % number)
    return tell(counts, wrong)


def main():
    runs = {"cuts": cuts, "branches": branches, "kills": kills, "logs": logs, "mixed": mixed}
    runs |= {name + "-branches": functools.partial(runs[name], forks=True) for name in ("logs", "mixed")}
    if len(sys.argv) not in (4, 5) or sys.argv[1] not in runs:
        sys.exit(__doc__.strip())
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else random.randrange(10**6)
    print("seed %d" % seed, flush=True)
    global HISTORY
    HISTORY = history(seed)
    top, code = tempfile.mkdtemp(prefix="torn-store."), 1
    try:
        code = runs[sys.argv[1]](os.path.abspath(sys.argv[2]), int(sys.argv[3]), random.Random(seed), top)
    finally:
        if code and os.environ.get("KEEP"):
            print("kept in " + top)
        else:
            shutil.rmtree(top, ignore_errors=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
