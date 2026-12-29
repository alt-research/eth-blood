#!/usr/bin/env python3
"""Stands between ethblood and its process that talks to other nodes, and lies, as somebody would who has taken that process over.

    ethblood .. --test-others tools/lying-outpost.py        with these in the environment:

    LIAR_REAL      the real program. It gets a socket of its own, and this passes on what it says.
    LIAR_HOW       how to lie, with commas between several:
        slot       changes the value of one slot, once in each life
        account    leaves out one account, once in each life
        more       says once in each life that there is nothing after an answer with accounts, though there is
        bytes      changes a random byte in one of 20 messages
        numbers    gives answers other numbers, or gives them twice
        verdicts   says of random blocks that they are here, or invalid, and that nodes come and go
        bodies     gives each second block the body of another one
        flood      sends blocks, transactions and nodes that nobody has asked for, as fast as it can
        long       says that a message has 2^40 bytes
        silent     says nothing after two seconds
    LIAR_SECONDS   it tells only the truth once this much time has gone since the first start (default: always lies)
    LIAR_LOG       a file for what it has done
"""
import hashlib
import os
import random
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

HASH_AT, HEADER, BODY, RECEIPTS, ROW = 1, 2, 3, 4, 10
ADD, OFFER, CAME, GONE, ANSWER, NO_ANSWER, FETCHED, NOT_FETCHED, WAY_TO, SIGHT, FOLLOW = 6, 9, 22, 23, 24, 25, 26, 27, 28, 29, 30
client_path = sys.argv[2]
own_path = client_path + ".real"
how = set(os.environ["LIAR_HOW"].split(","))
dice = random.Random(os.urandom(8))
lock = threading.Lock()
told = {}
done = set()  # What is done only once
last_block = [None]


def note(what):
    with lock:
        told[what] = told.get(what, 0) + 1
        if "LIAR_LOG" in os.environ and told[what] in (1, 10, 100, 1000, 10_000):
            with open(os.environ["LIAR_LOG"], "a") as f:
                f.write("%d %s %d\n" % (os.getpid(), what, told[what]))


def is_honest():
    if "LIAR_SECONDS" not in os.environ:
        return False
    first = client_path + ".begun"
    if not os.path.exists(first):
        open(first, "w").close()
    return time.time() - os.path.getmtime(first) > float(os.environ["LIAR_SECONDS"])


def item(b, at):
    """Where an RLP item has its bytes, where it ends, and whether it is a list"""
    x = b[at]
    if x < 0x80:
        return at, at + 1, False
    for low, is_list in ((0x80, False), (0xC0, True)):
        if low <= x < low + 56:
            return at + 1, at + 1 + x - low, is_list
        if low + 56 <= x < low + 64:
            n = x - low - 55
            size = int.from_bytes(b[at + 1 : at + 1 + n], "big")
            return at + 1 + n, at + 1 + n + size, is_list
    raise ValueError


def read(b, at=0):
    begin, end, is_list = item(b, at)
    if not is_list:
        return b[begin:end], end
    out, at = [], begin
    while at < end:
        one, at = read(b, at)
        out.append(one)
    return out, end


def write(x):
    if isinstance(x, list):
        body, low = b"".join(map(write, x)), 0xC0
    elif len(x) == 1 and x[0] < 0x80:
        return x
    else:
        body, low = x, 0x80
    if len(body) < 56:
        return bytes([low + len(body)]) + body
    size = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([low + 55 + len(size)]) + size + body


def is_leaf(x):
    return isinstance(x, list) and len(x) == 2 and isinstance(x[0], bytes) and len(x[0]) == 32


def once(what):
    with lock:
        if what in done:
            return False
        done.add(what)
    note(what)
    return True


