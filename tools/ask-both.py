#!/usr/bin/env python3
"""Asks two clients for the same calls of a precompiled contract, and compares what they say.

    tools/curve-inputs.py 1 100000 1 > inputs
    tools/ask-both.py ETHBLOOD RATTLE CONTRACT inputs... [--parts 4]

ETHBLOOD is our client and RATTLE is eth-rattle's, both built. CONTRACT is the number of the contract, and each line of the files is
an input in hex (`tools/curve-inputs.py`). Every input goes to both with `eth_call`, on a chain that has only its genesis block. An answer
is some bytes, or that the call has failed. For the latter the two have words of their own, which don't count.
"""
import argparse
import concurrent.futures
import importlib.util
import json
import os
import signal
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import drive

spec = importlib.util.spec_from_file_location("chains", os.path.join(HERE, "random-chains.py"))
chains = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chains)


def answers(client, contract, lines, gas):
    calls = [("eth_call", {"to": "0x%040x" % contract, "data": "0x" + line, "gas": hex(gas)}, "latest") for line in lines]
    return [None if isinstance(one, chains.Error) else one for one in client.many(calls, chains.Port(client.ports[1]))]


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("ethblood")
    args.add_argument("rattle")
    args.add_argument("contract", type=int)
    args.add_argument("files", nargs="+")
    args.add_argument("--parts", type=int, default=4, help="so many threads ask at the same time")
    args.add_argument("--gas", type=int, default=16_000_000, help="for each call")
    args = args.parse_args()
    lines = [line.strip() for name in args.files for line in open(name)]
    with tempfile.TemporaryDirectory() as folder:
        clients = []
        try:
            for kind, program in (("ethblood", args.ethblood), ("rattle", args.rattle)):
                clients.append(chains.Client(kind, os.path.abspath(program), drive.GENESIS, os.path.join(folder, kind)))
                assert clients[-1].start(), clients[-1].said
            pieces = [lines[at : at + 1000] for at in range(0, len(lines), 1000)]
            with concurrent.futures.ThreadPoolExecutor(args.parts) as pool:
                one, other = ([a for all in pool.map(lambda p: answers(c, args.contract, p, args.gas), pieces) for a in all] for c in clients)
        finally:
            for client in clients:
                client.end(signal.SIGKILL)
    assert len(one) == len(other) == len(lines)
    wrong = [(line, a, b) for line, a, b in zip(lines, one, other) if a != b]
    for line, a, b in wrong[:5]:
        print("contract %d, input %s\n  ethblood %s\n  eth-rattle %s" % (args.contract, line, a, b))
    some, none = sum(a not in (None, "0x") for a in one), sum(a == "0x" for a in one)
    print("contract %d: %d inputs, %d with an answer, %d with an empty one, %d failed; %d different" % (
        args.contract, len(lines), some, none, len(lines) - some - none, len(wrong)))
    return 1 if wrong or not lines else 0


sys.exit(main())
