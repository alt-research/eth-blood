# Amsterdam

The fork starts on the main network on 26 January 2027 at 14:40:23 UTC, and this client can't check its blocks yet. What lies outside the EVM is here and tested. The rest needs the EVM, which doesn't know the new prices and instructions. Until it does, no block of Amsterdam is ever called valid.

These rules follow the [execution-specs](https://github.com/ethereum/execution-specs/tree/391d8a05d5cb182542ac7e7330c858b6ee03f990/src/ethereum/forks/amsterdam) at `tests@v21.0.3` (commit 391d8a05), whose tests are the newest official ones for this fork, and for the Engine API [execution-apis](https://github.com/ethereum/execution-apis/blob/074c220c6a19b89f5c75642c23a44e036c35a60c/src/engine/amsterdam.md) (commit 074c220c). [EIP-7773](https://eips.ethereum.org/EIPS/eip-7773) lists what belongs to the fork.

## What changes

| EIP | What it changes | Where it belongs | State |
|---|---|---|---|
| [2780](https://eips.ethereum.org/EIPS/eip-2780) | A transaction pays for what it does, no longer a flat 21,000: 12,000, then 3,000 for an account that isn't warm yet, 6,000 for value, 12,000 for a creation. What depends on the state is paid after the start, where running out no longer makes the transaction invalid | `costs` in `pkg/amsterdam/gas.blood`; what is paid after the start: `vendor/evm` | First part done |
| [7708](https://eips.ethereum.org/EIPS/eip-7708) | Each transfer of ether leaves a log, from the address `0xff…fe` | `vendor/evm` | Missing |
| [7778](https://eips.ethereum.org/EIPS/eip-7778) | What a sender gets back no longer makes room in the block | `settle` in `pkg/amsterdam/gas.blood` | Done, but nothing uses it yet |
| [7843](https://eips.ethereum.org/EIPS/eip-7843) | The slot is in the header and in the payload, and `SLOTNUM` (0x4b) gives it | header: `pkg/amsterdam/block.blood`; instruction: `vendor/evm` | Header done |
| [7928](https://eips.ethereum.org/EIPS/eip-7928) | The header has the hash of a list with all accounts and slots that the block looks at, and what they hold after each part that changed them | `pkg/access_list`; what was looked at: `vendor/evm`; keeping the lists: `pkg/store` | List done |
| [7954](https://eips.ethereum.org/EIPS/eip-7954) | Code may have 65,536 bytes, and the code that creates it twice as many | `MOST_CODE` and `MOST_FIRST_CODE`; in creations by contracts: `vendor/evm` | For transactions and lists done |
| [7976](https://eips.ethereum.org/EIPS/eip-7976) | The least that a transaction pays is 64 gas for each byte of its input, zero or not | `costs` | Done |
| [7981](https://eips.ethereum.org/EIPS/eip-7981) | The same for each byte of its access list, on top of the list's price | `costs` | Done |
| [7997](https://eips.ethereum.org/EIPS/eip-7997) | A contract that creates others is at `0x4e59…956c` on every network. Clients must not check that | nowhere | Nothing to do |
| [8024](https://eips.ethereum.org/EIPS/eip-8024) | `DUPN`, `SWAPN` and `EXCHANGE` | `vendor/evm` | Missing |
| [8037](https://eips.ethereum.org/EIPS/eip-8037) | New state has a gas of its own, 1,530 for each byte. A block counts the two kinds apart, and the larger one is its gas | in the block: `Used` and `grant` in `pkg/amsterdam/gas.blood`; in a run: `vendor/evm` | In the block done |
| [8038](https://eips.ethereum.org/EIPS/eip-8038) | New prices for reading and writing state | access lists and authorizations: `costs`; instructions: `vendor/evm` | First part done |
| [8246](https://eips.ethereum.org/EIPS/eip-8246) | `SELFDESTRUCT` burns no ether any more | `vendor/evm` | Missing |
| [8282](https://eips.ethereum.org/EIPS/eip-8282) | Two more kinds of requests, for builders, from two more contracts | `queues` in `pkg/amsterdam/system.blood`; the calls: `pkg/chain` and `vendor/evm` | Addresses, order and gas done |

## What is here

- **`pkg/access_list`** reads and writes the list, finds its hash, builds it from notes of what the block's parts have looked at, and says where two lists differ first.
- **`pkg/amsterdam`** has the rules that hold without a run: header with 23 fields, block, transactions, gas of the block, contracts for requests, and the state that a list leads to.
- **`apps/ethtest --through parts`** runs the official tests against these two. [TESTS.md](TESTS.md) says what it can't tell.
- **`pkg/rpc`** has the methods of the Engine API for this fork, and refuses with `pkg/amsterdam` what is certainly wrong. [RPC.md](RPC.md) says what they answer.

Everything else in the client is as before. It imports, builds and keeps no block of Amsterdam, and it can't begin with one.

### The list

`decode` checks everything that the list alone can show, while it reads: one way to write each number, rising order of accounts, slots and parts, no slot both changed and only read, no changed slot without a change, parts that the block has, the size of codes, and one item for each 2,000 gas of the block at most. It stops at the first fault. What comes out has only one encoding, so equal lists and equal hashes are the same thing.

`Notes` is what a run has to deliver: for each part of the block the accounts and slots that it has looked at, with what they held before and after it. Notes may come in any order, so threads can each make their own. `Notes.list` sorts them. There is no table by hash that chosen addresses could slow down.

`encode` writes from the end to the start. So each list's length is known when its head is written, and nothing is copied from buffer to buffer.

What the largest lists cost, on one thread of an Apple laptop, built with `--lto full`, the best of five:

| List | Size | Read and checked | Written | Hashed |
|---|---:|---:|---:|---:|
| 700 accounts with four slots each | 165 KB | 0.2 ms | 0.2 ms | 0.3 ms |
| 30,000 accounts, all that a block with 60 million gas may name | 791 KB | 0.6 ms | 1.1 ms | 1.3 ms |
| 30,000 slots, each changed once | 2.0 MB | 1.5 ms | 2.0 ms | 3.4 ms |
| 128 codes of 64 KB | 8.0 MB | 0.2 ms | 5.2 ms | 14 ms |
| 2.5 million changes of three bytes each, the worst case for the size | 7.4 MB | 53 ms | 11 ms | 13 ms |

The time grows with the size, and with nothing else: 7 ns for a byte at most. In memory the shortest changes take 13 times as much as in the list, and up to twice that while the list grows. Neither the rules nor `decode` limit how many changes a slot has beyond one for each part of the block. So whoever takes lists from strangers has to limit their size first. A payload can't be larger than the server's largest request, which is 128 MiB of text ([RPC.md](RPC.md)).

Building a list from 30,000 notes of slots and as many of accounts, about what 60 million gas can pay for, takes 4.6 ms.

### What can be refused without a run

- a header that doesn't fit its parent, or with other than 23 fields
- transactions, withdrawals or blob gas that aren't those of the header
- a list that breaks one of its rules, or has another hash than the header says
- a transaction that is wrong by itself, or that costs more to start than it has gas for
- a transaction for which the block has no room left even if those before it used the least they can
- a transaction whose sender has another nonce, too little ether or a code of its own, by the list. If the list is right, the transaction is invalid, and if it isn't, the block is
- a state root that isn't the one that the list leads to, if the parent's state is there. Then one of the two is wrong, so the block is.

`certain_problem` and `read_accesses` do that, but for the last one, which the caller does with `changes`. It can't be said without a run that a block is valid. A list that leads to the right root shows only that whoever made the header also made the list.

## How others do it

Read in December 2026: Geth 1.17.12, Reth 2.12.1, Nethermind at 8b187c8 and eth-rattle. Only ideas come from there, no code.

| | Geth | Reth | Nethermind | eth-rattle | here |
|---|---|---|---|---|---|
| Rules of a list | after decoding, in a second pass | after decoding | in the decoder and in a pass that makes no objects | while decoding, order at the end | while decoding, all at once |
| Building it | tables by address, sorted at the end | in the state's journal, from parts in order | a slice for each transaction, merged in order | ordered trees | notes, sorted once |
| Transactions at the same time | yes, each on its own state with the list laid over the parent's | yes, a pool of workers. Their results are taken in order | yes, a bounded pool of processors | yes, by a plan made from the list | no |
| State root | beside the run, from the list | beside the run, from the list | beside the run, from the list | the nodes for it are read ahead, by the list | after the run |
| Checking the list | built again, hashes compared | built again, hashes compared | transaction by transaction, stops at the first difference | part by part, stops at the first difference | – |
| Two kinds of gas | a pair that is passed along with each call | in its EVM | a policy as a type parameter | a meter with both | in the block only |

Three things that follow from it for us:

1. **Everybody runs by the list, and then checks it.** If each part starts with what the list says, and leaves what the list says, then the list is right by induction, from the first part on. So all parts can run at once.
2. **Reth runs nothing twice.** A transaction that looks at something the list doesn't name makes the block invalid at that place. That is right as long as what is missing was really looked at by the rules.
3. **Nobody trusts the list for a verdict.** All of them compare it with what the run has done, also when the root is right.

## For the import: load all state by the list

Before Amsterdam, the import doesn't know what a transaction will look at. It runs until something is missing, loads that, and runs again: about 1,060 runs for a real block ([STATUS.md](STATUS.md)). With all state known beforehand the same blocks took a sixth of the time.

A list names all of it. So `pkg/chain` can load every account and slot in the list at once, sorted by key and by several threads, and then run each transaction once. The lists of the official tests, and all rules for them, are in place for that.

One rule makes this safe: **the list of a payload is only a claim until the block has run.** It may decide what is loaded early. It never decides what counts as read, or as empty:

- What the list names and the database lacks is loaded as "isn't there" by asking the database, never because the list has nothing about it.
- What a run asks for and the list doesn't name stays "not loaded", as today. Then the import loads it and goes on, and the comparison at the end refuses the block. Or it refuses at once, but only if the EVM can tell what it has looked at by the rules from what it has only prepared.
- The list that is compared at the end comes from what the EVM has noted, not from what was loaded.
- The limit of one item for 2,000 gas is checked before anything is loaded. So a list can't make the client read more than about 30,000 things for a block with 60 million gas.
- Codes: a list can name many more accounts with long codes than the block can run. Their codes should be loaded when they are first needed, or up to a limit.

## What the EVM has to give

1. All prices of the fork, and gas for state apart from the rest, with what a failed call gives back of it.
2. `SLOTNUM`, `DUPN`, `SWAPN`, `EXCHANGE`, the larger codes, logs for transfers, and `SELFDESTRUCT` without burning.
3. For each part of the block the accounts and slots that it has looked at by the rules, with what was there before and after: `access_list.Notes`. What was only looked up ahead of its payment doesn't belong there. EIP-7928 says when an account counts, for instance not if the gas ran out before the access.
4. The header with 23 fields. `amsterdam.Header` wraps the one of `vendor/evm` today, so if that gets the fields itself, the wrapper goes.
5. What a transaction has used of each gas, before anything is given back, so that `settle` can count it.

## What the store has to keep

Other nodes and the consensus client may ask for the lists of the last 14,299 epochs, about 64 days (`engine_getPayloadBodiesByHashV2`). So `pkg/store` needs the bytes of each block's list beside the block. It is needed again after a restart, and is never made anew. `rpc.Chain` then gets a function for it, `access_list(hash)`: the bytes that the header's hash is about, or nothing if the block isn't here or its list was given up.

The store and `pkg/chain` read headers with 21 fields only, so a node can't begin with a block of Amsterdam, and couldn't open a store that has one.