def change_answer(m):
    """One small lie about a state"""
    has_more, raw = m[9], m[11:]
    if len(raw) < 5000 or not how & {"slot", "account", "more"} or how & {"slot", "account", "more"} <= done or dice.random() < 0.7:
        return m
    try:
        x, _ = read(raw)
    except (ValueError, IndexError):
        return m
    if len(x) != 3 or not isinstance(x[1], list) or not x[1]:
        return m
    if is_leaf(x[1][0]) and len(x[1]) > 10:
        if "more" in how and has_more and once("more"):
            return m[:9] + b"\0" + m[10:]
        if "account" in how and once("account"):
            del x[1][len(x[1]) // 2]
            return m[:11] + write(x)
    if isinstance(x[1][0], list) and x[1][0] and is_leaf(x[1][0][0]) and "slot" in how and once("slot"):
        leaf = x[1][0][len(x[1][0]) // 2]
        leaf[1] = leaf[1][:-1] + bytes([leaf[1][-1] ^ 1 or 1])
        return m[:11] + write(x)
    return m


def lie(m):
    """The messages to send instead of this one"""
    kind = m[0]
    if kind == FOLLOW or is_honest():
        return [m]
    if kind == ANSWER:
        m = change_answer(m)
        if "numbers" in how and dice.random() < 0.2:
            note("numbers")
            number = struct.unpack("<Q", m[1:9])[0]
            return [m, m] if dice.random() < 0.5 else [m[:1] + struct.pack("<Q", number + dice.choice([-1, 1, 1000])) + m[9:], m]
    if kind == ADD and "bodies" in how and dice.random() < 0.5:
        block, _ = read(m[9:])  # behind the count of its bytes
        old, last_block[0] = last_block[0], block[1:]
        if old and old != block[1:]:
            note("bodies")
            wrong = write([block[0]] + old)
            return [m[:1] + struct.pack("<Q", len(wrong)) + wrong]
    if "verdicts" in how and dice.random() < 0.3:
        note("verdicts")
        some = bytes(dice.randrange(256) for _ in range(32))
        hash = last_way[0] if last_way[0] and dice.random() < 0.8 else some
        conn = struct.pack("<Q", dice.choice([1, 2, 3, 77]))
        return [dice.choice([
            bytes([FETCHED]) + hash, bytes([NOT_FETCHED]) + hash + bytes([dice.randrange(5)]), bytes([CAME]) + conn + some * 2 + struct.pack("<QQ", 71, 1),
        ]), m]
    if "bytes" in how and dice.random() < 0.05 and len(m) > 1:
        note("bytes")
        at = dice.randrange(len(m))
        return [m[:at] + bytes([m[at] ^ 1 << dice.randrange(8)]) + m[at + 1 :]]
    return [m]


last_way = [None]


def receive(s):
    head = take(s, 8)
    return take(s, struct.unpack("<Q", head)[0])


def take(s, count):
    out = bytearray()
    while len(out) < count:
        some = s.recv(min(1 << 20, count - len(out)))
        if not some:
            raise EOFError
        out += some
    return bytes(out)


def send(s, m):
    s.sendall(struct.pack("<Q", len(m)) + m)


def relay(near, far, turn):
    """Passes on each message of the real process and the client's answer to it."""
    begun = time.time()
    try:
        while True:
            m = receive(near)
            if m[0] == WAY_TO:
                last_way[0] = m[1:33]
            if m[0] == FOLLOW:
                send(far, m)
                while True:
                    send(near, receive(far))
            if "silent" in how and time.time() - begun > 2 and not is_honest():
                note("silent")
                time.sleep(3600)
            if "long" in how and time.time() - begun > 2 and not is_honest():
                note("long")
                far.sendall(struct.pack("<Q", 1 << 40) + b"x" * 100)
            said = lie(m)
            answers = []
            for one in said:
                with turn:
                    send(far, one)
                    answers.append(receive(far))
            send(near, answers[said.index(m)] if m in said else answers[-1])
    except (EOFError, OSError):
        end()


def words(*numbers):
    return b"".join(struct.pack("<Q", it) for it in numbers)


def flood(far):
    """Whatever costs the client most and is no reason to end this process, on connections of its own"""
    head, begun = bytes(32), time.time()
    try:
        while not is_honest():
            note("flood")
            if time.time() - begun > 1:
                send(far, bytes([HASH_AT]) + words(dice.randrange(1, 12_000)))
                answer = receive(far)
                head = answer[2:34] if len(answer) == 34 else head
                begun = time.time()
            send(far, bytes([HEADER]) + head)
            header = receive(far)
            root = read(header[10:])[0][3] if len(header) > 10 else bytes(32)
            some, conn = os.urandom(32), dice.randrange(1 << 20, 1 << 30)
            tx = b"\2" + write([os.urandom(20) for _ in range(9)] + [os.urandom(100_000)])
            for m in (
                bytes([CAME]) + words(conn) + some * 2 + words(71, 1), bytes([GONE]) + words(conn, 3, 100) + b"x" * 100 + b"\1" + words(3) + b"abc",
                bytes([OFFER]) + words(len(tx)) + tx, bytes([FETCHED]) + some, bytes([NOT_FETCHED]) + some + b"\3", bytes([NO_ANSWER]) + words(conn),
                bytes([WAY_TO]) + some + words(1, 100) + bytes(100), bytes([ROW]) + root + b"\0" + some + b"\xff" * 32 + words(1 << 40),
                bytes([BODY]) + head, bytes([RECEIPTS]) + head,
            ):
                send(far, m)
                receive(far)
    except (EOFError, OSError):
        end()


def end():
    try:
        real.kill()
    finally:
        os._exit(3)  # 1 would mean that it says itself that it cannot start


door = socket.socket(socket.AF_UNIX)
try:
    os.unlink(own_path)
except FileNotFoundError:
    pass
door.bind(own_path)
door.listen(64)
open(own_path.replace(".sock", "") + ".reads", "w").close()
real = subprocess.Popen([os.environ["LIAR_REAL"], "--others", own_path])
signal.signal(signal.SIGTERM, lambda *_: end())
threading.Thread(target=lambda: (real.wait(), end()), daemon=True).start()
for i in range(10):
    near, _ = door.accept()
    far = socket.socket(socket.AF_UNIX)
    far.connect(client_path)
    if 5 <= i <= 8 and "flood" in how:
        # Several connections of the real one share one of the client's.
        threading.Thread(target=flood, args=(far,), daemon=True).start()
        threading.Thread(target=relay, args=(near, *before), daemon=True).start()
        continue
    before = far, threading.Lock()
    threading.Thread(target=relay, args=(near, *before), daemon=True).start()
threading.Event().wait()
