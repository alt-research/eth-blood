# Status

## Core: tries, state, database, import of blocks

Only blocks of Osaka, BPO1 and BPO2. Blocks from before and, on the main network, from Amsterdam on (26 January 2027) are "not checked".

| What | State |
|---|---|
| Tries that change a little at a time | Works. Random changes give the root, and leave exactly the nodes, of a trie made at once |
| State on disk, back and forward | Works against a model in memory |
| Power cuts and write errors at each write to a simulated disk, which may keep any part of what wasn't synced | The state is always that of a block, and at most the block that was being written is lost |
| Real kills | 1,200 with SIGKILL at random moments, in 8 stores of about 300 blocks: sound after each (`tools/crash.sh`) |
| Import of blocks | All official tests of blocks for Osaka, BPO1 and BPO2 (tests@v21.0.3) on a database in memory: 16,373 passed, 0 failed, 1,494 skipped, since they call contracts that the EVM lacks. After each test the whole database was compared with tries made anew, and the head went back to the first block and on again |
| Building blocks | Each valid block of the same tests, built again from its transactions, has the same bytes. In 9 tests with a block of the largest size a transaction is left out, since the builder keeps a few bytes free |
| Reorganizations | In the same tests a block without transactions is put beside each valid block, and then the block itself |
| Real blocks of the main network, each with a witness and no state | 147 blocks from 26,687,119 on. 101 come out as their headers say, with the root of the state. 46 call contracts that the EVM lacks. None counts as valid: the EVM looks for accounts that it doesn't read, a witness lacks those, and nobody can tell the two apart yet |
| Speed | Bad for real blocks: about 0.9 s on average and up to 4.5 s, measured roughly, with 15 programs at a time. A transaction runs again for each thing that it finds only on its way: 1,020 runs for a block on average |
| Reading state that wasn't loaded | Noticed. With that rule taken out, 6,319 of the same tests fail |

### Next

1. State that the EVM asks for while it runs, instead of running again
2. Speed of everything else

### Not tested

- A store larger than memory, or with more than a few thousand accounts
- Power cuts on a real disk

## Crypto: precompiled contracts on curves

[CRYPTO.md](CRYPTO.md) says how they work.

| Contract | State |
|---|---|
| 8, bn254 pairing | Works. All official tests for Osaka, BPO1 and BPO2 (tests@v21.0.3) that call no other missing contract pass on the EVM alone: 29,567 passed, 0 failed |
| 10, KZG point evaluation, and 11 to 17, BLS12-381 | Missing: 2,964 of these tests aren't checked for that reason |

## Runner of the official tests

[TESTS.md](TESTS.md) says how to use it, what it compares and what it has found.

| What | State |
|---|---|
| State tests, tests of blocks, tests with payloads of the Engine API | Works, on the EVM alone and through the import and the database. Osaka, BPO1 and BPO2 of tests@v21.0.3: 46,018 passed, 0 failed, 4,458 skipped, since they call contracts that the EVM lacks |
| Whether it can fail | 36 changed tests and 12 broken clients: all noticed |

### Next

1. Mainnet blocks with witnesses as a mode of this runner, on `Chain.check_alone`
2. The tests with payloads, and those with choices of the head (`reorg`, 83 for Osaka), through the Engine API itself

### Not tested

- The Engine API and JSON-RPC themselves: the runner makes blocks out of the payloads
- Forks before Osaka, and Amsterdam
