#!/usr/bin/env python3
"""Listens to the Engine API of a node, and says what the execution client answered and how long it took.

    docker run -d --name ebl-look-1 --network container:ebl-1-box -v $PWD/tools/engine-calls.py:/calls.py:ro python:3.14-alpine python3 /calls.py

It has to run in the same network as both clients, as root (Docker does that), and sees the plain HTTP on port 8551 there. So it shows what the
clients said to each other, and not what either of them writes into its log. It asks nothing by itself. Each minute it prints one line with
METHOD:CALLS/MEDIAN/LONGEST in milliseconds, from the last byte of a request to the first one of the answer. A line of its own have: every answer
to a payload with another status than VALID, with its block, and every call over 250 ms. When it ends, it prints how often each status
came, and once more METHOD:CALLS/MEDIAN/LONGEST for all of the time, behind "in all".
"""
import collections
import re
import signal
import socket
import struct
import sys
import time

PORT = 8551


def segments():
    """Time, from port, to port and bytes of each TCP segment that has any"""
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 24)
    s.bind(("lo", 0))
    while True:
        b, where = s.recvfrom(1 << 17)
        now = time.time()
        # On lo each packet passes twice, the first time as an outgoing one (4).
        if where[2] == 4 or b[12:14] != b"\x08\x00" or b[23] != 6:
            continue
        ip = b[14:]
        size = struct.unpack(">H", ip[2:4])[0]
        # Large packets, which only exist inside of a machine, say 0.
        tcp = ip[(ip[0] & 15) * 4:size or None]
        body = tcp[(tcp[12] >> 4) * 4:]
        if body:
            yield (now, *struct.unpack(">HH", tcp[:4]), body)


class Calls:
    def __init__(self):
        self.open, self.took, self.statuses, self.all = {}, collections.defaultdict(list), collections.Counter(), collections.defaultdict(list)
        self.minute = int(time.time() // 60)

    def say(self, now, *words):
        print(time.strftime("%H:%M:%S", time.gmtime(now)), *words, flush=True)

    def row(self, took):
        return " ".join("%s:%d/%.0f/%.0f" % (m, len(v), sorted(v)[len(v) // 2], max(v)) for m, v in sorted(took.items()))

    def table(self):
        if self.took:
            self.say(60 * self.minute, self.row(self.took))
        for method, took in self.took.items():
            self.all[method] += took
        self.took.clear()

    def asked(self, now, port, body):
        call = self.open.get(port)
        if body[:4] == b"POST":
            call = self.open[port] = {"at": now, "method": None, "block": "", "answer": None}
        if call is None or call["answer"] is not None:
            return
        call["at"] = now
        for name, what in (("method", rb'"method"\s*:\s*"(?:engine_)?(\w+)"'), ("block", rb'"blockNumber"\s*:\s*"(\w+)"')):
            found = re.search(what, body)
            if found:
                call[name] = found[1].decode()

    def answered(self, now, port, body):
        call = self.open.get(port)
        if call is None:
            return
        if call["answer"] is None:
            call["answer"] = b""
            method, ms = call["method"] or "?", 1000 * (now - call["at"])
            self.took[method].append(ms)
            if ms > 250:
                self.say(now, "%s took %.0f ms" % (method, ms))
        if call["method"] is None or not call["method"].startswith(("newPayload", "forkchoiceUpdated")) or len(call["answer"]) > 4096:
            return
        call["answer"] += body[:4096]
        found = re.search(rb'"status"\s*:\s*"(\w+)"', call["answer"]) or re.search(rb'"error"\s*:\s*(\{[^}]*\})', call["answer"])
        if found:
            status, kind = found[1].decode(errors="replace"), call["method"]
            self.statuses[kind, status] += 1
            if status != "VALID":
                block = " for block %d" % int(call["block"], 16) if call["block"] else ""
                self.say(now, "%s%s: %s" % (kind, block, call["answer"].split(b"\r\n\r\n", 1)[-1][:400].decode(errors="replace")))
            call["method"] = None

    def run(self):
        for now, a, b, body in segments():
            if now // 60 != self.minute:
                self.table()
                self.minute = int(now // 60)
            if b == PORT:
                self.asked(now, a, body)
            elif a == PORT:
                self.answered(now, b, body)


def main():
    calls = Calls()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    try:
        calls.run()
    except (KeyboardInterrupt, SystemExit):
        calls.table()
        for (kind, status), n in sorted(calls.statuses.items()):
            print("%6d %s %s" % (n, kind, status), flush=True)
        print("in all " + calls.row(calls.all), flush=True)


if __name__ == "__main__":
    main()
