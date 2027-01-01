# Ethereum's official tests

`apps/ethtest` runs the tests that the [execution-specs](https://github.com/ethereum/execution-specs/releases) release as fixtures. Unpack a release, then

```
blood build apps/ethtest -o ethtest
./ethtest --through client fixtures                    # everything, on the client's own import and database
./ethtest --through client fixtures/state_tests/for_osaka/osaka
./ethtest --through client --only clz_from_set_code fixtures/state_tests/for_osaka/osaka
```

The whole release (15 GB) takes half a minute with 12 threads. `--part 3/24` runs each 24th file from the third on. `--only TEXT` runs the tests with this text in their names, and says all it knows about each. `ethtest` without arguments lists the other options.

It ends with 0 if no test failed, with 1 if one did, and with 2 if none was checked.

## Before a push

```
tools/check.sh fixtures [mainnet]
```

It checks and builds the workspace, then runs all tests with `evm` and with `client`, a part of them with `disk`, tests through the Engine API, chains with branches, and a part of the mainnet blocks. Beside that it runs the tests in all packages, and compares their number with that of the workspace; `TESTS=0` leaves them out. If a folder of the tests is missing, it says so and stops. That takes about seven minutes with 8 threads on a busy machine, and five without the packages. Which part depends on the commit, and so does the order for the chains, so that over time all have their turn. With `RATTLE=PROGRAM`, eth-rattle's client, it makes four new trees too.

## Ways to run a test

| `--through` | What runs | Database |
|---|---|---|
| `evm` | `vendor/evm` alone, with the whole state in memory | none |
| `client` | `pkg/chain`, `pkg/state` and `pkg/store`, as in the client | files in memory |
| `disk` | the same | files on the disk |

If a test passes with `evm` and fails with `client`, the fault is in the client's own packages.

With `client` and `disk` each block goes through these steps:

1. The database is opened. It has to be at the last valid block. All accounts, slots and codes are read, tries are made anew from them, and these have to give the state root and each node that the database has.
2. If the block is valid, the client first gets the same block with one bit of its state root turned. It has to refuse that, for the state root.
3. The client gets the block. A valid one has to be there afterwards, with its header, its number, and receipts that give the root in its header. After any other the database has to be as before.
4. The database is closed.

After the last block it is opened once more, every account is compared with the state in the test, and the head goes back to the first block and forward again. A state test becomes a block with nothing but a state.

Step 2 isn't part of the official tests. None of them, for the forks here, has a block with only a wrong state root, so a client that never compares it passes them all.

## What is compared

- State tests: the fields of the transaction against its bytes, whether it is valid, the reason if not, gas, success, the hash of the logs, and the state root.
- Tests of blocks: the first state root, whether each block is valid, the reason if not, and the hash of the last block. The hash covers the state root, the receipts, the gas and all else in the header.
- Blocks of Amsterdam: also the access list that comes with a valid one. It has to have the hash of the header, keep all rules for lists, and come back with the same bytes when it is read and written again. The files of `tools/random-blocks.py` have no lists, only the hash.
- With `client` and `disk`, each valid block is built again from its transactions, and has to have the same bytes and the same list.
- Tests with payloads of the Engine API: also the block's hash, the hashes of the blobs, and the calls that have to fail with -32602. The Engine API itself isn't tested here, since the runner builds the blocks from the payloads. `apps/enginetest` does that.

A reason has to have the exact name that the test gives, or one of them if there are several.

A test counts as passed only if all of this was compared. These are skipped, each with its reason in the summary:

- forks before Osaka
- tests that call a contract that the EVM lacks (now it has all those of Osaka)
- two forms: the one with first states in other files (`engine_x`), and the one with choices of the head (`reorg`), which `enginetest` runs

Each part of the tests runs in a program of its own. If that dies, or a test takes longer than `--seconds`, this test has failed, and the others go on.

## Results

tests@v21.0.3, 29 December 2026. "Before" are Osaka, BPO1, BPO2 and the changes between them, and "Amsterdam" is that fork, its two with other numbers of blobs, and the changes to and between them. No test failed, and none was skipped.

| Form | Before | Amsterdam |
|---|---:|---:|
| State tests | 14,664 | 16,907 |
| Blocks | 17,892 | 27,040 |
| Payloads of the Engine API | 17,911 | 27,085 |
| The same, syncing | 9 | 9 |
| Transactions alone | 94 | 94 |

`evm` and `client` give this for both, and `disk` for those before. Of Amsterdam's, `disk` runs the part that `tools/check.sh` takes.

evm-blood's own runner had 12,907 state tests passed and 1,757 skipped, and 16,083 tests of blocks passed and 1,784 skipped, since contracts for pairings, KZG and BLS12-381 were missing. While they were, this one had the same for state tests, and 25 more tests of blocks passed. These 25 are the change from Osaka to BPO1, which the other runner leaves out.

## Blocks of the main network

`ethtest` also takes files with a real block and a witness: `block` is its RLP, and `witness` has `headers` (as `eth_getBlockByNumber` gives them), `state` (nodes of the tries) and `codes`. The block runs by itself, on the parts of the state that are in the witness, through `Chain.check_alone`. The headers have to have the hashes that they name, and to follow one another. Nodes and codes are found by their hashes.

Such a block can end in four ways:

| Word | What it says |
|---|---|
| `passed` | The client says that the block is valid |
| `failed` | Something comes out otherwise, or the client refuses the block |
| `skipped` | It calls a contract that the EVM lacks, or is of another fork |

All 147 blocks at hand, from 26,687,119 on, are `passed`. The client reads just what the witness has, and if the witness lacks something it says so.

With a witness, `ethtest` runs without helpers by default. To check the same blocks with three helpers, run `ethtest --threads 1 --helpers 3 --only .json FOLDER`. The notes show how many transactions the client took from a helper, ran again or ran directly. Add `--shake 7319` to introduce delays, interruptions and wrong guesses. The gas used and the state root must agree with the header in all three runs.

### Beside other clients

```
tools/race.py FOLDER ROUNDS NAME=KIND:PROGRAM ... --cpus 0-15 --pause 200 --warm 27 --final --quiet 0.7
```

How long each client takes for the same 147 blocks, from `engine_newPayload` to `VALID` and for the choice of the head after it. The clients take turns, each turn starts anew from the same first files, and each block comes 200 ms after the one before. The chain begins with a genesis block that has what the 147 blocks read, so a few contracts see other block numbers and the gas differs a little.

Milliseconds for a block on a server with 16 cores (32 threads) of a Xeon at 2.2 GHz where nothing else ran, on 16 threads with a core each and on 4. For each block the middle one of five rounds counts:

| | 16 cores, mean | 95 of 100 under | longest | the head, mean | 4 cores, mean | 95 of 100 under | longest |
|---|--:|--:|--:|--:|--:|--:|--:|
| ethrex, RocksDB | 14.2 | 22.7 | 30.1 | 1.4 | 26.2 | 40.9 | 54.7 |
| ethrex, ethrexdb | 16.4 | 25.5 | 29.8 | 1.2 | not run | | |
| ethblood | 20.4 | 34.5 | 45.8 | 0.8 | 38.4 | 59.2 | 78.8 |
| eth-rattle | 21.5 | 35.8 | 41.7 | 0.5 | 33.5 | 51.3 | 68.8 |
| Reth | 27.1 | 42.5 | 57.0 | 1.1 | 63.0 | 96.7 | 119.3 |
| Geth | 54.4 | 88.3 | 119.6 | 8.9 | 64.4 | 108.0 | 145.2 |

The middle blocks of the five rounds with 16 cores were 19.5 to 20.0 ms here, 20.1 to 21.1 for eth-rattle and 13.5 to 14.1 for ethrex. With 4 cores they were 36.5 to 37.9, 32.3 to 32.5 and 24.9 to 25.4.

**Blocks that make a client read codes** (`tools/hostile-blocks.sh`, `window`). Each transaction asks for the sizes of long codes, all others than the one before. The middle of seven rounds, in milliseconds:

| | Gas each | 16 cores | 4 | 1 |
|---|---|--:|--:|--:|
| ethblood | 280,000 | 38 | 61 | 48 |
| eth-rattle | | 55 | 77 | 192 |
| Geth | | 63 | 70 | 245 |
| ethblood | 1,000,000 | 34 | 42 | 33 |
| eth-rattle | | 38 | 63 | 159 |
| Geth | | 33 | 35 | 161 |

With 16 cores and 280,000 gas, eth-rattle's rounds went from 50 to 79 ms, and ours with 4 cores from 59 to 83.

**What this doesn't show:** the state is small and in memory, so nothing waits for a disk. In a real state, reading decides a good part of the time, and there the order may be another one. It is one machine, and 147 blocks of one day. Each client had its default settings, without other nodes, and nobody from the other clients has looked at how they were run.

| Client | Version | SHA-256 of the program | Settings beside ports and folders |
|---|---|---|---|
| Geth | 1.17.12 (d3ba1c85), the official build | `06087cb7…67c2d1` | `--syncmode full` |
| Reth | 2.12.1 (749867fe), the official build | `9a1e5761…e9e8c26` | its defaults: it saves blocks to the disk every 50 blocks |
| ethrex | 35.0.0 (f698a922), the official build | `eef3f872…0096f6` | its defaults with RocksDB, and once more with `--storage-backend ethrexdb` |
| eth-rattle | 0.3.1 | `96a335b0…f89260e9` | its defaults |

## Random blocks, against another client

`tools/random-blocks.py ETHTEST RANDOM_BLOCKS SEED COUNT` compares this client with [eth-rattle](https://github.com/alt-research/eth-rattle). Its tool `tools/random_blocks` makes a first state at random, with contracts that share a few slots, and a block of up to 40 transactions of all types. Then it changes copies of that block. In most of them the hashes fit again, so that only the rules can tell what is wrong. Both clients have to agree on whether each block is valid, and on all that the hash of a valid one covers. The reasons for a refusal are only counted, since a block can have two and each client names the first that it sees.

`tools/changed-tests.py ETHTEST CONFORMANCE FIXTURES SEED COUNT` starts from the official state tests instead, so that all instructions and precompiled contracts have their turn. It changes the code of the contracts, storage, balances, the block and the transaction, and signs the transaction again. Nobody knows what has to come out then. So this client says it first, and eth-rattle's `tests/conformance` has to find the same state root and the same hash of the logs, or refuse the transaction too.

| What | Compared | Different |
|---|---:|---:|
| Random blocks through the import (`client`), seeds 11 to 13 | 352,880 blocks: 77,543 valid for both, 275,337 refused by both | 0 |
| The same with the version whose helpers read without the lock of the database, seeds 770011 and 770012 | 117,790 blocks: 26,066 valid for both, 91,724 refused by both | 0 |
| Random blocks of Amsterdam through the import, seeds 880001 and 880002 | 136,020 blocks: 36,256 valid for both, 99,764 refused by both | 0 |
| The same with the version whose helpers read without the lock, seed 770013 | 56,090 blocks: 14,875 valid for both, 41,215 refused by both | 0 |
| The first block of Amsterdam, after one of BPO2, through the import, seed 880003 | 100,420 blocks: 22,250 valid for both, 78,170 refused by both | 0 |
| Both kinds as payloads through the Engine API, many with a wrong access list, seed 880004 | 55,965 payloads: 16,940 valid for both, 38,438 refused by both, and 587 without a verdict | 0 |
| Changed official tests on the EVM (`evm`), seeds 11 to 13 | 300,000: 294,891 with the same result, 5,109 refused by both | 0 |
| The same through the import (`client`), seeds 911 to 913 | 60,000: 58,975 with the same result, 1,025 refused by both | 0 |

The payloads without a verdict have a parent that nobody knows (445), or a time before the fork (142). In 14,288 only the list was changed: an entry too many or too few, another order, another part or value, or any change to its bytes. 3,599 of these changes left it as it was, and the other 10,689 were refused by both. The last two rows used a version of eth-rattle's generator that isn't on its main branch: it makes the first block of the fork, and payloads.

An earlier version of the second one found that `ethtest` gave state tests no hashes of older blocks. It also made first states with accounts that have no code, nonce and balance, and there the two clients gave different roots, so it doesn't make them any more. [Below](#accounts-with-nothing-in-them) is which one is right.

To see what these comparisons find, 13 rules were broken one at a time in a copy of the client, which then got 9,350 random blocks and 6,000 changed tests:

| What was broken | Blocks that differ | Tests that differ |
|---|---:|---:|
| A cold account costs 2,500 gas instead of 2,600 | 1,479 | 1,941 |
| A creation keeps a 63rd of the gas, not a 64th | 107 | 91 |
| Emptying a slot gives 4,801 gas back, not 4,800 | 583 | 229 |
| A quarter of the gas can come back, not a fifth | 648 | 98 |
| Data has no lowest price (EIP-7623) | 808 | 278 |
| Each authorization gives gas back, also for a new account | 0 | 263 |
| The coinbase isn't warm at first | 851 | 89 |
| SSTORE also runs with exactly 2,300 gas | 0 | 0 |
| A code can be a byte longer | 0 | 1 |
| Transient storage stays for the next transaction | 0 | 0 |
| The header isn't compared with its parent's | 592 | 0 |
| The hash of the requests isn't compared | 124 | 0 |
| The state root isn't compared | 2,680 | 0 |

So 11 of 13 are found. The other two aren't: the changed tests have one transaction each, the random blocks have no transient storage, and exactly 2,300 gas is too rare. The official tests for Osaka find both: 10 of them fail for the gas and 2 for transient storage. The last three rules aren't part of the EVM alone, on which the changed tests ran here.

### Accounts with nothing in them

An account without nonce, balance and code can only come from the first state of a test. eth-rattle keeps it until a transaction touches it. This client leaves it out of the state root from the start.

The Python specs say that **keeping it is right**. Their own functions for Osaka (execution-specs, commit 2f3393a8) gave this for a state with such an account:

| After | In the state root |
|---|---|
| the first state | yes |
| a transfer between two others | yes |
| being read | yes |
| a fee or a withdrawal for it, also of 0 | no |

A call that sends 0 doesn't remove it either, since the specs move ether only if there is some. So `state_root` is wrong here for such a first state. No official test for Osaka, BPO1 and BPO2 has one that shows it. On a real network it can't happen: [EIP-7523](https://eips.ethereum.org/EIPS/eip-7523) says that there have been no such accounts since the Merge. The random tests leave them out.

## Random chains with branches

All of the above checks a block alone, or a chain that only grows. `tools/random-chains.py` gives a running client a tree of blocks over the Engine API.

```
tools/random-chains.py play ETHBLOOD SEED tools/chains/*.json.xz            # trees from the repository, only Python needed
tools/random-chains.py run ETHBLOOD RATTLE FIRST_SEED COUNT --beside RATTLE  # new trees, and eth-rattle with the same calls
tools/random-chains.py run ETHBLOOD RATTLE FIRST_SEED COUNT --amsterdam      # new trees that also go through this fork
```

`make` and `run` have [eth-rattle](https://github.com/alt-research/eth-rattle)'s client build the blocks on random parents: 50 to 345 of them, up to number 197, from Osaka over BPO1 to BPO2, with all types of transactions. A seventh to almost a half are invalid: a wrong root, a wrong hash, too much gas, a parent that nobody has, and so on, and children of such blocks. The file also has what is true after each block. With `--amsterdam` the trees go on through that fork, at different times on each branch, with payloads that have access lists and slots, requests of builders, the new opcodes and more than 2^24 gas. Every third or fourth invalid block there has a wrong access list: another order, an account twice, missing or too many, or another number in it. Some are no lists at all.

`play` then makes a random plan from the seed:

- children before their parents, blocks twice, and two blocks at once over two connections
- heads that go back (up to 197 blocks), to another branch (with up to 152 blocks undone), and forward again, also to before the finalized block, unknown ones, and invalid ones
- safe and finalized blocks that move along, or don't fit the head
- blocks that the client has to build on a head
- `--kills N`: SIGTERM and SIGKILL between calls, in the middle of them, during the start, and while the database is tidied up. Then the client starts again with the same files
- `--damage N`: after a part of the plan, one file of the database gets a changed bit, byte or sector, is cut, gets longer, or is gone. This is done N times, each time with a new copy. At last each log and the note of how far they go are removed, one at a time

A model in the tool, written after the [Engine API's specification](https://github.com/ethereum/execution-apis/tree/main/src/engine), says which answers are right. Between the steps the tool asks for blocks, balances, slots, proofs, receipts, logs, transactions and calls, at the head, at older blocks and on both sides of a branch, and it asks while blocks are imported too. `--test-tables` makes the client's database save and merge its small files all the time, so that a short chain reaches this code as well.

The same seed gives the same blocks and the same calls. The moments of the kills depend on the machine, so a fault after a kill may need a few tries.

### Answers that are left open

These differ between the clients, and the specification allows both. They are counted apart:

- A block whose parent is missing: this client says SYNCING and forgets the block. eth-rattle keeps it and runs it once the parent comes, so later it may know a block that this client doesn't.
- The child of an invalid block: INVALID, or SYNCING if the client doesn't remember the parent. This client remembers the last 256 invalid blocks, and none after a start.
- A state that isn't kept any more: the error for exactly that is fine, a wrong value or another error isn't.
- An access list whose parts are right and whose order is wrong: this client and Geth name the last valid block, eth-rattle none.

### Results

28 December 2026, 100 new trees (seeds 2001 to 2100), each with 8 kills and 20 changed files. eth-rattle, main of the same day, got the same calls without kills:

| What | Count | Wrong |
|---|---:|---:|
| Answers of this client that were checked, between the steps | 263,249 | 0 |
| The same, asked by two others while blocks are imported | 387,892 | 0 |
| Valid blocks taken, and invalid ones refused | 9,986 and 2,370 | 0 |
| Heads that go back, and to another branch | 860 and 1,561 | 0 |
| Heads before the finalized block | 120 | 0 |
| Blocks built on a head | 708 | 0 |
| Starts after SIGTERM | 151 | 0 |
| Starts after SIGKILL: 414 in the middle of something, 235 between two calls or right after one | 649 | 0 |
| Kills while it starts | 195 | 0 |

"Wrong" also means a finalized block that is gone after a stop, or a head that isn't one of the last two choices.

29 December 2026, 150 new trees with `--amsterdam` (seeds 1000 to 1149), each with 8 kills and 4 changed files, and eth-rattle v0.3.1 beside it with the same calls. Each tree goes from BPO2 to Amsterdam on most of its branches:

| What | Count | Wrong |
|---|---:|---:|
| Blocks in the trees: valid before the fork, valid in it, invalid in it | 7,440, 9,589 and 3,107 | |
| Of the invalid ones: with a wrong access list, with one that can't be read | 462 and 118 | |
| Answers of this client that were checked, between the steps and beside blocks | 423,155 and 567,812 | 0 |
| The same of eth-rattle | 431,138 and 404,126 | 0 |
| Heads that go back, and to another branch | 1,703 and 2,085 | 0 |
| Blocks built on a head | 1,086 | 0 |
| Kills, and stops by SIGTERM | 1,312 and 188 | 0 |
| Changed files: the client didn't start and said why, wasn't affected, gave an error, came back with older heads and said so | 509, 358, 75 and 26 | 0 |

This found one fault: for an access list that can't be read, the client named the last valid block, where the Engine API wants no hash.

400 more on the same day (seeds 71523 to 71922, with the same number of kills and changes) had 2,621,112 answers of this client and 2,269,971 of eth-rattle, and none was wrong. They found two faults of the tool:

- Both clients refuse an access list in which only the order is wrong, or something is there twice. eth-rattle gives no hash with that, and this client and Geth name the last valid block. The Engine API allows both, since EIP-7928 also defines the order. The tool now allows both too, for these lists only.
- After a start the tool asked for the state of an old block that isn't kept, and took the right error for damage. That stopped seed 71785 before its changes to the files, which it passes since the tool was corrected.

114,000 more questions were about states that aren't kept, and got the error for that. Any other error counts as wrong. Of about 26,000 calls that both clients got, 718 had different answers, all of the kinds above: 648 times one said SYNCING and the other INVALID, and 70 times this client said SYNCING and eth-rattle VALID.

60 more (seeds 930000 to 930059, each with 4 kills and 5 changed files) ran since transactions run side by side by the access list. None had a wrong answer.

What became of the 2,000 changed files:

| The client | Times |
|---|---:|
| didn't start, and said why | 1,298 |
| wasn't affected | 349 |
| started, and gave an error as soon as it needed the changed part | 178 |
| came back with an older head, and said so | 135 |
| came back without the safe or the finalized block, and said so | 32 |
| came back with a head that nobody has chosen, and said so | 8 |
| answered wrongly, or lost something without a word | 0 |

The last row wasn't always 0. In the first runs a changed `index` made the client forget the safe and the finalized block, and sometimes the head, without a word: 14 times in 80 changes. Now it says so.

At first the tool only removed a file by chance, and nobody noticed that a missing log could cost blocks without a word, namely the newer one of two. One of the first runs with other seeds found it (seed 371429). Since then the client has a note of how far its log goes, and the tool removes each log in turn. 29 December 2026, seeds 62 to 71 with 45 changes for each of four chains, 1,888 in all: 1,147 didn't start and said why, 483 weren't affected, 232 gave an error, 26 came back with another head or without the safe or finalized block and said so, and none was wrong. The client without the note was wrong in the same place again with seed 65.

### Which faults it finds

29 faults were put into the client, one at a time, in the parts for branches and saving. Each faulty client got 8 trees with 8 kills each.

| What was broken | Where | Trees that notice it, of 8 |
|---|---|---:|
| Going back leaves the number of the block that goes | `pkg/store` | 8 |
| A slot that becomes 0 stays in the flat table | `pkg/store` | 8 |
| An account that goes stays in the flat table | `pkg/store` | 8 |
| A state before the head leaves out one block | `pkg/store` | 8 |
| A slot before the head may be another account's | `pkg/store` | 8 |
| An old state takes what was there before the newest change, not the oldest | `pkg/store` | 8 |
| The head goes back without the state | `pkg/store` | 8 |
| Transactions of a branch that is left stay in the index | `pkg/live` | 8 |
| The front keeps the places of transactions that go | `pkg/live` | 8 |
| The choice isn't read after a start | `pkg/live` | 8 |
| A number is looked up without moving the state to the head | `pkg/live` | 8 |
| A parent that isn't here makes a block invalid | `pkg/live` | 8 |
| The trie in memory stays as it is after a wrong root | `pkg/store` | 8 |
| A kept state of another branch is taken for the right one | `pkg/store` | 7 |
| An invalid block isn't remembered | `pkg/live` | 6 |
| Safe and finalized blocks may be anywhere | `pkg/rpc` | 6 |
| The finalized block isn't kept if the head stays | `pkg/live` | 6 |
| A block runs on the state of its parent's brother | `pkg/chain` | 6 |
| A kept state goes while somebody reads it | `pkg/store` | 6 |
| The front keeps the block after a head that goes back | `pkg/live` | 5 |
| The last valid block is just the parent | `pkg/live` | 5 |
| The state of the head isn't kept when the head goes far back | `pkg/live` | 4 |
| A head before the finalized block gets a block built | `pkg/rpc` | 4 |
| The head is written first, and the block a little later | `pkg/store` | 3 |
| The index gives the place of the block, one too high | `pkg/live` | 3 |
| The state isn't moved if the number is the same | `pkg/live` | 2 |
| The hashes of older blocks are those of the last branch | `pkg/chain` | 2 |
| The head is written before the state | `pkg/store` | 2 |
| The front doesn't look for a gap | `pkg/live` | 0 |

28 of 29 are found. Nobody can see the last one: the blocks that are kept ready never have a gap, since 128 new ones push out all older ones, so this check is only a safeguard.

The list and the test changed on the way:

- Two faults were missed at first because of the test. Calls only read slots, now also balances and hashes of blocks. And beside the blocks, every error counted as a state that isn't kept, so a state that was taken away while somebody read it went unnoticed. Since then only the right error counts, and all runs above were made again.
- Two other faults had no effect at all and gave way to real ones.
- A fault that only 2 or 3 of 8 trees find is easily missed by the few trees in `tools/check.sh`, so new trees are worth their time after a change to these packages.

### Not covered

- A power cut, where the disk loses what the system hadn't written yet. SIGKILL doesn't do that, neither here nor in `tools/crash.sh`. [The next part](#power-cuts-and-files-that-dont-belong-together) does it with a chain without branches.
- Chains of thousands of blocks. The longest branch here has 197.

The ideas come from others, the code doesn't: the table of crashes and reorganizations in Geth's `blockchain_repair_test.go`, Reth's tests of its engine tree and its random forks, hive's engine tests, and eth-rattle's `tools/power_cuts`.

## Right blocks with random damage

A wrong block that somebody makes on purpose is nearly right. `tools/damaged-payloads.py` takes the trees above, and before it gives a right block to the client it gives it a thousand others made of that one:

```
tools/damaged-payloads.py ETHBLOOD COUNT SEED tools/chains/*.json.xz    # COUNT damaged ones before each right block
tools/damaged-payloads.py ETHBLOOD COUNT SEED blobs                     # COUNT damaged transactions with blobs for the pool
```

- other values, kinds and characters in any field of the payload, and fields that are missing
- withdrawals, requests and blob hashes that are changed, added or gone
- transactions of all types and the access list with changed bytes, or taken apart and put together again with other parts, so that they can still be read; other orders, and transactions of other blocks
- seven of eight have the block hash that belongs to them now, or else the client would look no further

No answer may be an internal error, and the client may not end. It may call such a block valid only if the parent, state root, receipts root, bloom, number, gas, fees, access list, requests and the accounts and amounts of the withdrawals are those of the right one, and the transactions are the same ones. What is left is free: the coinbase if it gets nothing, the extra data, a time within its limits. After the damaged ones the right block has to be valid.

The same damage in small, on the parsing code itself and without a program around it: `damaged_tests.blood` in `pkg/live` (engine requests) and `pkg/net` (answers of other nodes, as the client reads them behind the [other process](DESIGN.md#other-nodes-in-a-process-of-their-own)), and tests in `pkg/access_list` and `pkg/peers`. They have a constant for the number of rounds and one for the seed.

## Power cuts, and files that don't belong together

```
tools/torn-store.py cuts ETHBLOOD COUNT [SEED]
tools/torn-store.py branches ETHBLOOD COUNT [SEED]
tools/torn-store.py kills ETHBLOOD COUNT [SEED]
tools/torn-store.py logs ETHBLOOD COUNT [SEED]
tools/torn-store.py mixed ETHBLOOD COUNT [SEED]
tools/torn-store.py logs-branches|mixed-branches ETHBLOOD COUNT [SEED]
```

`cuts` has strace write down every call of a client that changes a file: its first start, 64 blocks, a kill, stops and more starts, with small tables, so that the database saves and merges its files all the time. That is about 10,000 calls, 180 of them in the first start. Then it picks a call, and makes the folder as a disk could have it if the power went away right there: what was synced is there, and of all else any part, by pages of 4 KiB or sectors of 512 bytes. Of the changes of names in a folder that weren't synced any number of the last ones may be missing. Every fourth cut is in the first start, and another fourth right before or after a call that makes, renames or removes a file. After it, a client has to start, know the right state, go on with six blocks, and look at everything with `--examine on`. A block has to be there if two syncs that began after its choice as the head had ended before the cut: one of the log, and one of the file with the block itself ([DESIGN.md](DESIGN.md#old-blocks)). The tool sees that in the calls and doesn't ask the client. Others may be missing, but never more than 16 ([DESIGN.md](DESIGN.md#what-is-on-the-disk-when)), and at no call of all may more than 16 wait for a sync. A sixth of the cuts leaves out one write in the middle of what wasn't synced and keeps all after it (`hole`), and then the client also has to say that something is lost. So it has to whenever its note of what was written last (`last`) speaks of later blocks than it has. Another sixth (`names`) lets any of the changes of names be missing, not only the last ones. ext4 isn't that bad, but nothing promises it. Most disks sync faster than blocks come here, so nearly nothing would be waiting: strace holds each sync of the log back by 0, 0.1, 0.7 and 3 seconds, one of these for each start, and every fourth cut is where blocks wait. The start with 3 seconds gets 28 blocks and no table that becomes a file, so that a client without a limit has more than 16 waiting. Before that, the tool checks itself: all calls, one after the other, have to give the folder that the real client left.

The client keeps only 20 blocks there, in files of 4, or of 16 if the seed is even, so it packs some and gives some up on the way. The last 20 have to be there with their transactions and receipts, and older ones have to be right or gone.

`branches` does the same with a chain that isn't a line. After about every third block the head goes one to three blocks back, gets up to one block more than that on another branch, with other transactions, and comes back. So the state moves both ways between two syncs, and a cut can leave the head on either branch or where they part. Wherever it is, the state has to be right there, and the client has to take the blocks of the first branch from there on.

`kills` takes the chain with branches and the folder as it was between two of its calls, with all that was written until then. That is what `kill -9` leaves at that moment. Most of the moments are at an answer, before the client has written anything more. No choice that was answered may be gone then, the client may not say that something is lost, and the state has to be right. [More below](#right-after-an-answer).

`logs` cuts the end off one of the database's logs or removes it, at any byte that was synced, too. A power cut can't do that. The client may start with an older head if it says so, wherever the cut is, or refuse. The older blocks have to be there all the same, although such a log can say which file they moved to.

`mixed` puts files of two moments into one folder, all of them or just one, or changes two files. The client may refuse to start if it says why, and it may come back with an older head.

`logs-branches` and `mixed-branches` do the same with the chain of `branches`.

29 December 2026, 1,200 cuts with seeds 11 to 13, of a client whose blocks have their answer before they are synced:

| Cuts: what was there of what wasn't synced | Times | Without the last blocks, and it said so | The same without a word | Wrong |
|---|---:|---:|---:|---:|
| Nothing | 109 | 0 | 31 | 0 |
| Some of the calls | 125 | 0 | 26 | 0 |
| Some of the pages | 118 | 16 | 18 | 0 |
| Some of the sectors | 104 | 15 | 8 | 0 |
| All but one write in the middle | 249 | 61 | 0 | 0 |
| One of these for each file by itself | 360 | 41 | 53 | 0 |
| Everything | 135 | 0 | 0 | 0 |

One block was gone 136 times, 2 to 4 were 43 times, and 5 to 16 were 90 times. "Without a word" is a log that ends exactly between two batches: "nothing" and "some of the calls" always leave one like that, if they leave less than all. That client had no note yet of how far its log goes. The one that has it was cut 800 times with seeds 61 and 62: 635 times nothing was lost, 122 times it said so, and 43 times the note was lost together with the blocks, which nobody can see. None was wrong.

With blocks that also run ahead on several cores, 900 more with seeds 41 to 43 were right too, 203 of them without the last blocks. Before all that, 6,000 cuts of clients that synced each block before its answer lost nothing at all.

**Can the tool fail?** Eleven clients with one fault each:

| Fault | Cuts | Wrong | Blocks that waited |
|---|---:|---:|---:|
| Never syncs the log and believes it has | 600 | 99 | 30 |
| Never syncs the log and has no limit for how many blocks wait | 600 | 16 | 30 |
| Has no limit | 120 | 11 | 28 |
| Lets 40 blocks wait | 120 | 8 | 28 |
| Counts syncs that it doesn't make, beside the answers only | 300 | 34 | |
| Notes more as synced than was | 300 | 19 | |
| Doesn't mention a gap in the log | 300 | 15 | |
| Doesn't sync the older log before the newer one begins | 300 | 6 | |
| Never syncs a folder | 200 | 73 with `names`, 0 without | |
| New files don't sync their folder, but the next list of files does | 400 | 0 | |
| Doesn't notice a sector that is missing in a batch of zeros | 600 | 0, but a test of `pkg/store` fails | |

"Blocks that waited" is the most at any call. The right client has 16 there, and each number above that is wrong by itself, whether a cut comes at that call or not. At first the tool had only the cuts for that. Then a client without a limit passed 300 of them: each start had only 16 blocks, so no more could wait.

The right client had 4,000 cuts with seeds 701 to 704 later that day, 673 of them with `names`, and none was wrong. In 850 the last blocks were gone: one in 331, 2 to 4 in 174, and 5 to 16 in 345. 900 cut logs and 300 mixed folders were right too. With the longer start, 1,000 more cuts, 300 logs and 100 mixed folders were right.

**With branches**, 2,400 cuts with seeds 21 to 23 were right too. In 515 of them the head was on another branch afterwards. 2,078 lost nothing, 154 lost one block, 135 lost 2 to 4 and 33 lost 5 to 16. A client that never syncs its log and believes it has was wrong in 31 of 300.

The same day, with the reads of long values without a lock (seeds 41 to 53): 800 cuts of a chain with branches and 400 of one without, 1,200 folders with files of two moments of a chain with branches, and 1,200 logs of such a chain that were cut or removed, all right. Of 200 such logs, a client that keeps silent about lost blocks was wrong in 15. The logs found a fault: if the head had gone to another branch, and the safe block that was named before wasn't on it, the client said after a new start that this block was lost. It wasn't. Now the client says that only if it doesn't have the block (`pkg/live/index_tests.blood`).

500 cut or missing logs gave no wrong answer either (seed 63):

| | Nothing was lost | An older head, and it said so | Didn't start, and said why |
|---|---:|---:|---:|
| The newest log is cut | 180 | 75 | 26 |
| The newest log is gone | 42 | 0 | 14 |
| The older one of two is cut | 28 | 0 | 86 |
| The older one is gone | 13 | 0 | 36 |

Before there was a note of how far the log goes, 9 of 149 cuts of the newest log cost blocks without a word. `pkg/store/last_tests.blood` cuts a log at each byte near the ends of its batches and at some others, and all of its 3,000 bytes once: with the note nothing is lost in silence, and without it just the ends of batches are.

| Mixed: the client | One that synced each block first | This one |
|---|---:|---:|
| didn't start, and said why | 671 | 307 |
| came back with an older head | 162 | 35 |
| wasn't affected | 141 | 51 |
| went on, and only a look at everything (`--examine on`) found the fault | 20 | 5 |
| gave an error for a block that it couldn't read | 5 | 2 |
| wasn't tried, since a port was taken | 1 | 0 |
| answered wrongly | 0 | 0 |

### Right after an answer

The state after a block is written after its answer, and so is a choice of the head that comes before that ([DESIGN.md](DESIGN.md#the-state-after-a-block-comes-after-the-answer)). A client that ends in between has to go on from the block's own bytes and from the file `choices`. That gap is a few milliseconds long, and **the older ways to kill the client or to take the power away hit it rarely or never**. So a "0 wrong" of these says little about it. `kills` was made for it. Each write takes up to 30 ms there, so that the gap is wide. The tool looks for the answers after which the state or the choice isn't in the log yet, and most of the kills come right there. Before the client goes on, `--examine on` looks at everything in a copy, since the next block can cover up what is wrong.

Clients with one fault each just there, 29 December 2026, 200 cases of each kind and 6 chains with 30 kills each. The numbers are cases that were wrong:

| Fault | `kills` | `cuts` | `branches` | `bad-disk.py` | `random-chains.py` |
|---|---:|---:|---:|---:|---:|
| Doesn't take from the file `choices` what the log lacks: a choice is gone | 84 | 0 | 0 | 8 | 0 |
| Says at the start that the late state is there, and doesn't write it | 135 | 5 | 2 | 14 | 3 |
| Forgets the late state at the start | 111 | 0 | 0 | 4 | 0 |
| Leaves the row that says "this block comes next": doesn't start again after an orderly end | all | all | all | 200 | 6 |
| None | 0 | 0 | 0 | 0 | 0 |

Only a look at everything finds the third one, also in `bad-disk.py`. After it has started, the client goes to the head that was chosen last, and that brings the state there by the block's own changes. So nobody outside can tell, and the start writes the state all the same, since a look at a folder should find it whole.

The right client had 1,400 kills with seeds 1 to 4, and none was wrong. In 888 of them the state wasn't in the log yet, and in 475 the last choice wasn't. In the chains, that was so at 471 answers for the state and at 38 for the choice: whoever names a final block with a choice makes the client write the state first, so the tool leaves it out in six of ten. 1,600 more with seeds 101, 102, 104 and 108 were right too.

`pkg/store/late_tests.blood` has the same in small: a kill with one, two and three choices waiting, a start that fails at each of its writes and loses power then, a choice without the block before it, damaged bytes in the file of the choices, and a late write that fails while somebody reads. Of seven faults on purpose, each made some of the package's tests fail.

### Old blocks

Blocks, receipts and changes lie in files beside the database since format 4, and old ones get packed or go ([DESIGN.md](DESIGN.md#old-blocks) has each step). These tests hold the order of the steps:

- `pkg/store/old_tests.blood` kills the store at every one of its more than 200 operations while blocks get packed and go, and again while older blocks come from outside. After each kill, a new start has to have all blocks that it says it has, and has to come to the same end.
- The same with a loss of power before and after every eighth write or sync, and with a disk that fails there. With 16 seeds it is each of them, once with blocks that wait for their sync and once without (`blood test pkg/store -k "a loss of power" --seeds 0:16`).
- `torn-store.py cuts` does it with the real client, as above.
- `tools/big-chain.py --old BLOCKS,SLACK,IN_FILE` takes a client through a chain of thousands of blocks with kills, while readers ask for old blocks. In the end each block that has to be there is compared, with its list of accesses, and those before have to be gone. 29 December 2026, 3,000 blocks on a state of a million accounts and 1.2 million slots, Amsterdam from the third block on, `--old 600,32,64`: 25 kills with SIGKILL, and each start went on from the last block that had been chosen, in 0.13 to 0.69 s. The last 600 blocks were right with their lists, 2,366 of the 2,400 before them were gone, and 200 of 200 accounts and `--examine on` were right. A new block took 43 ms at the median and 108 at most, with 13,500 answers to readers per 500 blocks beside it, and the client had at most 577 MB with its files. The load was 23 to 25 with 32 threads, so these times are no measurement.
- `tools/old_blocks.py` compares old blocks that came from other nodes with Geth's ([NET.md](NET.md)).

The chain of `torn-store.py` and `bad-disk.py` begins with two blocks of Osaka, and all others are of Amsterdam, so they have lists of accesses. `--examine on` compares each list with the header's hash.

One of eight cuts comes at one of these steps on purpose, since most of them are short. What the client was doing with old blocks when the power went, on 29 December 2026:

| `cuts` | 16 blocks in a file (seeds 134, 144, 150) | 4 blocks in a file (seeds 151, 161) | Wrong |
|---|---:|---:|---:|
| A file is written with packed blocks (step 2) | 46 | 47 | 0 |
| It has its name, but the folder isn't synced (step 3) | 40 | 39 | 0 |
| The rows change, and both files are there (steps 4 and 5) | 157 | 294 | 0 |
| A file has gone, and the folder isn't synced (step 6, and the last one of blocks that are given up) | 542 | 219 | 0 |
| None of these | 715 | 601 | 0 |
| All | 1,500 | 1,200 | 0 |

A cut there costs no more than elsewhere: at most the last 16 blocks. 400 logs that were cut or removed, 480 faults of the disk and 400 mixed folders were right too, and so were as many of each and 1,200 more cuts with blocks without lists.

**Faults on purpose.** For each there is a client or a store with one step left out. The columns say how many of 300 cuts were wrong:

| Fault | 4 blocks in a file | 16 | `pkg/store` |
|---|---:|---:|---|
| The log gets synced beside the blocks, but never the files that it names | 2 | 5 | fails |
| A new log begins, or a table is saved, although the older log names blocks that aren't synced | 0 | 1 | fails |
| The name of a new file isn't synced | 34 | 59 | fails |
| A start doesn't look at the bytes of the last blocks | 10 | 14 | fails |
| A packed file is named before it is synced | 129 | 35 | fails |
| A file goes at once, although the rows that let go of it are only in the log | 15 | 6 | fails |
| The import doesn't hand over the list of accesses | 300 | | `ethtest` fails |
| Packing leaves out the list of accesses | 0 | | fails |
| A list that isn't kept is taken for a block from before Amsterdam | | | fails |
| Blocks from other nodes come without their lists | | | fails |
| The look at everything leaves out the lists | | | fails |
| A packed file is named before its name is synced | | | fails |
| A start doesn't write the bytes of the last blocks once more | | | fails |
| The end of the client saves a table that names blocks which were lost | | | fails |
| A state may still go back behind what was packed | | | fails |
| Siblings of a block stay when it is packed | | | fails |
| A file goes although a row still names it | | | fails |

The first two are hard to hit with cuts, so only the store's tests can be relied on for them. An earlier version of the second was wrong in 15 of 1,500 cuts. In these runs `cuts` couldn't see that packing leaves out a list, because `--examine` can't either: a block that came from others may lack it. Since then the tool also asks for the lists of the last 20 blocks (`engine_getPayloadBodiesByHashV2`) and compares them with the payloads. That client is now wrong in 28 of 40 cuts, and the right one in none.

Two more had no effect. If the log is synced before the files of its blocks, but nobody counts either until both are done, a start still finds the blocks that are missing. And before a new log begins, the blocks are synced up to three times, of which only the last one counts: the others are there so that it is short.

At first the client had only files of four blocks in this test. Then a client that never syncs these files was wrong once in 300 cuts: whenever some file is old enough, the client notes that with a sync of everything, and with four blocks in a file that happens all the time.

**What it costs a block.** The version before (blocks in the database) and this one in turns, three times each, on a machine that had other work (a load of 10 to 17 with 32 threads). Milliseconds, each the median of one run:

| | Before | With files |
|---|---|---|
| `newPayload`, blocks with 450 kB of data, 16 cores | 64.9, 58.6, 57.2 | 58.0, 55.2, 60.9 |
| The same, 4 cores | 59.8, 69.3, 64.1 | 56.8, 68.3, 54.2 |
| `newPayload`, blocks full of new slots, 16 cores | 84.7, 88.0, 90.4 | 77.2, 81.9, 95.1 |
| The same, 4 cores | 87.8, 81.5, 78.4 | 83.3, 79.5, 78.1 |
| `forkchoiceUpdated` after a block with 450 kB, 16 cores | 4.05, 3.37, 3.21 | 3.80, 3.92, 4.34 |
| The same, 4 cores | 3.24, 3.53, 3.91 | 3.65, 4.48, 3.47 |

So `newPayload` isn't slower. The choice of a large block may be, by about 0.4 ms: the client reads the block back, and that now comes from a file and not from the table in memory. The import of 40 blocks of the main network, five times each, took 85 to 114 ms a block before and 80 to 125 ms with files, which the load of 12 to 27 explains.

### A disk that fails

```
tools/bad-disk.py ETHBLOOD COUNT [SEED]
```

The blocks of a chain go to a client below which the disk fails at some moment: a small library stands before the C library's `pwrite`, `fdatasync` and `fsync`. A sync fails once, or all from then on, a write fails, the disk is full, or a write takes only half of its bytes. Or a write of the client's note fails, which may change nothing at all. After the others no answer may be `VALID`, although the disk may work again, and the client has to say once why. Then it ends by a kill or in an orderly way, and starts again: it has to go on from the last block that it chose, and to say so. The power goes twice, right before that new start and right after it. What the disk never got reads as zeros then. A byte counts as lost after a sync that failed, whatever later syncs say, until somebody writes it again, since that is what Linux does. After a loss of power the client has to have all blocks that a sync of the log and one of their own file had covered, and after the new start also the one that it said it goes on from. It has to go on with the next blocks, and `--examine on` has to be content.

| 29 December 2026, 400 cases with seed 2 | Cases | Of these, the disk lacked bytes before the new start | Wrong |
|---|---:|---:|---:|
| One sync fails | 80 | 46 | 0 |
| All syncs fail from then on | 80 | 42 | 0 |
| One write fails | 80 | 0 | 0 |
| The disk is full from then on | 80 | 0 | 0 |
| Half a write: the client writes the rest with a second call, and all goes on | 80 | 23 | 0 |

With seed 67, 600 more cases ran on the client that has a note of how far its log goes. In 100 of them a write of that note failed: all blocks came through, and the next start didn't call anything lost. None of the 600 was wrong, and in 150 the disk lacked bytes before the new start.

With format 6, where the state after a block is written after its answer, 2,400 cases with seeds 201 to 203 and 205 to 207 were right. They have a seventh kind of fault, a write of the file `choices` that fails, which may change nothing either.

**A disk that doesn't answer** (one more case for every seven of the others): from some sync on, none ends. The client takes blocks until 16 wait for the disk, and the next one waits too. SIGTERM has to end it all the same. In every case where it gets SIGTERM, it has to be gone within two seconds, with 0 as its answer and one line about it, and after the power cuts all blocks that a sync had covered have to be there. One case has a full pipe as stderr that nobody reads. On 29 December 2026, with seeds 5 and 91127: 540 cases as before, 77 whose syncs never end, and 2 with a full pipe, 0 wrong. The version before these tests ended just as fast, but said nothing, and the tool counts that as wrong.

That the sleeping sync stands in the program and not in the kernel is the limit of this: a disk that hangs inside Linux keeps every process that waits for it, also after SIGKILL. No test here has that.

The version before this test still called a block valid after the fault if it had been valid before and was among the last ones, and it said nothing on stderr. A version that doesn't write anything again at its start is wrong in 15 of 100 cases: a loss of power after the new start took up to three blocks that it had gone on from, and one folder didn't open anymore.

`pkg/store/sync_tests.blood` has the same with simulated disks, at each write and sync in turn, at each size of a disk and with each write cut in half, and `pkg/live/fault_tests.blood` with the whole node.

### A full disk

```
tools/full-disk.py ETHBLOOD COUNT [SEED]
```

Each client gets a disk of its own that gets full at some moment: when a file with packed blocks is written, a new block, the log, a table, a merge, the list of files or the note, or at any time. Again a small library stands before the C library. It counts the pages of the files in the client's folder, so a write takes what still fits and then fails, a new file may need room too, and what is deleted gives room back. That needs no root and no disk of its own.

No answer may be `VALID` from then on, although some room may come back, and the client has to say once why, and that the disk is full. In half of the cases it starts again while there is hardly any room: it may refuse if it says that the disk is full, or go on as far as it can. Once there is room, it has to start, go on from the last block that it chose, call nothing lost, take all the other blocks and stand `--examine on`.

29 December 2026, 840 cases with seeds 3 and 4, 0 wrong. In 17 the chain ended before the disk was full. 210 more with seed 8 were right too, and so were 900 with format 6 (seeds 204, 207 and 211). A first version of format 6 was wrong in 1 of 200 and in 2 of 200 cases with seed 204, not always the same ones: it said that the last blocks may be lost, although only the late state had found no room, which loses nothing.

| The first write that had no room | Cases |
|---|---:|
| A table | 219 |
| The log | 230 |
| The file of a new block | 138 |
| The list of files | 120 |
| A file with packed blocks | 76 |
| Something in the first start | 40 |

| A start while the disk was still full | Cases |
|---|---:|
| It didn't start, and said why | 86 |
| It started, and took no more blocks | 233 |
| It started, and took some more | 62 |
| It started, and took all | 2 |

Before this test the client only said "a file can't be written to the disk" or `Error.Io`. Now it adds how much room is left, and what to do.

Clients with one fault each, and the same ones with `bad-disk.py`:

| Fault | `full-disk.py`, 140 cases | `bad-disk.py`, 100 cases |
|---|---:|---:|
| Doesn't notice that a write to the log failed | 35 | 9 |
| Doesn't notice that a write of packed blocks failed | 13 | 0 |
| Doesn't notice that a write of a new block failed | 0 | 14 |
| Doesn't say that the disk is full | 137 | |

The third is harmless on a full disk, since the log has no room either then, and that write is noticed. If just the one write fails, it isn't, and `bad-disk.py` sees that. The second is the other way round: `bad-disk.py` rarely hits a write of packed blocks.

**Not covered:** what a real file system needs for itself, and quotas. Nobody has filled a real disk with this client yet.

### Folders of another version

```
tools/formats.py OLD NEW
```

A client of one format makes a folder, and one of the next format gets it, and the other way round: after a kill, after an orderly end, and without a single block. If the second one refuses, also with `--examine on`, it has to say which format the folder has and which one it needs. No file may have changed by then, neither in its bytes nor in its time, and the first client goes on from its head and takes the next block. A newer client may also go on with the folder. Then it has to do so from the same head and take the next block, and the older one has to refuse from then on. All of that held on 29 December 2026: formats 3 and 4, 4 and 5, and 5 and 6 refuse each other, 7 goes on with a folder of format 6, and 6 refuses one of format 7 ([DESIGN.md](DESIGN.md#the-database)).

A newer client that goes on has more to show, since the first merges write the old files anew. What went from format 6 to format 7:

| Folder | What happened to it | Result |
|---|---|---|
| Small ones with tiny tables, so that files are merged all the time | `torn-store.py` with `FIRST=` the older program: 300 kills, 300 power cuts, and 200 of either with branches | 0 wrong |
| 3 million accounts and 12 million slots, 3.6 GB, and 900 blocks with lists of accesses (`big-chain.py` with `--next`), twice | 13 kills each, the first 3 of them still with the older program. **No old file was merged before the last kill** | All 900 blocks, the whole state, and 200 of 200 accounts with their proofs are right |
| The same with tables of 1.5 MB (`--more "--test-tables 1500000"`), twice | 35 kills each, 3 of them still with the older program, while the files without a key went from 1,954 to 357, and from 2,062 to 553 | The same: all right |
| All four of the large ones afterwards | `bigstate renew` writes the rest anew, in 37 to 118 s | No file without a key is left, and the whole state is right |

**What the runs with small tables also found:** after a kill, a start could take minutes, with format 6 too: 140 and 154 s in the two runs, with the older program. If the table in memory was nearly full, the first write of the start did all merges that were due, and nobody got an answer until then. Now a start leaves them for later. Then the first blocks may meet more files than there should be, and in one run a block waited 41 s for a merge. That needs 40 files that wait for one, a first level of 3.6 GB where these settings want 6 MB, and a kill every few seconds. With the usual settings the starts took 0.3 to 2.7 s.

#### How long a new folder takes

Nobody has filled a folder with a whole public network yet, so these are estimates from what was measured in parts:

| Way | Measured | So a new folder takes about |
|---|---|---|
| Sync with the state from others (`--sync snap`, the usual way) | 25 million accounts and slots in 1 to 2 minutes, and 90 million in 5 to 7, from nodes on the same machine ([NET.md](NET.md#how-fast-a-large-state-comes)) | A test network of up to 100 million values: some minutes. Mainnet with 2.13 billion: 2 to 3 hours, if the others give 13 to 18 MB a second, and 330 GB on the disk |
| All blocks from the first one on (`--import`, `--sync blocks`) | 26.5 ms on average for real blocks of mainnet, on 16 cores, with a small state that is in memory | At least 45 minutes for 100,000 such blocks, and 7 to 8 hours for a million. With a large state it takes longer, and with small blocks it goes faster. Only for networks that begin with Osaka or later |

The older version can go on until the new one is at the head: give the new one another folder and other ports. Then stop the older one, and delete its folder.

### Whole files that come in, and ranges that go

```
tools/crash.sh CRASH FOLDER SEED ROUNDS fill
tools/torn-fill.py CRASH COUNT [SEED]
```

The state of another node doesn't come in blocks. It comes in whole files with rows in order, and ranges that turn out wrong go at once. `crash fill` (`apps/crash/fill.blood`) does that: each step puts a run of rows for four tables into 4 to 12 files, adds these all together, and says with a batch that it is done. Every fifth step takes a range out. Meanwhile tables go to files, files are merged, and somebody else writes other rows. How many steps are done says what each row has to be.

`crash.sh` with `fill` kills it at random moments, and `torn-fill.py` makes the power cuts of `torn-store.py` for it. Files that were added have to be there all together or not at all, no row may come back from a range that went, and each step that was said to be done has to be there. If a range is gone and the files that were added before that are missing, files got lost, unless there were two kills in one step. So the check notes what it saw, and allows this only if it had seen the range gone before.

| 28 December 2026 | Times | Wrong |
|---|---:|---:|
| Kills | 900 | 0 |
| Power cuts | 2,000 | 0 |
| Power cuts, if new files aren't synced | 300 | 252 |
| Power cuts, if the folder isn't synced before the new list of files counts | 300 | 0 |

The last line is a fault that the tool can't see: it takes for granted that a folder's names reach the disk in the order in which they were changed.

### What it found

- `node.key` was written in place. A cut in the first start could leave a part of it, and then the client never started again. `jwt.hex` was the same, and it wasn't synced at all. Now both get their names once they are whole and on the disk (`peers.write_secret`).
- The client made its own folder and didn't sync the one above it. Now the database makes it, and does. The same came back once: a secret that the store writes into its folder made that folder first, and 206 of 700 cuts lost everything. Now the store opens first.

The list of known nodes isn't synced. A cut can take it, or a part of it, and then the client reads what is a node and starts to look for others. `pkg/peers` has a test of that.

### Can it fail?

Three faults were put into the database on purpose, one at a time. 600 cuts each:

| What was broken | Cuts that went wrong |
|---|---:|
| No folder is synced | 158 |
| The log isn't synced | 141 |
| Tables and manifests aren't synced before they get their names | 478 |

### Not covered

- A drive that says it has written something and then loses it. `tools/bad-disk.py` has a drive that says it couldn't
- The snapshot sync. It has tests with kills (`tools/net_sync.py`)
- Other file systems than one that keeps the order of names in a folder

## Readers beside everything else

Reads don't have the database's lock while they are in the files (see [DESIGN.md](DESIGN.md)). If a file were closed too early, or if two readers got the same buffer, only a test with all of it at the same time would show it. `pkg/store/many_tests.blood` has readers beside batches, tables on their way to files, merges, files that are added and ranges that are cleared. Each row has one writer and a version that only grows, and each answer has to be between what was surely written before the question and what was begun before the answer. There are lookups, ranges, and both in up to 40 kept states, which have to stay as they were.

It runs for a second with each push. For a longer run, `MANY_BATCHES` and `MANY_READERS` are at the top. 3,000 batches with 12 readers on real files, with 8 seeds, once with 32 buffers and once with 2: all answers right.

Four faults on purpose were noticed, one at a time: a kept state that is read as of now, one without the rows in memory, a lookup that forgets the table on its way to a file, and merges that throw away what only a kept state still needs. The last one was not at first, since six kept states were gone before a merge came to them. That's why there are 40 now, and why the random steps in `vendor/kv/beside_tests.blood` keep snapshots too.

What a block's helpers and the kept states read has no lock of the database even for a look into memory (`kv.Front`). So what a front reads from must stay as it was, whatever goes on:

- The test above takes fronts beside everything else, and reads the same 50 rows in each of them eight times. A run with 6,000 batches, 10 readers and 8 seeds was right.
- The random steps in `vendor/kv/beside_tests.blood` keep up to three fronts and one for each snapshot, and compare each with what was there when it was taken: 10,000 orders of steps with another seed than usual, all right.
- In one more test six tasks read 3,000 rows in a front, round after round, while its rows in memory go to a file and all of its files are merged and removed. Then the database has none of these files anymore, which the test makes sure of, and each task reads all rows once more. This runs in memory and on a real disk.

Sixteen faults on purpose were noticed, one at a time. Of the index in memory: it is emptied where it is when its table goes to a file, or when that file is there, instead of a new one in its place; batches aren't noted, or deletes; it is made in the wrong order; what waits for its file isn't kept, isn't looked at, or stays after it is in the file, with a flush beside the writes and with one in their way; two keys are taken for the same if they are in one list. Of the moment: the front takes the newest value in memory, or in the files; its number is too high; a front of a snapshot sees what came after it, or one write more. Of the files: a merge writes over those that it has replaced.

## A large state

`apps/bigstate make` makes a state of any size, with accounts whose slots differ from none to millions, and `bigstate blocks` makes blocks on it that read and change about 2,000 and 1,000 values each.

### A start on a large state

```
tools/cold-start.py FOLDER TURNS ETHBLOOD [ETHBLOOD...]
BLOCKS=FILE tools/cold-start.py FOLDER TURNS ETHBLOOD [ETHBLOOD@OTHER_FOLDER...]
```

The programs take turns on linked copies of the folder, once with nothing of it in the system's memory ("cold") and once with all that the same steps need ("warm"). The time is from the start of the program until it answers. With BLOCKS, a file of `bigstate blocks`, come the first ten blocks, each with about 2,000 reads and 1,000 changes. 29 December 2026, four turns each on a disk of a cloud with 180 MB a second, "before" being the last version with format 4, which compared all filters and indexes at the start and kept the first key of each block in memory:

| State | | Cold start | Warm start | Read from the disk | Memory of its own | First ten blocks, cold | The same, warm |
|---|---|---:|---:|---:|---:|---:|---:|
| 2 million accounts, 8 million slots: 36 tables, 2,283 MB | before | 0.49 s | 0.18 s | 70 MB | 24 MB | - | - |
| | now | 0.06 s | 0.05 s | 1 MB | 12 MB | - | - |
| 18 million accounts, 72 million slots: about 290 tables, 17,736 MB | before | 3.27 s | 0.88 s | 628 MB | 104 MB | 352 ms | 34 ms |
| | now | 0.12 s | 0.11 s | 7 MB | 14 MB | 424 ms | 38 ms |

The times are those of half of all turns or blocks, with a load of 10 to 35 on 32 threads. Three later builds that differ in nothing of this gave 32 to 36 ms for the warm blocks, so the difference there means nothing. So a start doesn't wait for the size of the state anymore. The first blocks pay for a part of it: each one has to read those pages of the filters and indexes that no block before it needed, and to compare them. That is over soon. From cold on, 200 blocks took, 50 at a time and at the median of two turns:

| Blocks | 1 to 50 | 51 to 100 | 101 to 150 | 151 to 200 | Memory after that, with files |
|---|---:|---:|---:|---:|---:|
| before | 327, 328 ms | 286, 285 ms | 238, 263 ms | 208, 217 ms | 2,074, 2,089 MB |
| now | 338, 349 ms | 289, 285 ms | 258, 250 ms | 226, 214 ms | 1,392, 1,374 MB |

**With little memory.** The same 200 blocks from cold, with a limit for the client that counts the pages of its files too (`systemd-run --user --scope -p MemoryMax=800M`). Each cell has the times of both turns, for half of 50 blocks:

| Limit | | 1 to 50 | 51 to 100 | 101 to 150 | 151 to 200 | Read for a block at the end | Memory of its own at the end |
|---|---|---:|---:|---:|---:|---:|---:|
| 800 MB | before | 364, 354 ms | 403, 361 ms | 451, 381 ms | 539, 419 ms | 58 MB | 391 to 406 MB |
| | now | 380, 340 ms | 416, 364 ms | 414, 367 ms | 548, 448 ms | 58 MB | 304 to 315 MB |
| 400 MB | before | 436, 471 ms | 521, 560 ms | killed twice in each turn | - | - | too much |
| | now | 474, 466 ms | 579, 840 ms | 569, 726 ms | 654, 768 ms | 160 MB | 308 to 321 MB |

With 400 MB the system killed the client from before four times, since the first keys of all blocks were memory of its own that nobody can drop. The second turn of the last row ran beside a load of up to 230 from others.

**Single lookups** on the large state, 20,000 at random places in turns of four kinds, with nothing of it in memory at first (`apps/bigstate read`). The mean of each kind, and all that the disk gave:

| | Accounts | Slots | Accounts that aren't there | Slots that aren't there | Read |
|---|---:|---:|---:|---:|---:|
| before | 0.74 ms | 0.76 ms | 0.01 ms | 0.01 ms | 74 MB, after 628 MB at the start |
| now | 0.77, 0.84 ms | 1.03, 1.12 ms | 0.04, 0.05 ms | 0.12 ms | 296 MB |
| before, with a limit of 100 MB | 2.0 ms | 4.6 ms | 2.0 ms | 1.3 ms | 4,314 MB |
| now, with a limit of 100 MB | 1.5 ms | 3.1 ms | 0.5 ms | 0.8 ms | 2,198 MB |

So a lookup costs a little more as long as its pages of the filters and indexes were never read, and less as soon as memory is short. "Now" has the short first keys in the index: with whole ones, the same lookups read 349 MB, and 2,495 MB with the limit, and took between nothing and a tenth longer.

The same on the smaller state of 2,283 MB, 20,000 at random places with nothing in memory (`apps/bigstate read`). With a limit of 100 MB both need 0.5 ms. With 35 MB, a slot takes 1.15 ms with the version before and 0.56 ms now, and one that isn't there 0.17 and 0.016 ms.

### A long chain on a large state

```
tools/big-chain.py ETHBLOOD FOLDER BLOCKS ACCOUNTS SLOTS --every 150 --kills 4 --readers 2
```

1,500 blocks in a row on the state of 18 million accounts and 72 million slots, from cold on, each with about 2,000 reads and 1,000 changes at random places. Two readers ask for accounts, slots and proofs all the time. 29 December 2026, once without a limit of memory and with four SIGKILLs, and once with 1 GB and no kill (`MemoryMax`, as above). After both, all 1,500 blocks were right with their lists of accesses, and so were 200 of 200 accounts with their proofs. After the first, `--examine on` found nothing wrong in the state. The starts after the kills took 0.21 to 0.57 s, and nothing that had been chosen was gone.

| Blocks | 1 to 150 | 301 to 450 | 601 to 750 | 901 to 1,050 | 1,351 to 1,500 |
|---|---:|---:|---:|---:|---:|
| **Without a limit**: half of all blocks under | 389 ms | 122 ms | 70 ms | 53 ms | 46 ms |
| The longest | 832 ms | 361 ms | 164 ms | 153 ms | 122 ms |
| Read and written for a block | - | 10, 16 MB | 4, 13 MB | 6, 9 MB | 3, 8 MB |
| The state on the disk | 17,957 MB | 19,727 MB | 20,078 MB | 18,402 MB | 19,000 MB |
| **With 1 GB**: half of all blocks under | 433 ms | 557 ms | 535 ms | 591 ms | 573 ms |
| The longest | 975 ms | 1,063 ms | 1,209 ms | 1,304 ms | 1,331 ms |
| Read and written for a block | 47, 14 MB | 73, 30 MB | 63, 13 MB | 88, 22 MB | 108, 23 MB |
| Memory of its own | 299 MB | 454 MB | 618 MB | 673 MB | 753 MB |

- **No block waited long for the housekeeping.** Once the first 600 blocks were through, the longest without a limit took 183 ms. A choice of the head took 1.3 ms, and 108 at most. Half of 107,000 answers to readers came within 0.7 ms, 99 of 100 within 7, and the slowest took 107.
- **The disk writes about ten times what a block changes.** A block brings 1.0 MB for the log and 0.14 MB for the files with blocks. On average 11 MB were written for each without a limit, and 18 MB with 1 GB, probably since the merges have more time between two blocks there and so do less at once.
- **The disk needs up to a fifth more for a while.** The 1,500 blocks made the state 370 and 748 MB larger, and 204 MB of blocks came beside it. In between it had up to 3.8 GB more, since the files of a merge go only when the new ones are there.
- The load from others was 14 to 20 in the first run and 16 to 88 in the second, on 32 threads.

**What this found.** The client's own memory grew with every block, since the trie of accounts could have up to 4 Mi nodes in memory, which is about 1 GB. With a limit for the client, that pushes the pages of its files out. The same 1,500 blocks without a limit, with the trie starting again from its root beyond so many nodes:

| Nodes | Memory of its own after 500, 1,000 and 1,500 blocks | Half of all blocks under, 600 blocks with all files in the system's memory, three turns |
|---|---:|---:|
| 4 Mi, before | 471, 651, 720 MB | 33 ms |
| 512 Ki, now | 458, 527, 535 MB | 33 ms |
| None at all | 297, 338, 359 MB | 34 to 35 ms |

With 800 MB for the client and 1,050 blocks, it read 68 MB for each block instead of 74, and its own memory was 513 MB at the end instead of 606. The tables above are from before.

**With format 6** and the lower limit, on a state of the same size made anew: 1,500 blocks with 12 SIGKILLs and two readers. All blocks were right with their lists, 200 of 200 accounts with their proofs, and `--examine on` found nothing wrong. Nothing that had been chosen was gone after a kill, and the client was ready again after 0.28 to 1.09 s. Its own memory was 413 MB at most at the ends of the ten parts. The load from others was 90 to 260 on 32 threads, so its times say nothing about format 6.

The same with 1 GB and no kill: all right again. The client's own memory stayed below 590 MB at the ends of the ten parts, where it had come to 753, and it read 63 MB for a block on average instead of 73. Half of the last 150 blocks took less than 468 ms, 573 before, but the load was another one (16 to 65).

### A look at everything

`ethblood --examine on` reads the whole database: the checksums of all filters and indexes, the accounts and their slots in order, from which it makes all tries anew, the nodes, the codes, and the blocks. The nodes that come out and those in the database come in different orders. So it adds up a hash of each on both sides and compares the sums, and never looks for a node. All accounts whose keys begin with the same byte are a part of their own, and the cores share the 256 parts.

| 29 December 2026 | One thread | All 32 threads |
|---|---:|---:|
| 547 MB | 6.3 s | 0.9 s |
| 17.7 GB | not measured | 36 s |

The version before looked for each node, and took 19.6 s for the smaller one. The new one needs 67 MB of memory of its own, and the answer is the same with a limit of 300 MB in all.

`pkg/store/examine_tests.blood` changes a row, takes one away or adds one, in each table of accounts, slots and their nodes, and lets two nodes change places. Each time the look has to say so, with one task and with many. Nine faults on purpose in the look itself, each of which left out one comparison or one step, all failed these tests.

The sums are of 64 bits and no protection against somebody who changes the database on purpose. That isn't their task: the root is computed from the accounts and slots alone, with Keccak.

### Lists that are made to cost time

```
tools/hostile-lists.py FOLDER BLOCKS ACCOUNTS TURNS ETHBLOOD [ETHBLOOD...]
```

A client that reads ahead by a block's list of accesses can be sent a list that names other things ([DESIGN.md](DESIGN.md#reading-ahead-by-the-list-of-accesses)). The tool changes the lists of six blocks from `bigstate blocks`, on the state with 2 million accounts and nothing of it in the system's memory. Each block comes with the wrong list first, and has to be refused for it, and then as it is. 29 December 2026, 5 turns, so 30 blocks for each number. Others worked on the machine too: a load of 7 to 66 with 32 threads, the same for both programs since they take turns.

| The list | Without reading ahead: half under, longest | With it: half under, longest |
|---|---:|---:|
| Right | 790, 1,121 ms | 384, 650 ms |
| Only accounts that the block doesn't look at | 777, 1,031 ms | 757, 1,061 ms |
| The right ones, and as many other accounts as it may have | 722, 962 ms | 167, 833 ms |
| The same, but the others come first | 793, 1,406 ms | 188, 1,515 ms |
| The right ones, and as many slots of the largest account | 797, 1,498 ms | 206, 486 ms |

A wrong list may not make a block slower than the slowest right one with as much gas. The longest block of each program is the first one after a start, and those with others first took 1.5 s with reading ahead and 1.4 s without it. The slowest right one took 1.1 s here, and 1.2 s in an earlier run. So a wrong list can't gain anything that this shows, but the bound holds only about as well as these times repeat.

**Four versions of 29 December 2026 compared** (`36e2f0d`, `61e542a`, `d257525` and `833f602`, the last one with format 6 and a state that it made itself), since a run beside other work had shown 3 to 9 % more time for wrong lists. This one had a server with 32 threads for itself, whose disk is slower than the one above, and 12 turns, so 72 blocks for each number:

| The list | `36e2f0d`: half under, longest | `833f602`: half under, longest | The same block against `36e2f0d`: `61e542a`, `d257525`, `833f602` |
|---|---:|---:|---:|
| Right | 488, 715 ms | 504, 708 ms | +0.3, -0.2, +1.0 % |
| Only accounts that the block doesn't look at | 397, 505 ms | 408, 511 ms | -0.0, +0.7, +2.6 % |
| The right ones, and as many other accounts | 619, 773 ms | 628, 787 ms | -0.1, +0.1, +1.0 % |
| The same, but the others come first | 627, 787 ms | 643, 807 ms | +0.5, +0.6, +1.2 % |
| The right ones, and as many slots of the largest account | 306, 1,276 ms | 314, 1,295 ms | +0.8, +0.4, +1.1 % |

So the changes to long values and to codes cost nothing that can be seen, and the 3 to 9 % came from the other work. Format 6 takes 1 to 3 % longer while nothing is in memory. The same blocks right after the wrong ones, with most values in memory by then, take 2 to 3 % less with it.

For blocks whose values are in the system's memory, the list saves time too, since the tries are made beside the block: 700 blocks on the state with 1 million accounts, each program four times in turns, took 31.5 to 34.8 ms at the median without reading ahead, and 17.2 to 20.2 ms with it.

**What decides that a wrong list changes nothing** are the official tests, not this tool. All 54,125 tests of blocks for Amsterdam passed four times, three of them with tasks that wait at random places, and all 5,147 through the Engine API.

The slowest block with a list that names slots is always the first one after a start: 1.3 s, and 0.25 to 0.46 s for the others, though none names fewer than 29,898. Nothing of the filters and indexes was read before it. The right blocks here use only a quarter of their gas and name 2,300 to 2,800 things, so they don't show the bound. A right block of 60 million gas that reads as many slots has to wait for the disk just as long.

### Format 6 against the version before it

```
tools/heavy-blocks.py ETHBLOOD --before OTHER_ETHBLOOD --forks amsterdam --rounds 9 [--cold] KIND..
```

Blocks of Amsterdam with 60 million gas, each full of one thing, on a server with 32 threads for itself, 29 December 2026: `833f602` against `d257525`, from `newPayload` to the answer. Half of nine rounds took less:

| The block is full of | Everything in memory: format 6, before | Nothing in memory: format 6, before |
|---|---:|---:|
| Writes to slots | 63.7, 71.1 ms | 66.1, 73.4 ms |
| Reads of slots | 43.6, 46.2 ms | 47.0, 48.4 ms |
| Balances of new addresses | 85.9, 86.9 ms | 93.4, 90.1 ms |
| Calls of 800 codes of 64 KB | 31.5, 31.4 ms | **171.7, 143.4 ms** |
| Slots that are read in a frame that fails | 45.3, 45.9 ms | |
| Contracts whose first code is long and fails | 40.2, 40.8 ms | |
| Transfers, 2,860 of them | 62.5, 63.3 ms | |
| Transfers to new accounts | 17.1, 17.5 ms | |
| Transactions with nothing in them, 4,000 | 64.3, 65.1 ms | |
| Logs | 77.4, 77.3 ms | |
| Deposits | 112.7, 113.5 ms | |
| Requests for the contracts of the protocol | 7.6, 8.8 ms | |

So the state that is written after the answer saves a tenth of a block full of writes. Reading many long codes from the disk takes a fifth longer, in each of three runs. A code is an eighth longer with the list of its jump targets behind it, which would be 12 of these 20 %. Where the rest comes from isn't known.

### Many long codes

```
tools/heavy-blocks.py ETHBLOOD --before OTHER_ETHBLOOD --forks amsterdam --cold codes
```

A block that calls 800 contracts, each with a code of 64 KB of its own, so 52 MB. With `--cold` the client stops before the block and starts again, and the system lets go of all pages of its files in between. 29 December 2026, 7 and 9 turns, a load of 10 to 21 with 32 threads:

| | With a lock for each file | Without |
|---|---:|---:|
| Everything from the disk, half under and the shortest | 772, 753 ms | 376, 339 ms |
| Everything in the system's memory | 100, 97 ms | 65, 59 ms |

`pkg/store/long_values_tests.blood` has a file system in which a read of a long value waits until a second one is there: so two tasks have to be inside at the same time, and each value has to come with one read. `vendor/kv/blobs_tests.blood` changes bytes of such a file: a lookup and a range refuse the value with the changed byte and give all others, and they refuse one that is whole but belongs to another key. Three faults on purpose, a lock around the read, no look at the key and no look at the checksum, all failed these tests.

## Six nodes across Amsterdam

On 29 and 30 December 2026, three nodes with eth-blood (`d6b3261`) ran beside Geth, Nethermind and Reth, each with Lighthouse. Slots took six seconds. The network began with Osaka and switched to Amsterdam at epoch 10. The machine stopped unexpectedly 8 hours and 25 minutes into the planned twelve hours. The last split and the last rounds of kills never ran.

| What happened | What the nodes did |
|---|---|
| One eth-blood was off for two hours and another was killed meanwhile | All six agreed 14 minutes after the first returned |
| A third eth-blood started again from an empty folder | All six agreed after 97 seconds |
| The network split into halves for three epochs | Both halves built blocks. All six agreed 106 seconds after the split ended |
| The machine stopped at slot 5,051 | All three eth-blood stores passed `--examine on` and reopened at block 4,743 with the same hash. That chain had 476,735 transactions, including 17,485 with blobs |

After the cut, each eth-blood agreed with Nethermind on all 4,738 blocks they still had in common, by hash and state root. The receipts and logs from block 4,100 through 4,738 also agreed, as did 900 account queries and 900 storage reads at block 4,733. Geth reopened at 4,161. Its blocks agreed through that height, but the other clients no longer all had the state five blocks before it. A missing answer there tells us nothing about the value.

**Two proposals failed.** In slots 2,689 and 4,940, the local builders behind two different eth-blood nodes offered payloads whose blob hashes disagreed with the transactions. All six execution clients rejected both. Neither payload became part of the chain. The logs record the mismatches but do not show when the pool changed.

`tools/drive.py ETHBLOOD busy` reproduces the same error by replacing a blob transaction during a build. On v0.1.0 and `e591be1`, the builder took the transaction before execution and looked for its blobs in the pool afterwards. By then the original could be gone. The test now checks the first build and the next one on the same parent, on both sides of the fork. The [builder](RPC.md#what-the-client-says-about-a-block) keeps the blobs it picked with the transaction. The pool tests also check the order when the builder skips a transaction.

To check the contents and order when the number of blobs stays the same, run [`python3 -I tools/builder-blobs.py ETHBLOOD SETUP`](../tools/builder-blobs.py). Use `trusted_setup.txt` from c-kzg-4844 for `SETUP`. Four transactions carry 1, 2, 1 and 6 blobs. The test genesis allows 9 per block on Osaka, so the last transaction stays out. On Amsterdam the limit rises to 21 and all four fit. During the first build on Osaka the test replaces the pair of blobs with a different pair. During the first build on Amsterdam it reverses that pair.

On v0.1.0 the first build returned only 2 of 4 blobs on Osaka and 8 of 10 on Amsterdam. A second client with an empty pool rejected both payloads when given the hashes of the returned commitments. It accepted the next build on each fork. With the fix it accepted all four. Across the four builds, all 28 blobs, their commitments and all 3,584 cell proofs matched the input byte for byte and in order.

With this change on Linux, 1,050 package tests, 263 checks with `tools/drive.py` and 92 with `tools/net_sync.py` passed. The official tests passed all 121,705 cases on the EVM and again through the client. The run with files used part 27 of 48, with 1,830 cases. The random chains used seed 306271.

### First run with the changed builder

On 30 December the six clients ran again with the changed builder. At block 320 they switched to Amsterdam. Across blocks 317 to 325 they agreed on the block hashes, state roots and order of all 887 transactions. The receipt checks covered transaction hashes and positions, status, gas used, gas prices, blooms and all 843 logs.

For each of the first 454 finalized blocks, we took the commitments from Lighthouse and the transactions from Geth. Before the fork the commitments are in the beacon block body. After it they are in the signed payload bid. We computed the versioned hash of each commitment and compared the list with the hashes in the transactions, in order. All 4,717 matched, including 2,643 in blocks proposed by validators using eth-blood. This check covers only blocks that entered the finalized chain.

The six Engine API listeners recorded 1,912 replies to `newPayloadV4` and 6,461 to `newPayloadV5`. All 8,373 were `VALID`, including 4,048 from the three eth-blood nodes. These counts include calls to different clients about the same block.

The [listeners](../tools/engine-calls.py) measured from the last byte of each request to the first byte of the reply. Each execution client had a limit of two CPUs on the same machine. The nodes shared the load and saw slightly different sets of blocks. The [earlier replay](#beside-other-clients) gives each client the same blocks in turn.

| Node | Osaka calls | Median (ms) | Amsterdam calls | Median (ms) |
|---|---:|---:|---:|---:|
| eth-blood 1 | 319 | 19 | 1,110 | 23 |
| eth-blood 2 | 319 | 19 | 880 | 21 |
| eth-blood 3 | 319 | 19 | 1,101 | 22 |
| Geth | 317 | 62 | 1,129 | 54 |
| Nethermind | 319 | 18 | 1,110 | 21 |
| Reth | 319 | 28 | 1,131 | 49 |

The run ended after two and a half hours. With `--watch`, the driver checks the median of the last 30 one-minute readings of `newPayload` on another node. It stopped the test when that median reached 26 ms against a baseline of 17 ms. Node 2 was in its planned two-hour outage. All 45 slots the driver marked as unexplained belonged to that node while its validator was stopped. The driver records a planned outage when the node returns, and the run ended before then. The remaining disruptions and final comparisons did not run.

### Second run with the changed builder

The six nodes started from scratch with the same build (`410bc47`) after the Hoodi run ended. Amsterdam began at slot 320 again, this time at block 315. Four slots began before the assigned validators had started. In slot 8 the validator behind Nethermind published a block, but its beacon node switched branches as it caught up. These five slots had no block on the finalized chain.

On blocks 312 through 320 all six clients agreed on the hashes and roots, the order of 929 transactions, the gas used for 92 blobs and the receipt fields checked above, including all 884 logs. Block 315 was the first with the slot number and the hash of the block access list on every client.

During the first planned restart, the driver waited 11.1 seconds for the container to stop. The systemd scope of the eth-blood processes ended 63 ms after the client logged SIGTERM. Docker reported a timeout after ten seconds and eventually recorded exit code 0.

Node 1's validator requested a block for slot 586 while its execution client was still down. The slot had no block. The client reopened at block 579 and answered within a second of the restart. Node 1 proposed block 584 in slot 590, and by the next minute all six nodes were at block 585.

Node 2 went offline for two hours. The six nodes agreed again 759 seconds after it returned. Node 3 then started from a checkpoint. A three-epoch network split put nodes 1, 4 and 6 on one side and 2, 3 and 5 on the other. The two sides had different blocks at heights 3,076 and 3,099. After the link came back the driver waited 259 seconds for agreement. At both heights all six nodes finalized the blocks from the first group.

The driver then killed and restarted Geth, Nethermind and Reth in turn. It waited 105, 28 and 34 seconds respectively for all six nodes to agree. During the second recovery, the validators on nodes 6 and 1 published blocks for slots 3,948 and 3,949. Both beacon nodes recorded a change of head. Neither slot had a block on the chain the driver read from Geth at the end of the test.

The independent check covered the first 3,624 finalized blocks and 383,061 transactions. All 41,336 blob commitments matched the versioned hashes in the transactions, in order. The validators using eth-blood proposed 1,689 of those blocks with 21,272 commitments. This check cannot detect proposals that never made it into a finalized block.

The six listeners counted the following replies across both forks. The counts for each minute added up to the totals for each method. Every `SYNCING` reply came while a node was catching up after a restart.

| Engine call | VALID | SYNCING | INVALID | Total |
|---|---:|---:|---:|---:|
| `newPayload` | 22,497 | 93 | 0 | 22,590 |
| `forkchoiceUpdated` | 48,890 | 60 | 0 | 48,950 |

After 6 hours and 42 minutes the driver stopped the test because free disk space fell below 80 GiB. All six nodes stopped. The remaining disruptions and the final comparisons of blocks, receipts, logs and state did not run. The twelve-hour test remains incomplete.

### Repeating the run

To repeat the private run with a fresh folder and the trusted setup of c-kzg-4844, use [the network tools](RPC.md#a-private-network-with-real-consensus-clients) and run the last command as soon as the nodes start.

```sh
python3 tools/network.py make FOLDER ethblood/lighthouse/32/snap ethblood/lighthouse/32 ethblood/lighthouse/32/snap \
    geth/lighthouse/32 nethermind/lighthouse/32 reth/lighthouse/32 --ethblood ETHBLOOD \
    --slot-ms 6000 --amsterdam 10 --own-keys --name eb-half --memory 3.4,2.5 --el-cores 2 --cores 3
python3 tools/network.py start FOLDER
python3 tools/half-day.py FOLDER SETUP --hours 12 --load 1 --compare-last 1500
```

## Hoodi

[The public runs](NET.md#hoodi) include the sync and restarts of v0.1.0 and the later run with peers in a separate process. After the power cut, the database reopened at block 4,314,662 and passed a complete read with `--examine on`. At 02:56 UTC on 30 December the node resumed with Lighthouse. It had caught up by 03:04. This node used a build from before the change to the block builder and ran without a validator.

During the eight hours that ended at 10:56 UTC, all 96 comparisons by `tools/join.py watch` found the same block hash as the public server at the lower of the two heads. In 16 rounds two blocks behind the lower head, the clients agreed on the balance, nonce, code hash and storage root in 400 account checks. All 78 checks of storage values and their proofs also agreed. A separate check of block 4,316,461 matched its state root, all 65 receipts and 96 account and storage queries.

The listener recorded 3,202 replies to `newPayloadV5`, including catch-up. All were `VALID`. The median time was 17 ms and the longest was 674 ms. Both clients ran in all 478 samples before the deadline. There were no alerts during that window. The time guards stopped both clients within eight seconds of the deadline.

## Hive

[Hive](https://github.com/ethereum/hive) starts clients in Docker and asks them over HTTP, as a consensus client does.

```
blood build apps/ethblood -o ethblood
tools/hive/setup.sh HIVE ethblood        # HIVE is a clone of hive, built with `go build .`
cd HIVE
./hive --client eth-blood --sim ethereum/eels/consume-engine --sim.parallelism 8 \
    --sim.buildarg tag=v21.0.3 --sim.buildarg disable_strict_exception_matching=eth-blood \
    --sim.limit '.*tests/osaka/.*fork_(Osaka|BPO).*' --sim.limit.exact=false
tools/hive/results.py HIVE/workspace/logs
```

`results.py` counts tests as "not covered", apart from passed and failed, if the client said that it can't run their network. It can run those that begin with Osaka.

With hive at 28abc34d and tests@v21.0.3, on 28 and 29 December 2026:

| Simulator | Passed | Failed | Not covered |
|---|---:|---:|---:|
| `eels/consume-rlp`, where the client gets the blocks from files: all tests for Osaka, BPO1, BPO2 and Amsterdam, and the changes between them and after them | 44,932 | 0 | 0 |
| `eels/consume-engine`, the same through the Engine API, with a new client for each test | 44,996 | 0 | 0 |
| `eels/consume-enginex`, with clients that go on from test to test: Osaka, BPO1 and BPO2 | 17,911 | 0 | 0 |
| The same for Amsterdam and the changes to it and after it | 27,085 | 0 | 0 |
| `eels/consume-reorg`, Osaka to Amsterdam | 169 | 0 | 0 |
| `eels/consume-sync`, Osaka to Amsterdam, where one client gets the blocks from another | 18 | 0 | 0 |
| `ethereum/sync`, all blocks from another client: this client from Geth, Nethermind, Besu, Reth, Erigon and itself, and each of them from this one | 12 | 0 | 0 |
| `ethereum/sync`, the state from another client: the same with Geth, Nethermind and Besu, the others don't take part | 7 | 1 | 0 |
| `devp2p`: discovery v4 | 16 | 0 | 0 |
| `devp2p`: discovery v5 | 8 | 2 | 0 |
| `devp2p`: `eth` | 25 | 1 | 0 |
| `devp2p`: `snap/1` | 3 | 2 | 0 |
| `devp2p`: `snap/2` | 4 | 0 | 0 |
| `ethereum/engine` | 0 | 0 | 378: they begin with older forks |
| `ethereum/rpc-compat`, with [a chain that begins with Osaka](#json-rpc-with-a-chain-that-this-client-can-run) | 391 | 9 | 70: they ask about older forks |

For `devp2p`, the numbers have each start of the client as a test, and a start whose tests didn't all pass isn't counted as one more failure.

### The network, with chains that this client can run

```
tools/hive/chains.sh HIVE [osaka|amsterdam]
./hive --client eth-blood,go-ethereum --sim devp2p
./hive --client eth-blood,go-ethereum,nethermind,besu,reth,erigon --sim ethereum/sync
```

The chains of these two simulators begin with older forks. So `chains.sh` puts new ones in, made by hive's own `hivechain`: 600 blocks for `devp2p` and 3,000 for `ethereum/sync`. Both ran with a chain that begins with Osaka and with one that begins with Amsterdam, with the same results. Geth ran beside this client. The four other clients took part in the syncs with the chain that begins with Osaka, as hive takes them on 29 December 2026: Nethermind 2.4.0-preview, Erigon 3.10.0-dev, and Besu and Reth from their newest images.

| What failed | With Geth |
|---|---|
| `PingMultiIP` and `FindnodeWrongIP` of discovery v5 | Fail too. The test sends from an address in a second network of Docker, and no answer comes back. In containers with one network this client and Geth [pass both](NET.md#go-ethereums-own-tests) |
| `AccountRange` and `GetTrieNodes` of `snap/1` | Fail too. They have values of go-ethereum's own chain in them, which begins with older forks. Both clients give the same answers |
| The state from Besu | Fails too, and so does Nethermind. Only Besu itself gets a state from it here. It connects, but gives nothing for the wanted state |
| `BlobTxWithInvalidCells` of `eth` | Passes. This client refuses the transaction [for another reason](NET.md#go-ethereums-own-tests) before it looks at the cells, and it passes the test alone |

A comparison of the answers of both clients showed one fault that no test counts by itself, since `AccountRange` fails in any case. After an import of 600 blocks from a file, this client still gave others the state of the first block. It held that state until the import was over, with all that the blocks had written over since. Now a long import chooses its head every 128 blocks.

The syncs showed another one. This client never got a block from Nethermind and Erigon, though the others did. Hive names the source only as a first node (`--bootnodes`), and this client waited for its answer over discovery v4, which neither of them gives. It can't ask a node over v5 of which it has no record. Now it also calls the first nodes that have a port for connections (`tools/discovery.py .. name`), and gets all blocks from both. It also gets the state from Nethermind then, which Geth doesn't here.

### JSON-RPC, with a chain that this client can run

```
git clone https://github.com/ethereum/execution-apis
tools/hive/rpc-tests.sh HIVE execution-apis      # needs Docker
./hive --client eth-blood,go-ethereum --sim ethereum/rpc-compat
```

The tests of execution-apis are questions with the answers of Geth, about a chain that goes through all forks. `rpc-tests.sh` makes the chain and all answers anew, with the same tools and the version of Geth that execution-apis names (c76d4bb, at execution-apis 074c220). The chain has Osaka from the first block, BPO1 from block 15, BPO2 from block 30 and Amsterdam from block 45 to 60. Of the 470 tests, 400 can be made. The other 70 ask for a block before an older fork, or for a transaction that this chain doesn't have. They are in `HIVE/workspace/rpc/left-out.txt`, each with the reason.

| | Passed | Failed |
|---|---:|---:|
| This client | 391 | 9 |
| Geth as hive takes it (07542c4, nine days newer) | 341 | 59 |

- The nine are all the tests of `testing_buildBlockV1` and `testing_commitBlockV1`, which this client doesn't have. They build blocks for tests and are not for users.
- Geth's 59 are tests of `eth_simulateV1`. In the version of the answers, calls that name no gas share 50 million. In the newer image they get all of the block, 100 million here. The gas is part of the transaction, so its hash and that of the block differ too. That is a setting, and nobody is wrong. This client does what the answers have.
- The simulator compares 348 answers in full, but not the texts of errors. For the other 52 (most of the traces, estimates and prices) it only looks whether the answer has the right form. [RPC.md](RPC.md#traces-access-lists-and-simulated-blocks) says how traces and estimates were compared with Geth's.
- None of the answers that are compared in full has one of the places where Geth is [known to be wrong](RPC.md#traces-access-lists-and-simulated-blocks): a call with a later block's number that asks for `BLOCKHASH`, a precompile that was moved, or the rewards of `eth_feeHistory` since Amsterdam. If one had, this client would fail there.

With hivechain's own first block, which has a difficulty, Geth answers calls on it by the rules of London, though the settings name Osaka. So this chain begins with a difficulty of 0, as all networks do that begin after the merge.

The simulators don't know the names of this client's errors. So they only look whether a block is refused, and not why. `ethtest` compares the reasons.

## Can it fail?

`tools/can-fail.py ETHTEST FIXTURES` copies tests, changes one thing in each, such as a root, the gas or the name of an exception, and looks whether the runner says what is wrong. Options after these go to `ethtest`. All 36 changes are noticed, with `evm` and with `client`. `tools/can-fail.py ETHTEST --mainnet FILE` checks an unchanged mainnet block and eight altered copies of the block or its witness. It reads the verdict and reason from the results file. Options after `FILE` go to `ethtest`, so `--helpers 3 --shake 7319` runs these checks with interruptions and wrong guesses.

The other way round, the client was broken in one place at a time. These are the state tests and tests of blocks that failed then with `client`, out of 32,151, when 2,964 were still skipped:

| What was broken | Failed |
|---|---:|
| The header isn't compared with its parent's | 217 |
| The hash of the requests isn't compared | 43 |
| The state root isn't compared | 14,704 |
| A slot that has become empty stays in the flat table | 21,948 |
| Nodes that are gone stay | 25,756 |
| Codes aren't written | 31,058 |
| Only the parent's hash is known, not those of the blocks before | 4 |
| State that wasn't loaded counts as empty | 15,650 |
| An invalid block moves the state | 1 |
| The receipts aren't those of the block | 14,663 |
| Contracts that are missing aren't noticed | 659 |
| Going back leaves the slots as they are | 23,196 |

Two of these show how thin the official tests are there: in only 4 does the hash of an older block matter, and in only 1 does an invalid block that runs come after a valid one that could be undone.

The same for the rules of Amsterdam: 137 faults, one at a time, 108 in the EVM and the import and 29 in the pool, the payloads and the genesis file. For each, the official tests of the fork ran, through `client` or `enginetest`.

| Who notices it | Faults |
|---|---:|
| The official tests | 121 |
| Only a test in a package, which was there already | 8 |
| Nobody at first. Now there is a test, which was tried with the fault | 6 |
| Nobody, since it changes no result | 2 |

The six were: the builder stops although the cheapest transaction still has room, a new header hands neither its slot nor the hash of its list to the EVM (two), a network may begin with Prague, a new transaction may cost more gas than any may have, and the pool uses the rules of Osaka for good. A fault in the official tests' blind spot is most often one in what a client does of its own accord: which blocks it builds and which transactions it takes.

34 more were put into what runs ahead by the list of accesses, and into the notes that a run ahead leaves for the block's own list. They ran only against the tests of `pkg/chain`. 25 were noticed at once and 8 by nobody at first; now there is a test for each. The last one leaves out what is read ahead for the end of a block, and that only costs time.

**66 faults in what runs ahead of a block**, in the EVM's notes, the import, the drafts of tries and the reads without a lock, one at a time (December 2026). For each, a part of the official tests of blocks ran (17,463 at most), random blocks (4,760), blocks made to mislead helpers (10), and the packages' own tests. 60 were noticed: by a wrong result, or by a program that ends early. Six weren't, and this is why, from reading the code:

| Fault | Why no test sees it |
|---|---|
| A run began with a code at an account, and the block finds none there. That isn't compared | Within a block only a delegation can go (EIP-7702), and then the nonce changes too, which is compared |
| SELFDESTRUCT itself doesn't count as a look at the balance | Its opcode already does, before it runs. Without both, 17 random blocks and a test fail |
| Those who guess don't hear of a new code | They guess wrong then, and a guess is always compared. Only time is lost |
| The result of a run that was stopped counts | Each stop also ends the run with an error, so there is no result. This check is a second one |
| A changed guess wakes nobody | The helpers find it out later. Only time is lost |
| A draft of a trie with fewer slots than the block changes gets by the first comparison | The next one looks for each slot of the block in the draft, and one is missing there |

One of the tests for this had said nothing: it imported a block again and again with another list each time, but the store knew the block after the first time, and the chain doesn't run a block twice. Now each import has a block with other extra data.

A client that dies on some blocks, and one that never ends on them, each gave 7 failures for the 7 tests with such blocks, and the other 591 in the same files passed.
