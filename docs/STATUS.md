# Status

## Core: tries, state, database, import of blocks

Only blocks of Osaka, BPO1 and BPO2. Blocks from before and, on the main network, from Amsterdam on (26 January 2027) are "not checked".

| What | State |
|---|---|
| Tries that change a little at a time | Works. Random changes give the root, and leave exactly the nodes, of a trie made at once |
| State on disk, back and forward | Works against a model in memory |
| Power cuts and write errors at each write to a simulated disk, which may keep any part of what wasn't synced | The state is always that of a block, and at most the block that was being written is lost |
| Real kills | 700 with SIGKILL at random moments, in 14 stores of about 100 blocks, with the weaker sync and the housekeeping that a client is meant to use: sound after each (`tools/crash.sh`). Before that, 1,200 with the strictest sync |
| A database with something wrong in it | `Broken`, never an invalid block and never a built block with a wrong root. Tried with single wrong entries in the tables of accounts, slots and nodes |
| Import of blocks | All official tests of blocks for Osaka, BPO1 and BPO2 (tests@v21.0.3) on a database in memory: 17,867 passed, 0 failed, 0 skipped. After each test the whole database was compared with tries made anew, and the head went back to the first block and on again |
| Building blocks | Each valid block of the same tests, built again from its transactions, has the same bytes. In 9 tests with a block of the largest size a transaction is left out, since the builder keeps a few bytes free |
| Reorganizations | In the same tests a block without transactions is put beside each valid block, and then the block itself |
| Real blocks of the main network, each with a witness and no state | 147 blocks from 26,687,119 on. All 147 come out as their headers say, with the root of the state. Yet none counts as valid: the EVM looks for accounts that it doesn't read, a witness lacks those, and nobody can tell the two apart yet |
| The same 147 blocks, one after the other through the database, which gets the parts of the state from the witnesses (`apps/replay`) | All 147 come to the root that their headers say. Going back isn't possible there, since no witness has the nodes for it |
| Speed | Bad for real blocks: 396 ms on average for 16 of them on a laptop (462 ms before the last changes, measured in turns), and more than a second on a busy server. A transaction runs again for each thing that it finds only on its way, with all its precompiled contracts: about 1,060 runs for a block. If all state is known before the clock starts, the same 16 take 64 ms. That is a hint of what is left without the repeats, not a result: the run beforehand also makes the codes ready |
| Reading state that wasn't loaded | Noticed. With that rule taken out, 6,319 of the same tests fail |

### Next

1. State that the EVM asks for while it runs, instead of running again
2. The client (`pkg/live`) should open its store with `store.settings()`, call `Store.rest` when it has answered, and import with `read_with_tasks` and `put_ready`. The settings without `rest` would make single blocks wait longer
3. Speed of everything else

### Not tested

- A store with the whole state of a large network: the largest one so far had 700 MB
- Power cuts on a real disk

## Crypto: precompiled contracts on curves

All contracts of Osaka are there. [CRYPTO.md](CRYPTO.md) says how they work and how fast they are.

| What | State |
|---|---|
| Official tests for Osaka, BPO1 and BPO2 (tests@v21.0.3): states, blocks and payloads | 50,417 passed, 0 failed, 0 skipped, on the EVM alone and again through the import with its database. Before this work 3,541 of the states and blocks weren't checked |
| The same payloads and those with choices of the head, through the Engine API (`enginetest`) | 17,969 passed, 0 failed, 0 skipped |
| 8, bn254 pairing | 14 of 14 cases of Geth |
| 10, KZG point evaluation | 122 of 122 cases of `verify_kzg_proof` (consensus-specs v1.6.1) |
| 11 to 17, BLS12-381 | 473 of 473 cases in the files of EIP-2537 |
| Comparison with eth-rattle | 180,000 random inputs, 20,000 for each contract, about a third of them damaged on purpose: the same output and gas for all |

Each case with an output ran with just enough gas, with less and with more. `contracts check` does that.

All of this passes with programs built with and without `--lto full`, but for the comparison with eth-rattle, which ran with it only.

Not done: nobody has audited `pkg/bn254`. eth-rattle's contracts and these share some ideas for bn254, though no code, so a mistake in such an idea could be in both. The official tests are the check against that.

