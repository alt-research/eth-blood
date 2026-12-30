# Status

## Core: tries, state, database, import of blocks

Blocks of Osaka, BPO1, BPO2 and Amsterdam. Those from before are "not checked". What stands here was measured with Osaka, and [Amsterdam has its own section](#amsterdam).

| What | State |
|---|---|
| Tries that change a little at a time | Works. Random changes give the root, and leave exactly the nodes, of a trie made at once |
| State on disk, back and forward | Works against a model in memory |
| Power cuts and write errors at each write to a simulated disk, which may keep any part of what wasn't synced | The state is always that of a block. A kill loses nothing. **A loss of power can cost the last blocks that the client has called valid, 16 at most; it then starts with an older head and fetches them again** ([why](DESIGN.md#what-is-on-the-disk-when)). It never leaves a mix, and never a head without its block. 270 cuts in a row with any of the sectors that weren't synced, kills between them, and a disk that fails at each write and each sync in turn, that is full at any size, or that takes half of a write |
| The state after a block, which is written after its answer (format 6) | A kill at any moment loses no block that was `VALID` and no choice of the head that was answered. A loss of power takes only what no sync has covered: that is 5 to 9 ms longer than before for the block in the middle, and no more blocks ([DESIGN.md](DESIGN.md#the-state-after-a-block-comes-after-the-answer)). `torn-store.py kills` ends the client right in that gap: 3,000 kills with branches in the chain, 0 wrong. **The older runs with kills and cuts on this page say little or nothing about that gap**: of clients with a fault just there they find 0 to 14 in 200 cases, and `kills` 84 to 135. On the finished version again: 860 cuts, 1,100 with branches, 1,300 logs and mixed folders, 300 failing disks, and 6 trees with 30 kills each, all 0 wrong ([TESTS.md](TESTS.md#right-after-an-answer)) |
| A disk that fails below the real client on Linux (`tools/bad-disk.py`) | 3,940 cases, 0 wrong, and 77 more with syncs that never end: after a write or a sync that failed nothing is `VALID` anymore, and the client says why. A new start goes on from the last block that it chose, after it has written everything again that no sync had covered, so a loss of power right then takes nothing ([TESTS.md](TESTS.md#a-disk-that-fails)) |
| A disk that is full (`tools/full-disk.py`) | 1,950 cases, 0 wrong: the disk gets full at a block, the log, a table, the list of files, or while old blocks get packed. The client answers no `VALID` from then on and says that the disk is full. After a new start with room it goes on from the last block that it chose. [More](TESTS.md#a-full-disk) |
| A folder of an older format | Format 7 goes on with a folder of format 6 at once, and the older version refuses it from then on. Folders from before are refused in words, and stay as they are: their chain has to be synced or imported into a new folder. `tools/formats.py` tries it with two versions, in both directions: 42 cases right, 0 wrong. After the change from format 6, 300 kills, 300 power cuts and 200 of them with branches: 0 wrong. The same with 3 million accounts, also with 32 kills while the old files are merged ([TESTS.md](TESTS.md#folders-of-another-version)) |
| Keys that others choose | Whoever makes a contract can choose the numbers of its slots so that a hash without a secret puts them all in one place. The index of the fronts and the filters of the files (since format 7) have a hash with a secret of the folder. [The list of all tables](DESIGN.md#keys-that-others-choose) says for each who chooses its keys and what happens at worst |
| The end by SIGTERM | 0.21 s at most in 37 ends under blocks, and 0.69 s at most in 38 on a busy disk, and in about a second if the line about it can't be written. It doesn't wait for the disk, even for one that doesn't answer. It loses nothing that a kill wouldn't, so nothing that had an answer. Not tested with a disk that hangs inside Linux: then no process goes, whatever the signal ([DESIGN.md](DESIGN.md#what-is-on-the-disk-when)) |
| The same with the whole client on Linux, by the calls that it made (`tools/torn-store.py`) | 1,200 power cuts, with syncs that take up to 3 s: 0 wrong, 931 lost nothing, 136 lost one block, 43 lost 2 to 4 and 90 lost 5 to 16. If its last blocks are gone, the client says which and in which file, unless the note of how far its log went is lost with them: 800 more cuts and 500 logs that were cut or removed, 0 wrong ([TESTS.md](TESTS.md#power-cuts-and-files-that-dont-belong-together)) |
| Real kills | 1,400 with SIGKILL at random moments, in 14 stores of about 200 blocks that were synced beside their answers: sound after each, and nothing lost (`tools/crash.sh`). 800 more while whole files go in. Before that, 1,900 with a sync of each block |
| A start on a large state | 0.12 s with 17.7 GB of which nothing is in the system's memory, instead of 3.3 s. A page of a filter or an index is compared with its checksum when a lookup first needs it. One changed bit anywhere in these pages is noticed there, and no answer is ever wrong (`vendor/kv/pages_tests.blood`): seven faults on purpose, in each of which some page wasn't compared, all fail that test |
| Little memory | The client needs no more memory of its own for a larger state: 300 to 400 MB after 200 blocks on 17.7 GB. With a limit of 800 MB in all, blocks with 2,000 reads at random places take about twice as long as without one, and with 400 MB three times, right each time. **Whether 8 GB are enough for the main network isn't tested** ([DESIGN.md](DESIGN.md#what-grows-with-the-state)) |
| `--examine on` | Reads everything once and in order, on all cores, with about 70 MB of memory of its own: 17.7 GB in 36 s on 32 threads. A row that is changed, gone or one too many in any table of the state is noticed, and nine faults in the look itself on purpose all fail its tests ([TESTS.md](TESTS.md#a-look-at-everything)) |
| Power cuts while the chain changes its branch, and files of two moments and cut logs of such a chain (`tools/torn-store.py branches`, `mixed-branches`, `logs-branches`) | 3,500 cuts, 1,200 folders and 1,200 logs, 0 wrong. A client that never syncs its log fails 31 of 300 cuts, and one that keeps silent about lost blocks 15 of 200 logs |
| Many tasks that read codes (`tools/heavy-blocks.py --cold codes`) | A block that calls 800 contracts with 64 KB of code each takes 376 ms with all of it on the disk, and 65 ms with all in memory. Before the lock around these reads went, 772 and 100 ms ([TESTS.md](TESTS.md#many-long-codes)) |
| A database with something wrong in it | `Broken`, never an invalid block and never a built block with a wrong root. Tried with single wrong entries in the tables of accounts, slots and nodes |
| Import of blocks | All official tests of blocks for Osaka, BPO1 and BPO2 (tests@v21.0.3) on a database in memory: 17,867 passed, 0 failed, 0 skipped. After each test the whole database was compared with tries made anew, and the head went back to the first block and on again |
| Building blocks | Each valid block of the same tests, built again from its transactions, has the same bytes. In 9 tests with a block of the largest size a transaction is left out, since the builder keeps a few bytes free |
| Reorganizations | In the same tests a block without transactions is put beside each valid block, and then the block itself |
| State that the EVM asks for while it runs | Works, in `vendor/evm`. The same 17,867 official tests ran in both ways, with everything there from the start and with a world that starts empty and gets one thing at a time (`apps/reads`): 20,929 blocks, 25,011 transactions, 301,005 reads. After each transaction gas, result, logs, changes, and the warm accounts and slots are the same, and so is the state's root after each block. All 13 opcodes that read state have waited: SELFDESTRUCT 69,966 times, CALL 27,186, SSTORE 24,769, DELEGATECALL 4,384, CALLCODE 3,226, STATICCALL 2,993, SLOAD 2,560, CREATE 1,998, EXTCODESIZE 1,327, CREATE2 1,285, BALANCE 643, EXTCODECOPY 411, EXTCODEHASH 209 |
| What that costs if all is there from the start | Nothing in the EVM's loop: +0.0 % at the minimum and -0.3 % at the median of 12 rounds in turns on a server, and the same number of instructions on a laptop. Calls take 5 % more instructions there, in the same time or less. On the server, which was busy, they took 3.5 % more at the minimum and 8.4 % less at the median, so that isn't settled |
| Somebody who doesn't give what is asked for | 101,550 more runs of these blocks, with a reader that fails or gives nothing at some point, or with none: an error each time, never a result |
| Real blocks of the main network, each with a witness and no state | 147 of 147 are valid, from 26,687,119 on. With one node or code of the witness taken away, 40 times for each block: 5,874 times the client says which one is missing, 6 times the block is valid without it, and never anything else |
| The same 147 blocks, one after the other through the database, which gets the parts of the state from the witnesses (`apps/replay`) | All 147 come to the root that their headers say. Going back isn't possible there, since no witness has the nodes for it |
| Transactions that run ahead on other cores | Works for the import into the database and for blocks that come with a witness (`Chain.check_alone`). [DESIGN.md](DESIGN.md) has the rules, all that a transaction can depend on, and what a hostile block can do |
| Whether that ever changes a result | All 17,867 official tests of blocks and three hostile ones: 17,870 passed, 0 failed (`tools/reads.sh`, with 6 and with 17 cores). Each transaction also runs by itself, after it was stopped at three questions (68,841 stops), and each block again with 1, 2, 5 and 16 helpers, with random pauses, wrong guesses and stops, and with runs ahead that end at once, somewhere, never or by the clock: 146,524 times. New random blocks, written and judged by eth-rattle, with many transactions between a few accounts: 120,743 blocks, 679,030 transactions, 0 failed. The 54,133 blocks of Amsterdam also ran 81,813 times with their own list of accesses and 102,587 times with a wrong one: 0 failed |
| The same for the import into the database | All 35,803 official tests of blocks for Osaka, BPO1, BPO2 and the changes between them, each on its own database: 0 failed, 0 skipped, in each of six ways: with 1, 5 and 16 helpers, with and without random pauses, wrong guesses and stops, and with the files on a disk. The 54,125 for Amsterdam, with their lists of accesses: 0 failed. 12 random trees of blocks with branches, with 8 kills and 3 damaged files each, came to what eth-rattle's client says |
| Blocks full of small transactions | On 32 cores where nothing else ran, 2,857 transfers take 22.1 ms from one sender (20.3 without helpers) and 48.6 from as many senders (63.4 without). 550 calls of a token take 13.9 ms from one sender (12.9 without) and 20.5 from as many senders (21.5 without). With one sender alone, helpers cost 0 to 2 ms ([DESIGN.md](DESIGN.md#what-a-run-ahead-leaves)) |
| Contract calls that repeat inside a block | A precompiled contract that takes long runs once for the same input, also if a run ahead that was for nothing had asked it: a block of 60 million gas with one proof again and again takes 5 ms instead of 447. Inputs that are all different gain nothing, and the worst block stays at 1.6 s ([DESIGN.md](DESIGN.md)). Calls that differ in one byte, the length, the contract or the fork each get their own answer: a test on both sides of the step to Amsterdam, with and without helpers, and it notices each of the four faults |
| Memory for codes | 256 MB at most, with all that belongs to a code. A test puts 299 blocks with six new contracts each on a store with a small limit: codes leave the memory again and again, and each one comes back from the database, also after the last block was taken back and put again, and after a new start |
| Reads without the lock of the database (`kv.Front`) | What a block's helpers, its tries and the kept states read is one moment of the database, whatever is written, flushed or merged meanwhile. Tested with random orders of steps, with many tasks at once, and with all files of such a moment merged and removed while six tasks read there. 16 faults on purpose were noticed ([TESTS.md](TESTS.md#readers-beside-everything-else)). With 16 tasks a lookup in memory takes 2.3 µs instead of 58.5 |
| A disk that fails while many tasks read | Whatever a dead disk doesn't give is unknown, and never nothing or 0 (`pkg/store/look_tests.blood`). Of 16 deliberate faults in the import the tests notice 15. The last one only costs time |
| Tries on several cores | Each block's root and nodes are those that one task makes, and a root that differs from the header's is made again by one task. A trie of slots with many changes is split among tasks too: a block that spends 60 million gas on writes in one contract takes 56 ms instead of 102 |
| Speed of real blocks from their witnesses | 42 ms on average for the 147 blocks, with 16 cores of a server where nothing else ran |
| Speed of the import into the database, on a server with 16 cores for it | 25.4 ms on average for the 147 real blocks, half of them under 24.7, from `newPayload` to `VALID`, and 26.4 with the choice of the head. In five rounds in turns, the version whose helpers read with the lock of the database took 28.8 and 29.7, and won no round. With 4 cores there is no difference (42.8 and 42.5). The state is a small one in memory |
| Speed of the import into the database, on one core | 59 ms on average for 16 real blocks on a laptop, with 30 million gas and 2,442 reads each. Before the EVM asked by itself it was 285 ms, measured in turns. Earlier numbers here (462 and 396 ms) had the start of the library for blobs in them, 1.7 s once, which a client does before its first block |

### Next

1. Speed: tries while transactions still run, and less work after the last transaction
2. The root of Amsterdam's blocks beside their run, by their access lists ([AMSTERDAM.md](AMSTERDAM.md#all-transactions-by-the-list))

### Not tested

- A store with the whole state of a large network. The largest one with blocks on top so far had 17.7 GB
- Power cuts on a real disk: all cuts were simulated, by keeping only a part of what no sync had covered
- A disk that hangs inside Linux. No process ends then before the disk answers, whatever the signal, and SIGKILL neither

## Crypto: precompiled contracts on curves

All contracts of Osaka are there. [CRYPTO.md](CRYPTO.md) says how they work and how fast they are.

| What | State |
|---|---|
| Official tests for Osaka, BPO1 and BPO2 (tests@v21.0.3): states, blocks and payloads | 50,467 passed, 0 failed, 0 skipped, on the EVM alone and again through the import with its database. Before this work 3,541 of the states and blocks weren't checked |
| The same payloads and those with choices of the head, through the Engine API (`enginetest`) | 17,994 passed, 0 failed, 0 skipped |
| 6, 7 and 8, bn254 sums, multiples and pairing | 16 of 16, 19 of 19 and 14 of 14 cases of Geth |
| 10, KZG point evaluation | 122 of 122 cases of `verify_kzg_proof` (consensus-specs v1.6.1), and the same answers as c-kzg-4844 for 200,000 inputs |
| 11 to 17, BLS12-381 | 473 of 473 cases in the files of EIP-2537 |
| 0x100, signatures on P-256 | 782 of 782 cases of Geth, which hold those of Wycheproof |
| Comparison with eth-rattle | 480,000 random inputs, 100,000 for each of 6, 7 and 0x100 and 20,000 for each of the others, about a third of them damaged on purpose: the same output and gas for all. For contract 1 300,000 inputs through both clients: the same output |
| Comparison of 6, 7 and 0x100 with the EVM's own plain code | The same 300,000 inputs: the same output and gas for all |
| Speed on mainnet's inputs, before and after | A multiple on bn254 187 and 34 µs, a sum 21 and 2.2 µs, a signature on P-256 499 and 59 µs. All three are faster than eth-rattle's |
| Signers of transactions and authorizations | Each is found out once, and then taken from a table. All official tests above pass with the table and without it. If the table's key leaves out any one of its four values, a test fails |
| A block of 2,857 transfers made here | 26 ms instead of 217 ms from one sender, 82 instead of 274 from as many as there are transfers; eth-rattle takes 26 and 87 ([the four steps](CRYPTO.md#where-the-time-of-a-block-goes)) |
| Limits on what others can make the client hold or do | 156 of 157 make a test fail if they are taken away ([LIMITS.md](LIMITS.md#which-of-these-a-test-holds)) |
| Start of the client | One trusted setup instead of two, loaded beside the rest: the ports answer after 0.05 s instead of 5.4 s |

Each case with an output ran with just enough gas, with less and with more. `contracts check` does that.

All of this passes with programs built with and without `--lto full`, but for the comparison with eth-rattle, which ran with it only.

Not done: nobody has audited `pkg/bn254`, `pkg/p256` and `pkg/inverse`. eth-rattle's contracts and these share some ideas, though no code, so a mistake in such an idea could be in both. The official tests and the EVM's plain code are the check against that.

Open: the tests of `pkg/p256` don't notice if one of eight checks of its input or result is taken out. [CRYPTO.md](CRYPTO.md) has more.

## Input from outside

[LIMITS.md](LIMITS.md) has all limits, beside those of Geth, Reth and eth-rattle.

| What | State |
|---|---|
| The pool when it is full | What a block could have beats what waits behind a gap, then the fee decides. 400 of 400 good transactions got into a pool that one account had filled with others |
| JSON with millions of values | Counted before it is read. A request with 5 MiB of zeros took 677 MiB, now four of them take 44 |
| Contract code that looks like a node of a trie (0xc22001) | Code has a key of its own in the database, so the two never meet: tried with starts after SIGKILL, blocks that call and copy it, and the snapshot sync |
| Power cuts | 3,000 folders as a cut at any moment could leave them, 750 of them from the first start. After each the client starts, has every chosen block and goes on. Before, half a key in the first start could end it for good |
| Files of different moments, and two changed files | 1,000 folders, none with a wrong answer |
| Limits that no test holds | 1 of 157 ([LIMITS.md](LIMITS.md#which-of-these-a-test-holds)) |

What other parts had to fix is in their sections: senders that were recovered for every log, logs without a limit in bytes, calls that ran twice, hashes that were looked for in a list, bodies with millions of items, and questions that waited with up to 16 MiB of one node.

## Amsterdam

The fork of 26 January 2027. [AMSTERDAM.md](AMSTERDAM.md) says what changes, how a block is checked, and what is missing.

| What | State |
|---|---|
| Official tests for Amsterdam (tests@v21.0.3), on the EVM alone and again through the import with its database | 71,135 passed, 0 failed, 0 skipped: 16,907 of states, 27,040 of blocks, 27,085 with payloads, 9 of syncing, 94 of transactions alone |
| The same payloads and those with choices of the head, through the Engine API (`enginetest`) | 27,180 passed, 0 failed, 0 skipped |
| The access list (EIP-7928) | Made by each block, and compared with the header. For each valid block of these tests the list that comes with it has the same bytes, and comes back with the same bytes when it is read and written again |
| Building blocks | Each valid block of the same tests, built again from its transactions, has the same bytes and the same list |
| Random blocks, against eth-rattle ([TESTS.md](TESTS.md#random-blocks-against-another-client)) | 136,020 blocks of the fork, 100,420 that are its first, and 55,965 payloads of both kinds, 14,288 of them with another access list: 0 different |
| Trees of blocks that go through the fork, with kills and damaged files, and eth-rattle beside it (`tools/random-chains.py --amsterdam`) | 610 trees, 0 wrong answers |
| 137 faults put into the new rules, one at a time | The official tests notice 121, tests in the packages 14, and 2 change no result |
| The real program from Osaka into the fork, back over it and in again, with a kill (`tools/drive.py ETHBLOOD amsterdam`) | 18 checks passed, 0 failed |
| Hostile blocks of 60 million gas through `newPayload`, new to the client, on a server ([AMSTERDAM.md](AMSTERDAM.md#what-a-hostile-block-costs)) | Of 31 kinds the worst, proofs of blobs, takes 0.49 s with 16 cores and 0.47 with 4 (eth-rattle 0.78 and 0.76). Before Amsterdam, proofs of blobs in transactions that depend on each other take [1.6 s](DESIGN.md#what-a-hostile-block-can-do). **A block that calls 19,500 different codes takes 0.2 to 0.5 s, and 3 to 4.6 s with a cold disk** |
| Access lists of older blocks | Kept as long as the blocks that were run here, and the consensus client gets them (`engine_getPayloadBodiesByHashV2` and `ByRangeV2`) |
| Several cores for one block | Works, by its list of accesses, which nobody has to believe ([DESIGN.md](DESIGN.md#by-the-list-of-accesses)) |

## Engine API and JSON-RPC

Lighthouse, Teku and Lodestar drive ethblood on private networks that begin with Osaka and go over the fork to Amsterdam, and it builds blocks there that Geth and eth-rattle take. [RPC.md](RPC.md) has the methods, the limits, the network and the gaps.

| What | State |
|---|---|
| Official Engine tests through the handlers and the database (tests@v21.0.3) for Osaka, BPO1, BPO2 and the changes between them | 17,911 passed, 0 failed, 0 skipped |
| The same for reorganizations, Osaka | 83 passed, 0 failed, 0 skipped |
| Examples of execution-apis (commit 074c220c), 470 files | 330 passed, 0 failed, 140 skipped. Of these, 131 call or trace in blocks of forks before Osaka, and 9 want methods that this client doesn't have: `testing_*` |
| The public port with 24 callers who never stop asking for what costs most, one block right after the other (`tools/crowd.py`), on a server with 32 cores | `newPayload` took 68 to 71 ms at the median beside them and 119 ms at most, against 58 to 62 ms without them, in three runs of 50 blocks each. The version before, whose public port was in the same process, took 66 and 69 ms and 121 ms at most in turns with it. Both processes together had 1.8 GB at most, that version 1.8 as well. Somebody else's block number took 1.4 to 1.6 ms at the median and 82 ms at most. These numbers are for 16 heaps of glibc for the client and 4 for the public process, which the client sets itself (glibc 2.39; with another C library nothing is set, and nobody has measured it). Two proofs of old states are made at once and four wait; the others are told to ask again |
| `eth_createAccessList`, `eth_simulateV1`, the traces, and calls and estimates with changes, against Geth 1.17.12 on random blocks (`tools/beside-geth.py`) | With the rules of Osaka and Amsterdam, 57,258 answers for 520 blocks: 57,231 the same, 25 errors in other words, 2 different, both on purpose. After the last changes again 39,637 for 360 blocks: 39,621 the same, 16 in other words, 0 different ([RPC.md](RPC.md#traces-access-lists-and-simulated-blocks)) |
| Official tests of states and blocks, Osaka to Amsterdam, with every message watched as for a trace | 76,503 passed, 0 failed, 0 skipped, on the EVM alone and through the import, and on the EVM alone also without the steps, as for `eth_createAccessList`. With a fault put into the watcher on purpose, 2,545 failed |
| The real program over its two ports (`tools/drive.py`) | All 263 checks passed on Linux, including [replacing a blob transaction during a build](TESTS.md#six-nodes-across-amsterdam). The suite also covers branches, about 100,000 changed requests, reads while a large block runs, faults on purpose, filters, WebSockets, the page for Prometheus, 5 kills with SIGKILL and a state that has lost its last blocks. Earlier runs included macOS and machines with 2 and 4 cores |
| Tests of the packages `rpc`, `rpc_server`, `apart`, `live`, `chain`, `store`, `peers`, `blob_proofs` and `evm` | 390 passed, 0 failed |
| A fault in a request to the public port ([RPC.md](RPC.md#what-a-fault-in-one-request-ends)) | Ends only the process of that port, which is there again after 13 to 23 ms. Meanwhile 30 blocks took 5 to 10 ms at most. A fault in a request of the consensus client, in the import of a block, or in what the client itself reads for others still ends the client |
| What other nodes send, in a process of its own that the client doesn't trust ([DESIGN.md](DESIGN.md#other-nodes-in-a-process-of-their-own)) | A fault there ends only that process, and the connections are back after about a second. Tried by killing it every few seconds during syncs from Geth and eth-rattle, over a day's worth of blocks, and by one that lies about everything: no wrong state, no wrong block `VALID`, no right one `INVALID`. A state sync takes 17 % longer for it, and a block no longer |
| Right blocks, transactions with blobs and messages with random damage ([TESTS.md](TESTS.md#right-blocks-with-random-damage)) | 9.3 million rounds in the parsing code, 141,823 damaged blocks and 92,169 damaged transactions with blobs against the finished program: no trap, no internal error. The client called 5,081 of the blocks valid, all of them with the right state and transactions |
| Filters and subscriptions beside those of Geth 1.17.12, over 240 heads of which 207 were on another branch (`tools/news-beside-geth.py`) | 27,224 logs, removed logs, blocks, headers and waiting transactions: the same, and in the same order but for the transactions, which Geth takes in any order of accounts. If a head brings several blocks, ethblood names all of them, and Geth only the newest |
| Blocks beside 90 WebSockets with 32 subscriptions each (`tools/listeners.py`) | `newPayload` at the median, for blocks of 2,857 transfers: 35.9 ms with nobody, 36.2 ms if all read, 35.0 ms if nobody reads. For blocks that write 2,200 slots 59.7, 60.4 and 61.8 ms |
| ethblood behind Lighthouse 9.0.0 with all validators, alone on its network | It built every block. After SIGKILL it went on, and the chain was finalized |
| [Six nodes across Amsterdam](TESTS.md#six-nodes-across-amsterdam), with Geth, Nethermind and Reth | The run ended unexpectedly after 8 hours and 25 minutes. The three eth-blood nodes reopened at block 4,743 and agreed with Nethermind through its last block, 4,738. All six rejected two proposals from eth-blood with mismatched blob hashes |
| Replacing a blob transaction while a block is built | v0.1.0 can return an incomplete bundle. The builder now takes the blobs with the transactions. `tools/drive.py busy` checks both the original and the replacement on Osaka and Amsterdam |
| Three nodes on one network, with transactions to each: ethblood behind Lighthouse, ethblood behind Teku 26.12.1, and Geth 1.17.12 behind Lighthouse | 271 blocks, of which the two ethblood have built 131, with 5,386 transactions of all five types, 854 blobs and 7,118 logs. Blocks, headers and receipts as JSON and as bytes, logs, 549 transactions, 260 proofs, balances and codes, 15 calls and estimates: no difference between either ethblood and Geth |
| Four nodes for 92 minutes, with 30 kills, cuts and nodes that begin with nothing ([RPC.md](RPC.md#kills-cuts-and-memory-over-90-minutes)) | 735 blocks with 37,802 transactions. No difference between Geth and any of the three ethblood, which left a branch for another one 24 times. All agreed within half a minute after most events. The slow ones had their reasons in the consensus clients and in the machine, and once Lighthouse needed 18 minutes to check all blobs again, which ended the run |
| Four nodes over the fork to Amsterdam, and 66 minutes beyond it: two ethblood, Geth 1.17.12 and eth-rattle v0.3.1, each behind Lighthouse, with kills, cuts and three starts from nothing ([RPC.md](RPC.md#over-the-fork-to-amsterdam)) | 775 blocks with 24,997 transactions. No client called a block invalid. No difference between ethblood and Geth, and the access lists of all three clients are the same |
| The same behind Lodestar 2.1.1 and Teku 26.12.1 | 387 blocks with 13,948 transactions, no difference to Geth. Lodestar and Lighthouse got all payloads of final blocks back from ethblood |
| Memory over 60,000 small blocks, a dozen new accounts and slots in each (`tools/memory.py`) | 150 MB after 6,000 blocks, 192 after 20,000, 217 after 40,000, 229 after 60,000. With 150,000 empty ones it stayed below 200 MB. What still grows then has limits ([RPC.md](RPC.md#kills-cuts-and-memory-over-90-minutes)) |
| Two nodes before that: ethblood behind Lighthouse, and behind Teku, beside Geth | 243 blocks with 3,625 transactions, and 186 with 2,104. No difference, but 4 calls and 4 estimates in the first run asked ethblood for a state more than 128 blocks back, which it doesn't have |
| ethblood killed, both stopped, its folder lost, both folders lost | Comes back to the head by itself each time, in 5 to 30 seconds for up to 157 blocks. If a folder is lost, it needs another node to fetch from |
| Requests while a block of 50 million gas is built and imported, which takes 0.35 s on a laptop | Blocks, receipts, logs, waiting transactions, `getBlobs`, balances, codes, slots, proofs, calls, estimates and new transactions: 13 ms at most on the laptop, 3 to 6 ms on a server with 2, 4 and 32 threads |
| Whether each answer comes from one state | 6 callers while 300 blocks came, 3,500 to 4,000 looks: always. A call took 0.7 ms at the median and 14 ms at most |
| Blocks that write about 2,200 new slots each, 400 in a row, on a server that keeps 128 states | 1 of 100 `eth_getBalance` took longer than 12 ms, and before this 306 ms. The longest took 2.2 s, while the database put its files together |
| A network with another deposit contract than the main network's, against Geth (`tools/beside-geth.py`) | Works since 29 December 2026. Before, the client would have called the first block with a deposit there invalid |
| A fork in the genesis file that this client doesn't know | It says so at the start, and answers `SYNCING` for blocks from then on |
| SIGTERM as the first process of a container, where the kernel ignores signals that nobody handles | Ends the client cleanly |

A block that needs something that this client lacks gets `SYNCING`, never `VALID`.

### Next

1. Days on a private network with the changed builder
2. Prysm and Nimbus

### Not tested

- Prysm and Nimbus
- More than six nodes, or a full day of building blocks under load
- A state the size of mainnet
- Filters and WebSockets with real wallets and explorers, and the page with a real Prometheus over days

## Runner of the official tests

[TESTS.md](TESTS.md) says how to use it, what it compares and what it has found.

| What | State |
|---|---|
| State tests, tests of blocks, tests with payloads of the Engine API | Works, on the EVM alone and through the import and the database. Osaka, BPO1 and BPO2 of tests@v21.0.3: 50,476 passed, 0 failed, 0 skipped, in each of the three ways (`evm`, `client`, `disk`) |
| The same through the Engine API (`apps/enginetest`) | The 83 with choices of the head and the 1,329 with payloads for the rules of Osaka: all passed |
| Blocks of the main network with witnesses | 147 of 147 are valid |
| Random blocks, against eth-rattle | 352,880 random blocks and 360,000 changed official tests: both clients say the same of each |
| Random chains with branches (`tools/random-chains.py`), in a random order, with SIGTERM and SIGKILL, beside eth-rattle | 100 trees with 9,986 valid and 2,370 invalid blocks, 1,561 changes to another branch, 151 stops by SIGTERM and 844 by SIGKILL: 651,000 answers checked, none wrong |
| Whole files that come in and ranges that go, as with a state from other nodes (`tools/crash.sh … fill`, `tools/torn-fill.py`) | 900 kills and 2,000 power cuts: every step that was done is there, and none is there in part. With blocks instead, 450 more kills were sound too |
| Readers beside everything that changes the database (`pkg/store/many_tests.blood`) | 12 readers and 3,000 batches on real files, 8 seeds, with 32 buffers and with 2: each answer right |
| Old blocks with their receipts and lists of accesses: packed once they are final, and given up behind `--history` (`pkg/store/old_tests.blood`, `tools/torn-store.py`, `tools/bad-disk.py`, `tools/big-chain.py --old`) | A kill at each of more than 200 operations and a loss of power at each write and sync in the store's tests. In the real client 3,900 cuts, 800 shortened logs and 960 faults of a disk, with files of 4 and of 16 blocks: 0 wrong. A chain of 3,000 blocks with 25 kills, over the fork to Amsterdam: the last 600 were right with their lists of accesses, and 2,366 of the 2,400 before them were gone. The other 34 are fewer than one file and the slack. [17 faults on purpose](TESTS.md#old-blocks) are noticed |
| One changed file of the database | 3,888 tries, among them each log of the database removed by itself: never a wrong answer, and never a loss without a word |
| Whether it can fail | 36 changed tests, 8 changed mainnet blocks and witnesses, and 12 broken clients: all noticed. Of 29 faults in the parts for branches and saving, the random chains find 28; the last one has no effect |
| Hive ([TESTS.md](TESTS.md#hive)) | All tests from Osaka to Amsterdam, 0 failed: `eels/consume-rlp` 44,932, `eels/consume-engine` 44,996, `eels/consume-enginex` 17,911 and 27,085, `eels/consume-reorg` 169, `eels/consume-sync` 18. Syncs with five other clients: with all blocks 12 of 12, with the state 7 of 8. Nobody but Besu gets a state from Besu there. `devp2p`: 5 tests fail, of which 4 fail with Geth too, and [the fifth has a reason](NET.md#go-ethereums-own-tests). `ethereum/rpc-compat`, with a chain and answers made anew from Osaka on: 391 of 400, and the other nine are for `testing_` methods that this client doesn't have. Not covered: `ethereum/engine`, which begins with older forks |
| Reading ahead by the list of accesses of a block of Amsterdam ([DESIGN.md](DESIGN.md#reading-ahead-by-the-list-of-accesses)) | All official tests for Amsterdam pass with it, also with tasks that wait at random places. A block that nothing is in memory for takes 384 ms instead of 790 at the median, and one with all in memory 17 to 20 instead of 32 to 35. Lists that are made to cost time don't make a block slower than that without them ([TESTS.md](TESTS.md#lists-that-are-made-to-cost-time)) |
| Most of this before a push, with the tests in all packages | `tools/check.sh`, about seven minutes on a busy machine |

### Next

1. Finish a twelve-hour run on the six-node network, including the second split

### Not tested

- Forks before Osaka
- Cutting power to a physical disk. The [unexpected stop on Hoodi](TESTS.md#hoodi) was on a virtual machine
- A million old blocks on a real network. The index of transactions for that many blocks, about 22 GB, is an estimate

### Known faults

- No answer waits for the disk anymore, unless 16 blocks wait for it already. With 250 blocks that each fill 2,200 new slots, one every 50 ms (`tools/slow-disk.py`), `newPayload` took 61.8, 59.3 and 60.3 ms at the median in three turns with the version before, which took 65.9, 66.6 and 64.2, and `forkchoiceUpdated` 1.0, 0.8 and 0.9 instead of 3.2, 3.2 and 3.0. If each sync takes 200 ms, blocks that change little had their answers after 1.3 and 0.8 ms instead of 204 and 203. The longest `newPayload` took 112, 77 and 97 ms against 92, 149 and 75. Those blocks have a core all the time and wait for nothing: that server is up to 40 % slower at some times than at others, for both versions
- A program from before 29 December 2026 can't open a store that a newer one has written, and only says `Error.Corrupt`. The other way works. From then on the folder has the number of its format, and a program that doesn't know it says so in words and changes nothing. The fourth format has blocks, receipts and changes in files beside the database, and the fifth a checksum for each page of a table's filter and index. A folder of an older format isn't brought to it: the client says so and changes nothing, and the chain has to be synced or built anew
- With more files, a flush has the lock a little longer: 0.04 ms with 36 files, 0.37 ms with 969. A state of the main network has about 5,500
- `state_root` leaves out accounts of a first state that have no nonce, balance and code. The specs keep them until a transaction touches them. It can't happen on a real network ([TESTS.md](TESTS.md#accounts-with-nothing-in-them))

## Other nodes

The client talks to other nodes: it serves its blocks and transactions, and fetches what its consensus client names. [NET.md](NET.md) says how it works, with its options and limits.

| What | State |
|---|---|
| RLPx, discovery v4 and v5 with one node record, fork identifiers, `eth/69` to `eth/72`, `snap/1`, `snap/2` | Works between nodes of this client: in memory, on a simulated network with faults, and over 127.0.0.1 |
| Beside eth-rattle 0.3.0 and Geth 1.17.12 on 127.0.0.1, with go-ethereum's private chain of 600 blocks (`tools/net_beside_others.py`) | Blocks, receipts, whole states and transactions with blobs, in both directions, with each of `eth/69` to `eth/72`. 15 checks with eth-rattle, which speaks up to 71, and 11 or 15 with Geth: all passed |
| Blobs in cells (`eth/72`, EIP-8070) | Gives all cells, and always takes whole blobs. It doesn't take only a part of the columns, which is what the EIP is for. [More](NET.md#blobs-in-cells-eth72) |
| Clients with each other on 127.0.0.1 (`tools/net_sync.py`, with the next two rows 83 checks: all passed) | A new client fetches 800 blocks from the newest head alone, in 2 to 4 seconds, to the same state root. Also with a head that moves, another branch, payloads before their parents, SIGKILL on the way, and beside nodes that lie, say nothing, stop in the middle, or have an invalid block |
| Beside eth-rattle 0.3.0 on a chain of 800 blocks that begins with Osaka (`tools/net_sync.py --other`) | eth-rattle fetches it from this client, and a new one of this client from eth-rattle, to the same state root. Transactions go both ways, with blobs from eth-rattle to here |
| States for others (`tools/net_sync.py`, parts `states` and `snap`) | Whole states after blocks 800, 736 and 673 of 800, with every proof checked by `apps/peer`. eth-rattle 0.3.0 with `--sync snap` gets its state from this client |
| A state from others, for networks that began before Osaka (`tools/snap_sync.sh`) | A million accounts, three contracts with 150,000 slots each and 20,000 with codes, from Geth 1.17.12, from eth-rattle 0.3.0 and from both, while a block comes every 0.3 to 0.4 seconds. Whole after 19 to 38 seconds, also with up to 6 times SIGKILL. 5 of 5 clients had the right state, and 13 of 13 before the last changes, found by reading all of it again |
| The same with lists of accesses (`snap/2`, EIP-8189), on a chain that has come to Amsterdam | From Geth 1.17.12, from eth-rattle 0.3.0 and from both, with up to 19 kills: 18 of 18 clients had the right state, found by reading all of it again. It is what a new sync does once Amsterdam began long enough ago. [More](NET.md#with-lists-of-accesses-snap2) |
| The blocks from before such a state (`tools/snap_sync.sh FOLDER old ..`) | Headers, bodies, receipts and lists of accesses, checked against the headers, from Geth 1.17.12, from eth-rattle 0.3.0, from both and beside a liar, back to the first block or to `--history`, while new blocks come and with up to 6 kills. 1,100 to 8,800 blocks in 4 to 27 seconds. 11 of 11 runs were right, with 401 checks: all payload bodies are Geth's afterwards, and a second client got them from the first. [More](NET.md#the-blocks-from-before-that-state) |
| Joining a private network that began with Cancun, as Hoodi did (`tools/join-trial.py`), beside Lighthouse from a checkpoint, with one first node, 20 kills and stops, and a full disk on purpose | Two trials: at the head again after each. All blocks and receipts since the first one, and 1,518 accounts and 702 slots with proofs, were Geth's. [More](NET.md#a-network-that-begins-with-cancun) |
| Hoodi, a public network (`networks/hoodi`, `tools/join.py`) | v0.1.0 was at its head after 47 minutes from an empty folder, and had 458,000 older blocks after 58. Accounts, slots and blocks were those of a public server, also after a restart and a SIGKILL. `newPayload` took 21 ms at the median, and up to 485 ms while something else read much from the same disk. The cause isn't proven. The first hash is that of eth-rattle 0.3.0, all six fork identifiers are Geth's, and the file is that of Geth 1.17.12 in all 335 accounts. The code after that, in which other nodes have a process of their own, got there in 44 minutes, after a fault that this network had shown was corrected. It then followed the head for 4 hours, until a power cut, and lost no block by that. A later build went on with the folder and was at the head for 7 hours and 53 minutes, until its time was over: 96 hashes, 400 accounts and 78 slots were the public server's. `newPayload` took 16 ms at the median and 156 ms at most while the machine was quiet, and 23 and 674 ms beside other work. [More](NET.md#hoodi) |
| Speed of such a sync, without a network in between (`apps/syncspeed`) | 90 million accounts and slots in 278 to 358 seconds with 14 tasks, also with only 6 GB of memory. The client's own memory doesn't grow with the state. [More](NET.md#how-fast-a-large-state-comes) |
| Finding each other, beside Geth 1.17.12 (`tools/discovery.sh`) | Three or four clients that know only one record are all connected with all in 24 of 24 ways, with discovery v4, v5 and both, over IPv4 and IPv6, after 0.5 to 6.6 seconds |
| go-ethereum's own tests of devp2p, on a chain that begins with Osaka (`tools/devp2p.sh`) | With both kinds of discovery at one port, v4: 15 passed, v5: 10 passed. `eth`: 25 passed, 1 failed, which passes alone and [has a reason](NET.md#go-ethereums-own-tests). `snap/1`: 3 passed, 2 not possible because they have values of another chain in them; Geth 1.17.12 and eth-rattle 0.3.0 give the same answers there. `snap/2`: 3 passed. The last three also on a chain that begins with Amsterdam |
| Lists of accesses (`eth/71`, EIP-8159) | Asks for them with old blocks, and gives them. After four of the runs above, the Engine API gave 14,631 lists, and all were Geth's |
| Beside Geth 1.17 behind Lighthouse 9 on a private network (`tools/network.py`) | Comes back to the head from an empty folder in about 30 seconds, 101 blocks, with Geth as its only peer. 137 blocks compared afterwards: no difference |
| Tests of the packages `keys`, `wire`, `net`, `curve`, `peers`, `past`, `snap` and `seek` | 235 passed, 0 failed, 0 skipped. With vectors of EIP-8, EIP-2481, EIP-778, FIPS 197, NIST and go-ethereum |
| Hostile nodes | Tests for bad starts, floods, silence, false answers and random changes. All limits are in one file |
| Secrets | libsecp256k1 does the work with the key. AES has no branches or places that depend on secrets in its source, nor [in the machine code of one build](NET.md#the-machine-code-of-aes). Nobody has measured times |

### Next

1. Days at the head of a public network, to see whether memory stays where it is
2. Only a part of the columns of blobs, once a public network has shown what it would bring. [Why not now](NET.md#blobs-in-cells-eth72)

### Not tested

- Public networks other than Hoodi, or many simultaneous connections to clients other than Geth. The [Hoodi restart](TESTS.md#hoodi) included peers running Nethermind, Reth, Erigon and Nimbus
- A state larger than 90 million values. Mainnet has 2.1 billion
- As many old blocks as the main network's window has, a million, and blocks from before Cancun
- IPv6 beyond one machine, speed, and long runs
