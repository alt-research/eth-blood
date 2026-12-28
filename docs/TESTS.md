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

It checks and builds the workspace, then runs all tests with `evm` and with `client`, a part of them with `disk`, tests through the Engine API, Amsterdam in parts, and a part of the mainnet blocks. That takes about a minute and a half with 16 threads. Which part depends on the commit, so that over time all have their turn.

## Ways to run a test

| `--through` | What runs | Database |
|---|---|---|
| `evm` | `vendor/evm` alone, with the whole state in memory | none |
| `client` | `pkg/chain`, `pkg/state` and `pkg/store`, as in the client | files in memory |
| `disk` | the same | files on the disk |
| `parts` | no transaction: only what `pkg/access_list` and `pkg/amsterdam` can tell of a block of [Amsterdam](AMSTERDAM.md) without a run. See [below](#amsterdam-in-parts) for what that leaves out | the state's tries in memory |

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
- Tests with payloads of the Engine API: also the block's hash, the hashes of the blobs, and the calls that have to fail with -32602. The Engine API itself isn't tested here, since the runner builds the blocks from the payloads. `apps/enginetest` does that.

A reason has to have the exact name that the test gives, or one of them if there are several.

A test counts as passed only if all of this was compared. These are skipped, each with its reason in the summary:

- forks other than Osaka, BPO1, BPO2 and the changes between them. Amsterdam is always skipped, but for `--through parts`
- tests that call a contract that the EVM lacks (now it has all those of Osaka)
- three forms: the one with first states in other files (`engine_x`), the one with choices of the head (`reorg`), and the one with only a transaction

Each part of the tests runs in a program of its own. If that dies, or a test takes longer than `--seconds`, this test has failed, and the others go on.

## Results

tests@v21.0.3, 28 December 2026, for Osaka, BPO1, BPO2 and the changes between them. All three ways give the same for each single test.

| Form | Passed | Failed | Skipped |
|---|---:|---:|---:|
| State tests | 14,664 | 0 | 0 |
| Blocks | 17,892 | 0 | 0 |
| Payloads of the Engine API | 17,911 | 0 | 0 |
| The same, syncing | 9 | 0 | 0 |

evm-blood's own runner had 12,907 state tests passed and 1,757 skipped, and 16,083 tests of blocks passed and 1,784 skipped, since contracts for pairings, KZG and BLS12-381 were missing. While they were, this one had the same for state tests, and 25 more tests of blocks passed. These 25 are the change from Osaka to BPO1, which the other runner leaves out.

## Amsterdam, in parts

The EVM doesn't have this fork yet, so `--through parts` runs no transaction. It looks at everything else, and never says that a block is valid:

- **`passed`** means that the test has at least one bad block, and that each of its bad blocks was refused for the reason that the test names.
- **`skipped`** are all tests with only valid blocks, and those with a bad block that only a run can tell from a good one. The summary says which reason was missed.
- **`failed`** is a valid block that was refused, a wrong reason, or a list that doesn't fit.

Each list is read, written again and compared, byte by byte. For a valid block the list, applied to the state before, has to give the state root in the header. If either goes wrong the test fails, so the skipped tests check that much, too.

It can't tell:

- what a transaction does or costs beyond its start, which receipts, logs and requests there are, and whether the gas in the header is right
- whether a list has what the block really looks at. Only that it is well formed, belongs to the header, and leads to its state root
- which of the two is wrong if a list and a state root don't fit together. It takes both names for that
- which field of a transaction can't be read. The client only says that the bytes are wrong, so all names for such faults count as the same

Blocks before the change in tests of a change of forks run on the EVM.

The change itself also goes through the real node: `enginetest` sends the 195 tests from BPO2 to Amsterdam as payloads. A bad block of Amsterdam may be `INVALID` or `SYNCING`, a good one only `SYNCING`, and neither may become the head. 20 pass, since all their bad blocks are refused, 0 fail, and 175 are skipped since they need a run.

To see whether the tests notice mistakes, 104 faults were put one by one into `pkg/access_list`, `pkg/amsterdam` and the Amsterdam part of `pkg/rpc`: a limit off by one, a check left out, a wrong order. At first the tests of the packages missed 16 of them. Each now has a test that notices it.

| Form, tests@v21.0.3 for Amsterdam | Passed | Failed | Skipped, only valid blocks | Skipped, needs a run |
|---|---:|---:|---:|---:|
| State tests | 1,035 | 0 | 15,872 | 0 |
| Blocks | 5,754 | 0 | 21,086 | 200 |
| Payloads of the Engine API | 5,813 | 0 | 21,084 | 188 |
| The same, syncing | 0 | 0 | 9 | 0 |
| Transactions alone | 94 | 0 | 0 | 0 |

## Blocks of the main network

`ethtest` also takes files with a real block and a witness: `block` is its RLP, and `witness` has `headers` (as `eth_getBlockByNumber` gives them), `state` (nodes of the tries) and `codes`. The block runs by itself, on the parts of the state that are in the witness, through `Chain.check_alone`. The headers have to have the hashes that they name, and to follow one another. Nodes and codes are found by their hashes.

Such a block can end in four ways:

| Word | What it says |
|---|---|
| `passed` | The client says that the block is valid |
| `matches` | All comes out as in the header, also the state root, but the client asked for something that the witness lacks and that may have mattered. So it doesn't call the block valid |
| `failed` | Something comes out otherwise, or the client refuses the block |
| `skipped` | It calls a contract that the EVM lacks, or is of another fork |

All 147 blocks at hand, from 26,687,119 on, are `matches` and none is `passed`. The EVM looks for more than it reads, and a witness lacks what was never read. Before one of them can be called valid, the EVM has to tell what it has read from what it has only looked for.

## Random blocks, against another client

`tools/random-blocks.py ETHTEST RANDOM_BLOCKS SEED COUNT` compares this client with [eth-rattle](https://github.com/alt-research/eth-rattle). Its tool `tools/random_blocks` makes a first state at random, with contracts that share a few slots, and a block of up to 40 transactions of all types. Then it changes copies of that block. In most of them the hashes fit again, so that only the rules can tell what is wrong. Both clients have to agree on whether each block is valid, and on all that the hash of a valid one covers. The reasons for a refusal are only counted, since a block can have two and each client names the first that it sees.

`tools/changed-tests.py ETHTEST CONFORMANCE FIXTURES SEED COUNT` starts from the official state tests instead, so that all instructions and precompiled contracts have their turn. It changes the code of the contracts, storage, balances, the block and the transaction, and signs the transaction again. Nobody knows what has to come out then. So this client says it first, and eth-rattle's `tests/conformance` has to find the same state root and the same hash of the logs, or refuse the transaction too.

| What | Compared | Different |
|---|---:|---:|
| Random blocks through the import (`client`), seeds 11 to 13 | 352,880 blocks: 77,543 valid for both, 275,337 refused by both | 0 |
| Changed official tests on the EVM (`evm`), seeds 11 to 13 | 300,000: 294,891 with the same result, 5,109 refused by both | 0 |
| The same through the import (`client`), seeds 911 to 913 | 60,000: 58,975 with the same result, 1,025 refused by both | 0 |

An earlier version of the second one found that `ethtest` gave state tests no hashes of older blocks. It also made accounts without code, nonce and balance, which EIP-161 has done away with. The two clients treat those differently. It doesn't make them any more.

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

On 28 December 2026, with hive at 28abc34d and tests@v21.0.3:

| Simulator | Passed | Failed | Not covered |
|---|---:|---:|---:|
| `eels/consume-engine`, the tests of Osaka's EIPs | 1,464 | 0 | 0 |
| `eels/consume-enginex`, all tests for Osaka, BPO1 and BPO2, with clients that go on from test to test | 17,911 | 0 | 0 |
| `eels/consume-reorg` for Osaka | 83 | 0 | 0 |
| `eels/consume-sync` for Osaka, where one client gets the blocks from another | 0 | 9 | 0 |
| `ethereum/engine` | 0 | 0 | 378: they begin with older forks |
| `ethereum/rpc-compat` | 0 | 0 | all: it wants a chain with older forks from a file |

All 9 of `consume-sync` fail at the same point: the client lacks the method `admin_addPeer`, with which the simulator connects the two.

The simulators don't know the names of this client's errors. So they only look whether a block is refused, and not why. `ethtest` compares the reasons.

## Can it fail?

`tools/can-fail.py ETHTEST FIXTURES` copies tests, changes one thing in each, such as a root, the gas or the name of an exception, and looks whether the runner says what is wrong. Options after these go to `ethtest`. All 36 changes are noticed, with `evm` and with `client`. `tools/can-fail.py ETHTEST --mainnet FILE` does the same with 8 changes to a mainnet block and its witness.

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

A client that dies on some blocks, and one that never ends on them, each gave 7 failures for the 7 tests with such blocks, and the other 591 in the same files passed.
