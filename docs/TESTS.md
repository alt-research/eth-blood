# Ethereum's official tests

`apps/ethtest` runs the tests that the [execution-specs](https://github.com/ethereum/execution-specs/releases) release as fixtures. Unpack a release, then

```
blood build apps/ethtest -o ethtest
./ethtest --through client fixtures                    # everything, on the client's own import and database
./ethtest --through client fixtures/state_tests/for_osaka/osaka
./ethtest --through client --only clz_from_set_code fixtures/state_tests/for_osaka/osaka
```

The whole release (15 GB) takes half a minute with 12 threads. `--only TEXT` runs the tests with this text in their names, and says all it knows about each. `ethtest` without arguments lists the other options.

It ends with 0 if no test failed, with 1 if one did, and with 2 if none was checked.

## Three ways to run a test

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
- Tests with payloads of the Engine API: also the block's hash, the hashes of the blobs, and the calls that have to fail with -32602. The Engine API itself isn't tested here, since the runner builds the blocks from the payloads. `apps/enginetest` does that.

A reason has to have the exact name that the test gives, or one of them if there are several.

A test counts as passed only if all of this was compared. These are skipped, each with its reason in the summary:

- forks other than Osaka, BPO1, BPO2 and the changes between them
- tests that call a contract that the EVM lacks
- three forms: the one with first states in other files (`engine_x`), the one with choices of the head (`reorg`), and the one with only a transaction

Each part of the tests runs in a program of its own. If that dies, or a test takes longer than `--seconds`, this test has failed, and the others go on.

## Results

tests@v21.0.3, 28 December 2026, for Osaka, BPO1, BPO2 and the changes between them. All three ways give the same for each single test.

| Form | Passed | Failed | Skipped |
|---|---:|---:|---:|
| State tests | 13,194 | 0 | 1,470 |
| Blocks | 16,398 | 0 | 1,494 |
| Engine API | 16,417 | 0 | 1,494 |
| Engine API, syncing | 9 | 0 | 0 |

All that are skipped call the KZG contract (10) or those for BLS12-381 (11 to 17).

evm-blood's own runner had 12,907 state tests passed and 1,757 skipped, and 16,083 tests of blocks passed and 1,784 skipped. Before the pairing for bn254 was added, this one had

- the same for state tests,
- 25 more tests of blocks passed, and as many skipped. These 25 are the change from Osaka to BPO1, which the other runner leaves out.

The pairing then moved 287 state tests and 290 tests of blocks from skipped to passed. One more of each calls it, but also needs the KZG contract.

## Can it fail?

`tools/can-fail.py ETHTEST FIXTURES` copies tests, changes one thing in each, such as a root, the gas or the name of an exception, and looks whether the runner says what is wrong. Options after these go to `ethtest`. All 36 changes are noticed, with `evm` and with `client`.

The other way round, the client was broken in one place at a time. These are the state tests and tests of blocks that failed then with `client`, out of 32,151 with 2,964 skipped:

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
