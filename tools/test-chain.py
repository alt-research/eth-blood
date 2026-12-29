#!/usr/bin/env python3
"""Turns an official test of blocks into a chain for tools/race.py, such as one of the hostile blocks of tools/hostile-blocks.sh:

    tools/test-chain.py TEST.json FOLDER

The folder then has `genesis.json` with the test's first state and `blocks.jsonl`. The rules are those of BPO2 from the first block on, and
none of the blocks may have requests, since the files don't name them.
"""
import hashlib
import json
import os
import sys

FORKS = {"cancun": (3, 6, 3338477), "prague": (6, 9, 5007716), "osaka": (6, 9, 5007716), "bpo1": (10, 15, 8346193), "bpo2": (14, 21, 11684671)}
NAMES = "nonce timestamp extraData gasLimit difficulty mixHash coinbase number gasUsed parentHash baseFeePerGas excessBlobGas blobGasUsed".split()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    with open(sys.argv[1]) as f:
        ((_, test),) = json.load(f).items()
    config = {"chainId": 1, "terminalTotalDifficulty": 0, "terminalTotalDifficultyPassed": True}
    for name in "homestead eip150 eip155 eip158 byzantium constantinople petersburg istanbul berlin london".split():
        config[name + "Block"] = 0
    for name in ("shanghai", *FORKS):
        config[name + "Time"] = 0
    config["depositContractAddress"] = "0x00000000219ab540356cbb839cbe05303d7705fa"
    config["blobSchedule"] = {name: dict(zip(("target", "max", "baseFeeUpdateFraction"), it)) for name, it in FORKS.items()}
    head = test["genesisBlockHeader"]
    genesis = {"config": config} | {name: head[name] for name in NAMES} | {"alloc": test["pre"]}
    os.makedirs(sys.argv[2], exist_ok=True)
    with open(sys.argv[2] + "/genesis.json", "w") as f:
        json.dump(genesis, f)
    with open(sys.argv[2] + "/blocks.jsonl", "w") as f:
        for one in test["blocks"]:
            header = one["blockHeader"]
            assert header["requestsHash"] == "0x" + hashlib.sha256().hexdigest(), "a block with requests"
            line = {"number": int(header["number"], 16), "hash": header["hash"], "gas": int(header["gasUsed"], 16), "requests": [], "block": one["rlp"]}
            f.write(json.dumps(line) + "\n")


if __name__ == "__main__":
    main()
