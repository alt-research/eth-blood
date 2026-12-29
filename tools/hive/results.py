#!/usr/bin/env python3
"""Counts what came of a run of hive: tools/hive/results.py RESULTS...

RESULTS is the folder that hive got as --results-root. These count as "not covered", apart from the others:

- tests whose name has a fork that this client doesn't run, whatever came of them,
- tests that failed after this client said itself that it can't run such a network. It can run those that begin with Osaka.

It ends with 1 if a test failed, and with 2 if none passed.
"""
import collections
import glob
import json
import os
import re
import sys

NOT_COVERED = "this client can only run networks that begin with Osaka"

FORKS = {"Osaka", "BPO1", "BPO2", "OsakaToBPO1AtTime15k", "BPO1ToBPO2AtTime15k", "Amsterdam", "BPO2ToAmsterdamAtTime15k",
         "AmsterdamBPOIncrease", "AmsterdamBPODecrease", "AmsterdamToBPOIncreaseAtTime15k", "AmsterdamToBPODecreaseAtTime15k"}


def reason(folder, test):
    for client in (test.get("clientInfo") or {}).values():
        with open(os.path.join(folder, client["logFile"]), errors="replace") as log:
            text = log.read()
        if NOT_COVERED in text:
            return NOT_COVERED
    return None


passed = failed = 0
for folder in sys.argv[1:]:
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        with open(path) as text:
            suite = json.load(text)
        if "testCases" not in suite:
            continue
        sums = collections.Counter()
        for test in suite["testCases"].values():
            if test["name"].endswith((" test loader", "-multi-test-clients")):
                continue  # This only starts tests or clients, and checks nothing.
            fork = re.search(r"\bfork_(\w+)", test["name"])
            if fork and fork[1] not in FORKS:
                sums[f"not covered (fork {fork[1]})"] += 1
            elif test["summaryResult"]["pass"]:
                sums["passed"] += 1
            elif why := reason(folder, test):
                sums[f"not covered ({why})"] += 1
            else:
                sums["failed"] += 1
                print(f"failed: {test['name']}")
        passed += sums["passed"]
        failed += sums["failed"]
        print(f"{suite['name']}: " + ", ".join(f"{many} {what}" for what, many in sums.most_common()))
sys.exit(1 if failed else 0 if passed else 2)
