# Status

## Core: tries, state, database, import of blocks

Only blocks from Osaka on, with BPO1 and BPO2. Earlier forks aren't covered, and blocks from before are "not checked".

| What | State |
|---|---|
| Tries that change a little at a time | Works. Random changes give the root, and leave exactly the nodes, of a trie made at once |
| State on disk, back and forward | Works against a model in memory |
| Power cuts and write errors at each write | **Open fault**: after 3 of the cuts in the test the database can't be opened |
| Import of blocks | Compiles, not yet tested |

### Next

1. The fault above
2. The official tests through the database
3. Reorganizations over many blocks, tests with real kills
4. Speed
