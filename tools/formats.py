#!/usr/bin/env python3
"""What does ethblood do with a folder that another version has written?

    tools/formats.py OLD NEW

OLD makes a chain and is killed, or ends in an orderly way, or has never made a block. If the two programs have different formats, NEW has to
say so and to change nothing, neither when it should go on from there nor when it should examine the folder. Then OLD has to go on as if nothing
had happened. A NEW that can go on with an older format has to do so, from the head and with the next block, and from then on OLD has to refuse
the folder. The same follows the other way round. If both have the same format, each has to go on from the head of the other one.
"""
import hashlib
import os
import signal
import stat
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive


def everything(folder):
    """Each file and folder with its size, time and hash"""
    out = {}
    for top, folders, names in os.walk(folder):
        for name in folders + names:
            path = os.path.join(top, name)
            if stat.S_ISSOCK(os.lstat(path).st_mode):
                continue  # The way to the second process, after a kill
            it = os.stat(path)
            text = hashlib.sha256(open(path, "rb").read()).hexdigest() if name in names else ""
            out[os.path.relpath(path, folder)] = (it.st_size, it.st_mtime_ns, text)
    return out


def format_of(folder):
    path = folder + "/data/state/FORMAT"
    return open(path).read().strip() if os.path.exists(path) else "none"


def head_of(client):
    block = client.public("eth_getBlockByNumber", "latest", False)
    return block["hash"], int(block["timestamp"], 16)


def refuses(program, folder, more=()):
    """What the program says, if it ends at once with an error"""
    ports = ["--engine-port", str(drive.free_port()), "--port", str(drive.free_port())]
    args = [program, "--genesis", drive.GENESIS, "--folder", folder + "/data", "--jwt-secret", folder + "/jwt.hex", *ports, *more]
    try:
        out = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        return None
    return out.stdout.strip() if out.returncode > 0 else None


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    old, new = map(os.path.abspath, sys.argv[1:])
    for first, second, names in ((old, new, "OLD and then NEW"), (new, old, "NEW and then OLD")):
        for how, blocks in (("a kill", 12), ("an orderly end", 12), ("no block", 0)):
            print("%s, after %s" % (names, how), flush=True)
            with tempfile.TemporaryDirectory() as folder:
                client = drive.Client(first, folder)
                head, at = client.first()
                for i in range(blocks):
                    client.public("eth_sendRawTransaction", drive.transaction(i, value=5 + i))
                    at += 12
                    head = client.make(head, at)["executionPayload"]["blockHash"]
                client.process.send_signal(signal.SIGKILL if how == "a kill" else signal.SIGTERM)
                client.process.wait()
                before, written = everything(folder), format_of(folder)
                with tempfile.TemporaryDirectory() as other:
                    drive.Client(second, other).kill()
                    is_same = format_of(other) == written
                # A newer version may go on with an older folder. Then it runs until the time is over, and is killed.
                goes_on = is_same or not refuses(second, folder)
                if goes_on and not is_same:
                    drive.check("the folder had %s and has %s now" % (written, format_of(folder)), format_of(folder) > written)
                    before, first, second = everything(folder), second, first
                    drive.check("the older one refuses it", refuses(second, folder), "it goes on")
                if not is_same:
                    for more in ((), ("--examine", "on")):
                        said = refuses(second, folder, more)
                        drive.check("it refuses %s%s" % (format_of(folder), " to be examined" if more else ""), said and "version" in said and "format" in said, said)
                        after = everything(folder)
                        drive.check("nothing has changed", after == before, [k for k in {*before, *after} if before.get(k) != after.get(k)])
                    print("        " + said.split("\n")[-1])
                client = drive.Client(second if is_same else first, folder)
                try:
                    drive.check("%s goes on from its head" % ("the other one" if goes_on else "the first one"), head_of(client)[0] == head)
                    more = client.make(head, at + 12)["executionPayload"]["blockHash"]
                    drive.check("and takes the next block", head_of(client)[0] == more)
                finally:
                    client.kill()
                if goes_on and not is_same:
                    first, second = second, first
    sys.exit(bool(drive.failed))


if __name__ == "__main__":
    main()
