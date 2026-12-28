#!/usr/bin/env python3
"""Gives random blocks to two clients, this one and eth-rattle, and says where they differ.

    tools/random-blocks.py ETHTEST RANDOM_BLOCKS SEED COUNT [THROUGH [FOLDER]]

ETHTEST is `apps/ethtest`, built. RANDOM_BLOCKS is eth-rattle's `tools/random_blocks`, built: it makes a first state and a
block of random transactions, and changes copies of that block, some of them so that all hashes in it still fit. It writes
them as official tests, together with what eth-rattle says of them. THROUGH is that option of ETHTEST (default: client).
FOLDER is for the files, and those with a difference stay there. FORK=amsterdam makes blocks of that fork (osaka).

COUNT is how often it tries. Only some of the tries give blocks, about ten each.

The clients have to agree on whether a block is valid, and if so on all that its hash covers. Why a block isn't valid may
have two reasons at once, and each client names the one that it sees first. So other reasons are only counted, in pairs.
"""
import collections
import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile

STEP = 4000
THREADS = int(os.environ.get("THREADS", "16"))
FORK = os.environ.get("FORK", "osaka")


if len(sys.argv) < 5:
    sys.exit(__doc__)
program, maker, seed, count = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
through = sys.argv[5] if len(sys.argv) > 5 else "client"
folder = sys.argv[6] if len(sys.argv) > 6 else tempfile.mkdtemp(prefix="random-blocks-")
os.makedirs(folder, exist_ok=True)



def make(job):
    """Writes one file. The maker takes a thread for each processor that it may use, so it gets only two of them."""
    path, first, many = job
    processors = sorted(os.sched_getaffinity(0))
    at = first // (STEP // 16) * 2
    own = {processors[at % len(processors)], processors[(at + 1) % len(processors)]}
    command = [maker, "--tests", seed, str(many), path, FORK, str(first)]
    return subprocess.run(command, stdout=subprocess.DEVNULL, preexec_fn=lambda: os.sched_setaffinity(0, own)).returncode


pool = concurrent.futures.ThreadPoolExecutor(max(1, THREADS // 2))
sums = collections.Counter()
pairs = collections.Counter()
differences = []
for start in range(0, count, STEP):
    # The files of one step lie in a folder of their own, so that the runner spreads them over its threads.
    place = os.path.join(folder, f"{seed}-{start}")
    os.makedirs(place, exist_ok=True)
    jobs = []
    size = STEP // 16
    for first in range(start, min(start + STEP, count), size):
        many = min(size, count - first)
        jobs.append((os.path.join(place, f"{first}.json"), first, many))
    for code in pool.map(make, jobs):
        if code:
            sys.exit(f"random_blocks ended with {code}")
    results = os.path.join(folder, f"{seed}-{start}.tsv")
    command = [program, "--through", through, "--threads", str(THREADS), "--results", results, place]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode not in (0, 1):
        sys.exit(f"ethtest ended with {done.returncode}: {done.stderr}{done.stdout[-2000:]}")
    kept = set()
    with open(results) as lines:
        for line in lines:
            word, path, name, why = line.rstrip("\n").split("\t")
            reasons = re.search(r"refused as (.*), not as (.*)$", why)
            if word == "passed":
                sums["valid for both"] += 1
            elif word == "failed" and reasons:
                sums["refused by both"] += 1
                pairs[tuple(re.sub(r"[^\w.]+|\b\d+\b", " ", it).strip() for it in reasons.groups())] += 1
            else:
                sums["different" if word == "failed" else word] += 1
                differences.append((path, name, why))
                kept.add(path)
    for file in os.listdir(place):
        path = os.path.join(place, file)
        if path not in kept:
            os.remove(path)
    if not kept:
        os.rmdir(place)
        os.remove(results)

print("Reasons, this client's first:")
for (mine, other), many in pairs.most_common():
    print(f"{many:8}  {mine}  |  {other}")
for path, name, why in differences[:200]:
    print(f"DIFFERENT {name}\n  in {path}\n  {why}")
print(", ".join(f"{many} {what}" for what, many in sorted(sums.items())))
sys.exit(1 if differences or not sums else 0)
