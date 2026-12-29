#!/usr/bin/env python3
"""How long does ethblood take to start on a large state, if the system has nothing of it in memory?

    tools/cold-start.py FOLDER TURNS ETHBLOOD [ETHBLOOD...]

FOLDER is a client's data folder that no client has open, for example one of `bigstate make`. It isn't changed: each start gets a copy, in which
the tables are links. The programs take turns, each once with the files out of the system's memory and once with them in it. The tool says
how long it took from the start of the program until it answers, how much the disk had to give, and how much memory the client has then.
It needs Linux, and a file system that allows links. GENESIS can name another genesis file, and BELOW the folder for the copies.
"""
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request

here = os.path.dirname(os.path.abspath(__file__))
GENESIS = os.environ.get("GENESIS", here + "/../apps/ethblood/amsterdam-genesis.json")


def files_in(folder):
    return [os.path.join(top, name) for top, _, names in os.walk(folder) for name in names]


def copy(first, to):
    for path in files_in(first):
        out = os.path.join(to, os.path.relpath(path, first))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        (os.link if path.endswith(".sst") else shutil.copy2)(path, out)


def forget(folder):
    """Makes the system drop what it has of these files."""
    os.sync()
    for path in files_in(folder):
        fd = os.open(path, os.O_RDONLY)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        os.close(fd)


def field(path, name):
    for line in open(path):
        if line.startswith(name):
            return int(line.split()[1])
    return 0


def start(program, folder, port):
    began = time.monotonic()
    command = [program, "--folder", folder, "--genesis", GENESIS, "--port", str(port), "--engine-port", str(port + 1), "--jwt-secret", folder + "/jwt.hex"]
    client = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}).encode()
    try:
        while True:
            try:
                ask = urllib.request.Request("http://127.0.0.1:%d" % port, body, {"Content-Type": "application/json"})
                answer = json.load(urllib.request.urlopen(ask, timeout=60))
                break
            except OSError:
                if client.poll() is not None:
                    sys.exit("it ended: " + client.stderr.read())
                time.sleep(0.005)
        took = time.monotonic() - began
        if "result" not in answer:
            sys.exit("no block number: %s" % answer)
        proc = "/proc/%d/" % client.pid
        return took, field(proc + "io", "read_bytes") / 1e6, field(proc + "status", "RssAnon") / 1e3
    finally:
        client.send_signal(signal.SIGTERM)
        client.wait()


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__.strip())
    first, turns, programs = sys.argv[1], int(sys.argv[2]), sys.argv[3:]
    tables = [it for it in files_in(first) if it.endswith(".sst")]
    print("%d tables with %d MB, load %s" % (len(tables), sum(map(os.path.getsize, tables)) / 1e6, os.getloadavg()[0]))
    found = {}
    for turn in range(turns):
        for program in programs if turn % 2 == 0 else programs[::-1]:
            with tempfile.TemporaryDirectory(dir=os.environ.get("BELOW", os.path.dirname(os.path.abspath(first)))) as folder:
                copy(first, folder)
                forget(folder)
                for how in ("cold", "warm"):
                    found.setdefault((program, how), []).append(start(program, folder, 21000 + os.getpid() % 5000 * 2))
    for (program, how), all_of in found.items():
        took, read, memory = zip(*all_of)
        print("%s %s: %s s, half under %.2f. From the disk %.0f MB, memory of its own %.0f MB" % (
            os.path.basename(program), how, ", ".join("%.2f" % it for it in took), statistics.median(took), statistics.median(read), statistics.median(memory)))
    print("load %s" % os.getloadavg()[0])


if __name__ == "__main__":
    main()
