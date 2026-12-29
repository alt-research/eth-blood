#!/usr/bin/env python3
"""Lets real clients find each other with only one discovery protocol. Each knows one node's record at the start, and in the end all have
to be connected with all. Run it in a place without a network, such as tools/discovery.sh makes: everything is on this machine.

    tools/discovery.py ./ethblood GENESIS FOLDER [--geth ./geth] [v4|v5|on|v4-6|v5-6|on-6|name ..]

With `on`, clients use both protocols. With `-6`, they have only IPv6 addresses. With Geth, it is tried in both roles: as the node that everybody knows, and as two of those that
look for others.

With `name`, the first node speaks only v5, and the other one gets its name (enode://..) without the record. It can't ask it anything then, but it
has to call it.
"""
import concurrent.futures
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

failed = 0
port = 20_000


def check(name, holds, detail=""):
    global failed
    failed += not holds
    print("%-7s %s%s" % ("ok" if holds else "FAILED", name, "" if holds else ": %s" % (detail,)), flush=True)


class Node:
    """A client with discovery on, in a folder of its own"""

    def __init__(self, folder, port, version, first):
        self.folder, self.rpc, self.listen = folder, port, port + 1
        version, _, self.six = version.partition("-")
        os.makedirs(folder)
        self.log = folder + "/log.txt"
        self.process = subprocess.Popen(self.command(version, first), stdout=open(self.log, "w"), stderr=subprocess.STDOUT)
        for _ in range(300):
            time.sleep(0.1)
            try:
                self.name = self.ask("admin_nodeInfo")["enr"]
                if self.name:
                    return
            except OSError:
                assert self.process.poll() is None, open(self.log).read()[-1500:]
        raise AssertionError("it hasn't started: " + open(self.log).read()[-1500:])

    def ask(self, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        to = urllib.request.Request("http://127.0.0.1:%d" % self.rpc, body, {"content-type": "application/json"})
        return json.loads(urllib.request.urlopen(to, timeout=5).read())["result"]

    def place(self):
        return "[::1]" if self.six else "127.0.0.1"

    def peers(self):
        return {it["enode"].split("@")[0] for it in self.ask("admin_peers")}


class Blood(Node):
    def command(self, version, first):
        out = [PROGRAM, "--genesis", GENESIS, "--folder", self.folder + "/data", "--jwt-secret", self.folder + "/jwt"]
        out += ["--engine-port", str(self.rpc + 2), "--port", str(self.rpc)]
        out += ["--listen", "[::]:%d" % self.listen, "--public", "::1"] if self.six else ["--listen", "127.0.0.1:%d" % self.listen]
        # With small tables, it doesn't load at the start what only blocks with blobs need.
        out += ["--test-tables", "1000000"]
        return out + ["--discovery", version, "--sync", "snap"] + (["--bootnodes", first] if first else [])


class Geth(Node):
    def command(self, version, first):
        with open(self.folder + "/init.txt", "w") as log:
            subprocess.run([GETH, "--datadir", self.folder + "/data", "init", GENESIS], stdout=log, stderr=log, check=True)
        out = [GETH, "--datadir", self.folder + "/data", "--port", str(self.listen)]
        # Its record always has an address of IPv4 too, which is 127.0.0.1 if it knows none.
        out += ["--nat", "extip:::1", "--netrestrict", "::1/128,127.0.0.0/8"] if self.six else ["--nat", "extip:127.0.0.1", "--netrestrict", "127.0.0.0/8"]
        out += ["--http", "--http.port", str(self.rpc), "--http.api", "admin", "--authrpc.port", str(self.rpc + 2), "--ipcdisable"]
        return out + ["--discovery.v4=%s" % str(version != "v5").lower(), "--discovery.v5=%s" % str(version != "v4").lower(),
                      "--bootnodes", first or "", "--cache", "64"]


def meet(folder, version, first, others, seconds=90):
    """All of `others` know only `first`."""
    name = "%s, %s knows %s" % (version, first.__name__.lower(), ", ".join(it.__name__.lower() for it in others))
    global port
    ports = [port + 10 * i for i in range(len(others) + 1)]
    port += 10 * len(ports)
    all_nodes = [first("%s/0" % folder, ports[0], version, None)]
    try:
        # All at once, so that they also call each other at once
        with concurrent.futures.ThreadPoolExecutor() as pool:
            jobs = [pool.submit(it, "%s/%d" % (folder, i + 1), ports[i + 1], version, all_nodes[0].name) for i, it in enumerate(others)]
            all_nodes += [it.result() for it in jobs]
        begun = time.time()
        while time.time() < begun + seconds and any(len(it.peers()) < len(others) for it in all_nodes):
            time.sleep(0.5)
        counts = [len(it.peers()) for it in all_nodes]
        places = {it["network"]["remoteAddress"].rsplit(":", 1)[0] for one in all_nodes for it in one.ask("admin_peers")}
        # Whoever has both addresses of a Geth may call it at either.
        own = all_nodes[0].place()
        with_geth = any(isinstance(it, Geth) for it in all_nodes)
        check("%s: at %s" % (name, " and ".join(sorted(places))), places <= {own, "127.0.0.1"} if with_geth else places == {own}, places)
        check("%s: all connected with all, after %.1f s" % (name, time.time() - begun), counts == [len(others)] * len(all_nodes), counts)
    finally:
        for it in all_nodes:
            it.process.send_signal(signal.SIGKILL)
            it.process.wait()


def call(folder):
    global port
    nodes = []
    try:
        nodes.append(Blood(folder + "/0", port, "v5", None))
        nodes.append(Blood(folder + "/1", port + 10, "on", nodes[0].ask("admin_nodeInfo")["enode"]))
        port += 20
        begun = time.time()
        while time.time() < begun + 30 and not nodes[1].peers():
            time.sleep(0.5)
        check("one that knows only the name of a node with v5: connected after %.1f s" % (time.time() - begun), nodes[1].peers(), "not connected")
    finally:
        for it in nodes:
            it.process.send_signal(signal.SIGKILL)
            it.process.wait()


args = sys.argv[1:]
PROGRAM, GENESIS, folder = [os.path.abspath(it) for it in args[:3]]
GETH, versions = None, []
rest = args[3:]
while rest:
    it = rest.pop(0)
    if it == "--geth":
        GETH = os.path.abspath(rest.pop(0))
    else:
        versions.append(it)
for version in versions or ["v4", "v5", "name"]:
    if version == "name":
        shutil.rmtree(folder + "/name", ignore_errors=True)
        call(folder + "/name")
        continue
    ways = [(Blood, [Blood, Blood, Blood])]
    if GETH:
        ways += [(Geth, [Blood, Blood, Blood]), (Blood, [Geth, Geth]), (Geth, [Geth, Blood, Blood])]
    for i, (first, others) in enumerate(ways):
        place = "%s/%s-%d" % (folder, version, i)
        shutil.rmtree(place, ignore_errors=True)
        meet(place, version, first, others)
print("%d failed" % failed)
sys.exit(1 if failed else 0)
