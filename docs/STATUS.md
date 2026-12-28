# Status

## Core: tries, state, database, import of blocks

Only blocks from Osaka on, with BPO1 and BPO2. Earlier forks aren't covered, and blocks from before are "not checked".

| What | State |
|---|---|
| Tries that change a little at a time | Works. Random changes give the root, and leave exactly the nodes, of a trie made at once |
| State on disk, back and forward | Works against a model in memory |
| Power cuts and write errors at each write to a simulated disk, which may keep any part of what wasn't synced | The state is always that of a block, and at most the block that was being written is lost |
| Import of blocks | All official tests of blocks for Osaka, BPO1 and BPO2 (tests@v21.0.3) on a database in memory: 16,083 passed, 0 failed, 1,784 skipped, since they call contracts that the EVM lacks. After each test the whole database was compared with tries made anew, and the head went back to the first block and on again |
| Reading state that wasn't loaded | Noticed. With that rule taken out, 6,319 of the same tests fail |

### Next

1. Tests with real kills
2. Reorganizations
3. Speed

## Crypto: precompiled contracts on curves

[CRYPTO.md](CRYPTO.md) says how they work.

| Contract | State |
|---|---|
| 8, bn254 pairing | Works. All official tests for Osaka, BPO1 and BPO2 (tests@v21.0.3) that call no other missing contract pass on the EVM alone: 29,567 passed, 0 failed |
| 10, KZG point evaluation, and 11 to 17, BLS12-381 | Missing: 2,964 of these tests aren't checked for that reason |