## Amsterdam

The fork of 26 January 2027. Its blocks are "not checked" until the EVM has it. [AMSTERDAM.md](AMSTERDAM.md) says what changes and what is missing.

| What | State |
|---|---|
| Block access lists (EIP-7928): read, write, hash, build, compare | Done, in `pkg/access_list`. In all blocks of the official tests each list comes back with the same bytes and the hash of the header, and leads from the state before to the state root |
| Headers, transactions, room in a block, refunds, addresses for requests | Done, in `pkg/amsterdam` |
| Official tests for Amsterdam with only these parts (tests@v21.0.3) | 12,696 passed, 0 failed, 58,439 not checked. Passed are only tests in which each bad block or transaction is refused for the right reason, and 94 of transactions alone. No valid block counts as passed |
| Engine API | All methods of the fork answer. `newPayloadV5` refuses what is certainly wrong and says `SYNCING` to the rest, and `forkchoiceUpdatedV4` starts no block |
| Import | Still "not checked" |
| EVM, building of blocks, keeping of lists, beginning with a block of this fork | Missing |

## Engine API and JSON-RPC

Lighthouse and Teku drive ethblood on a private network that begins with Osaka, and it builds blocks there that Geth takes. [RPC.md](RPC.md) has the methods, the limits, the network and the gaps.

| What | State |
|---|---|
| Official Engine tests through the handlers and the database (tests@v21.0.3) for Osaka, BPO1, BPO2 and the changes between them | 17,911 passed, 0 failed, 0 skipped |
| The same for reorganizations, Osaka | 83 passed, 0 failed, 0 skipped |
| Examples of execution-apis (commit 074c220c), 470 files | 169 passed, 0 failed, 301 skipped: 283 want methods that this client doesn't have (148 `debug_trace*`, 107 `eth_simulateV1`, 14 `eth_createAccessList`, 14 others), 14 call in blocks of older forks, and 4 have Amsterdam's gas |
| The real program over its two ports (`tools/drive.py`), on macOS and Linux, also with 2 and 4 cores | 80 checks passed, 0 failed: building blocks, branches, blobs, hostile requests, about 100,000 changed requests, reads while a large block runs, 5 kills with SIGKILL, and a state that has lost its last blocks |
| Tests of the packages | 27 passed, 0 failed |
| ethblood behind Lighthouse 9.0.0 with all validators, alone on its network | It built every block. After SIGKILL it went on, and the chain was finalized |
| Three nodes on one network, with transactions to each: ethblood behind Lighthouse, ethblood behind Teku 26.12.1, and Geth 1.17.12 behind Lighthouse | 271 blocks, of which the two ethblood have built 131, with 5,386 transactions of all five types, 854 blobs and 7,118 logs. Blocks, headers and receipts as JSON and as bytes, logs, 549 transactions, 260 proofs, balances and codes, 15 calls and estimates: no difference between either ethblood and Geth |
| Two nodes before that: ethblood behind Lighthouse, and behind Teku, beside Geth | 243 blocks with 3,625 transactions, and 186 with 2,104. No difference, but 4 calls and 4 estimates in the first run asked ethblood for a state more than 128 blocks back, which it doesn't have |
| ethblood killed, both stopped, its folder lost, both folders lost | Comes back to the head by itself each time, in 5 to 30 seconds for up to 157 blocks. If a folder is lost, it needs another node to fetch from |
| Reads while a block runs that takes 0.35 s on a laptop, and 0.7 to 1.3 s on a busy server | Blocks, receipts, logs, waiting transactions and `getBlobs` take 6 ms at most, but in one run 63 ms once. What needs the state still waits |

A block that needs something that this client lacks gets `SYNCING`, never `VALID`.

### Next

1. Reads of the state that don't wait for a block
2. `debug_trace*`, `eth_simulateV1` and `eth_createAccessList`
3. Prysm, Nimbus and Lodestar

### Not tested

- Other consensus clients than Lighthouse and Teku
- Reorganizations on the private network, slots of 12 s, more than three nodes, and more than about 250 blocks at a stretch
- A large state

## Runner of the official tests

[TESTS.md](TESTS.md) says how to use it, what it compares and what it has found.

