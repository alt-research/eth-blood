"""A small WebSocket client for the tools here, with only what Python has (RFC 6455)."""
import base64
import hashlib
import json
import os
import socket
import struct
import time


def frame(data, kind=1, last=True, masked=True):
    n = len(data)
    size = bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 1 << 16 else b"\x7f" + struct.pack(">Q", n)
    head = bytes([(0x80 if last else 0) | kind, size[0] | (0x80 if masked else 0)]) + size[1:]
    if not masked:
        return head + data
    mask = os.urandom(4)
    pad = (mask * (n // 4 + 1))[:n]
    return head + mask + (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")


class Refused(Exception):
    pass


class Socket:
    def __init__(self, port, origin=None, host=None, timeout=30, extra=(), small=None):
        self.sock = socket.socket()
        if small:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, small)
        self.sock.settimeout(timeout)
        self.sock.connect(("127.0.0.1", port))
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = ["GET / HTTP/1.1", "Host: " + (host or "127.0.0.1:%d" % port), "Upgrade: websocket", "Connection: Upgrade",
                 "Sec-WebSocket-Key: " + key, "Sec-WebSocket-Version: 13", *extra]
        if origin is not None:
            lines.append("Origin: " + origin)
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.rest, self.count, self.news, self.closed = b"", 0, [], None
        while b"\r\n\r\n" not in self.rest:
            more = self.sock.recv(4096)
            if not more:
                raise Refused("closed: %r" % self.rest)
            self.rest += more
        head, self.rest = self.rest.split(b"\r\n\r\n", 1)
        if not head.startswith(b"HTTP/1.1 101"):
            raise Refused(head.decode().split("\r\n")[0])
        want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        assert want in head.decode(), head

    def _exactly(self, n):
        parts, have = [self.rest], len(self.rest)
        while have < n:
            more = self.sock.recv(1 << 20)
            if not more:
                raise ConnectionError("closed")
            parts.append(more)
            have += len(more)
        data = b"".join(parts)
        self.rest = data[n:]
        return data[:n]

    def frame(self):
        """The next frame: its kind and what is in it"""
        a, b = self._exactly(2)
        n = b & 0x7F
        n = struct.unpack(">H", self._exactly(2))[0] if n == 126 else struct.unpack(">Q", self._exactly(8))[0] if n == 127 else n
        assert not b & 0x80 and a & 0x80, "servers send whole frames without a mask"
        return a & 0x0F, self._exactly(n)

    def message(self):
        """The next message, or nothing once the other side has said goodbye. Answers pings on the way."""
        while True:
            kind, data = self.frame()
            if kind == 1:
                return json.loads(data)
            if kind == 9:
                self.sock.sendall(frame(data, 10))
            if kind == 8:
                self.closed = (int.from_bytes(data[:2], "big"), data[2:].decode())
                return None

    def send(self, value):
        self.sock.sendall(frame(json.dumps(value).encode()))

    def full(self, method, *params):
        """The whole answer. News that come before it are kept."""
        self.count += 1
        self.send({"jsonrpc": "2.0", "id": self.count, "method": method, "params": list(params)})
        while True:
            it = self.message()
            if it is None:
                raise ConnectionError("closed with %s" % (self.closed,))
            if isinstance(it, dict) and it.get("id") == self.count:
                return it
            self.news.append(it)

    def __call__(self, method, *params):
        it = self.full(method, *params)
        assert "result" in it, it
        return it["result"]

    def settled(self, count, seconds=5, after=0.05):
        """The news so far: at least so many of them if they come in time, and what comes shortly after"""
        until = time.time() + seconds
        try:
            while True:
                left = until - time.time() if len(self.news) < count else after
                if left <= 0:
                    break
                self.sock.settimeout(left)
                it = self.message()
                if it is None:
                    break
                self.news.append(it)
        except (TimeoutError, socket.timeout):
            pass
        self.sock.settimeout(30)
        out, self.news = self.news, []
        return [(it["params"]["subscription"], it["params"]["result"]) for it in out]

    def close(self):
        self.sock.close()
