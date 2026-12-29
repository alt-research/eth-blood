#!/usr/bin/env python3
"""Blocks beside many who are told of each: listeners.py PROGRAM [--chain FILE] [--sockets 90] [--each 32] [--rounds 5]

FILE has the blocks that tools/crowd.py --chain has made. Without it, all blocks here have 2,857 transfers. By turns, 10 blocks come while nobody listens, while `--sockets` WebSockets with
`--each` subscriptions each read everything, and while as many never read anything. Prints how long newPayload and forkchoiceUpdated take each
time, when the last listener and one who only wants headers had a new head after the answer to forkchoiceUpdated, and the
memory."""
import argparse
import json
import os
import select
import statistics
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crowd  # noqa: E402
import drive  # noqa: E402
from websocket import Socket  # noqa: E402

KINDS = [["newHeads"], ["logs", {}], ["newPendingTransactions"], ["transactionReceipts"]]


class Readers(threading.Thread):
    """Takes everything that comes, and notes when each socket got the header of a block."""

    def __init__(self, sockets):
        super().__init__(daemon=True)
        self.sockets, self.bytes, self.is_over, self.seen, self.want = {it.sock.fileno(): it for it in sockets}, 0, False, set(), b"-"
        self.is_all = threading.Event()
        self.poll = select.poll()
        for fd, it in self.sockets.items():
            it.sock.setblocking(False)
            it.tail = b""
            self.poll.register(fd, select.POLLIN)

    def wait_for(self, block):
        self.seen, self.want = set(), b'"hash":"' + block.encode() + b'"'
        self.is_all.clear()

    def run(self):
        while not self.is_over:
            for fd, _ in self.poll.poll(50):
                it = self.sockets[fd]
                try:
                    data = it.sock.recv(1 << 18)
                except BlockingIOError:
                    continue
                if not data:
                    raise SystemExit("a listener was cut off")
                self.bytes += len(data)
                if fd not in self.seen and self.want in it.tail + data:
                    self.seen.add(fd)
                    if len(self.seen) == len(self.sockets):
                        self.is_all.set()
                it.tail = data[-100:]


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("program")
    p.add_argument("--chain")
    p.add_argument("--sockets", type=int, default=90)
    p.add_argument("--each", type=int, default=32)
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--pause", type=float, default=0.1)
    a = p.parse_args()
    if a.chain:
        blocks, _ = json.load(open(a.chain))
    else:
        with tempfile.TemporaryDirectory() as folder:
            blocks, _ = crowd.made(os.path.abspath(a.program), folder, ["full"] * 30 * a.rounds)
    port = drive.free_port()
    with tempfile.TemporaryDirectory() as folder:
        drive.Client.more = ["--ws-port", str(port)]
        c = drive.Client(os.path.abspath(a.program), folder)
        try:
            last = len(blocks) - 30 * a.rounds
            crowd.give(c, blocks[:last])
            took = {"nobody listens": ([], []), "all read": ([], []), "nobody reads": ([], [])}
            most, late, came = dict.fromkeys(took, 0), [], 0
            # Somebody who only wants the headers
            one_more, heard = Socket(port), {how: [] for how in took}
            one_more("eth_subscribe", "newHeads")
            for _ in range(a.rounds):
                for how in took:
                    sockets = []
                    for _ in range(0 if how == "nobody listens" else a.sockets):
                        it = Socket(port, small=None if how == "all read" else 4096)
                        for k in range(a.each):
                            it("eth_subscribe", *KINDS[k % len(KINDS)])
                        sockets.append(it)
                    readers = Readers(sockets) if how == "all read" else None
                    if readers:
                        readers.start()
                    with crowd.Peak(c) as peak:
                        for block in blocks[last : last + 10]:
                            if readers:
                                readers.wait_for(block["executionPayload"]["blockHash"])
                            one, two = crowd.give(c, [block])
                            begun = time.time()
                            took[how][0].extend(one), took[how][1].extend(two)
                            assert one_more.message()["params"]["result"]["hash"] == block["executionPayload"]["blockHash"]
                            heard[how].append(time.time() - begun)
                            if readers:
                                assert readers.is_all.wait(10), "%d of %d have the new head" % (len(readers.seen), len(sockets))
                                late.append(time.time() - begun)
                            time.sleep(a.pause)
                    last += 10
                    most[how] = max(most[how], peak.most)
                    if readers:
                        readers.is_over = True
                        readers.join()
                        came += readers.bytes
                    for it in sockets:
                        it.close()
                    time.sleep(0.5)
        finally:
            c.kill()
    print("%d WebSockets with %d subscriptions each" % (a.sockets, a.each))
    for how, (given, chosen) in took.items():
        print("  %-15s newPayload %s, forkchoiceUpdated %s, memory at most %.0f MB. One more, who only wants headers, had them after %.1f ms in the middle, %.1f at most" % (
            how, crowd.shown(given), crowd.shown(chosen), most[how], 1000 * statistics.median(heard[how]), 1000 * max(heard[how])))
    print("  the last one had a new head %.0f ms after the answer in the middle, %.0f at most. All got %.0f MB" % (
        1000 * statistics.median(late), 1000 * max(late), came / 1e6))


if __name__ == "__main__":
    main()