| What | State |
|---|---|
| State tests, tests of blocks, tests with payloads of the Engine API | Works, on the EVM alone and through the import and the database. Osaka, BPO1 and BPO2 of tests@v21.0.3: 50,476 passed, 0 failed, 0 skipped, in each of the three ways (`evm`, `client`, `disk`) |
| The same through the Engine API (`apps/enginetest`) | The 83 with choices of the head and the 1,329 with payloads for the rules of Osaka: all passed |
| Blocks of the main network with witnesses | 147 of 147 come out as their headers say. None counts as valid. What is missing for that: the EVM has to tell what it has read from what it has only looked for, since a witness lacks the latter |
| Random blocks, against eth-rattle | 352,880 random blocks and 360,000 changed official tests: both clients say the same of each |
| Whether it can fail | 36 changed tests, 8 changed mainnet blocks and witnesses, and 12 broken clients: all noticed |
| Hive, over HTTP | `eels/consume-engine` for Osaka's EIPs 1,464 of 1,464, `eels/consume-enginex` for all of Osaka, BPO1 and BPO2 17,911 of 17,911, `eels/consume-reorg` 83 of 83. `eels/consume-sync` 9 of 9, `eels/consume-rlp` for five of the EIPs 301 of 301. Not covered: `ethereum/engine` and `ethereum/rpc-compat`, which begin with older forks |
| Most of this before a push | `tools/check.sh`, about a minute and a half |

### Next

1. The rest of hive: all of `eels/consume-rlp`, and `devp2p` with a chain that begins with Osaka
2. Longer chains of random blocks, with reorganizations

### Not tested

- Forks before Osaka, and Amsterdam

## Other nodes

The client talks to other nodes: it serves its blocks and transactions, and fetches what its consensus client names. [NET.md](NET.md) says how it works, with its options and limits.

| What | State |
|---|---|
| RLPx, discovery v4 with node records, fork identifiers, `eth/69` to `eth/71`, `snap/1` | Works between nodes of this client: in memory, on a simulated network with faults, and over 127.0.0.1 |
| Beside eth-rattle 0.3.0 on 127.0.0.1, with go-ethereum's private chain of 600 blocks (`tools/net_beside_others.py`) | 14 checks passed, 0 failed: blocks, receipts, whole states, transactions with blobs and discovery, in both directions |
| Clients with each other on 127.0.0.1 (`tools/net_sync.py`) | A new client fetches 800 blocks from the newest head alone, in 2 to 4 seconds, to the same state root. Also with a head that moves, another branch, payloads before their parents, SIGKILL on the way, and beside nodes that lie, say nothing, stop in the middle, or have an invalid block |
| Beside eth-rattle 0.3.0 on a chain of 800 blocks that begins with Osaka (`tools/net_sync.py --other`) | eth-rattle fetches it from this client, and a new one of this client from eth-rattle, to the same state root. Transactions go both ways, with blobs from eth-rattle to here |
| States for others (`tools/net_sync.py`, parts `states` and `snap`) | Whole states after blocks 800, 736 and 673 of 800, with every proof checked by `apps/peer`. eth-rattle 0.3.0 with `--sync snap` gets its state from this client |
| Beside Geth 1.17 behind Lighthouse 9 on a private network (`tools/network.py`) | Comes back to the head from an empty folder in about 30 seconds, 101 blocks, with Geth as its only peer. 137 blocks compared afterwards: no difference |
| Tests of the packages `keys`, `wire`, `net`, `curve` and `peers` | 74 passed, 0 failed, 0 skipped. With vectors of EIP-8, EIP-2481, EIP-778, FIPS 197, NIST and go-ethereum |
| Hostile nodes | Tests for bad starts, floods, silence, false answers and random changes. All limits are in one file |
| Secrets | libsecp256k1 does the work with the key. AES has no branches or places that depend on secrets in its source, but nobody has looked at the machine code |

### Next

1. go-ethereum's test program for devp2p, by itself or in hive
2. A driver for the sync by snapshots, and discovery v5

### Not tested

- A public network, and other clients than eth-rattle and Geth
- `eth/69` and `eth/70` with another client, IPv6 with real sockets, speed, and long runs
