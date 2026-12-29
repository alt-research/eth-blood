# Amsterdam

The fork starts on the main network on 26 January 2027 at 14:40:23 UTC. This client checks its blocks, builds them, and serves the Engine API for them. All official tests for the fork pass: 71,135 of `tests@v21.0.3`, with none left out ([TESTS.md](TESTS.md#results)). What is missing stands [at the end](#what-is-missing).

These rules follow the [execution-specs](https://github.com/ethereum/execution-specs/tree/391d8a05d5cb182542ac7e7330c858b6ee03f990/src/ethereum/forks/amsterdam) at `tests@v21.0.3` (commit 391d8a05), whose tests are the newest official ones for this fork, and for the Engine API [execution-apis](https://github.com/ethereum/execution-apis/blob/074c220c6a19b89f5c75642c23a44e036c35a60c/src/engine/amsterdam.md) (commit 074c220c). [EIP-7773](https://eips.ethereum.org/EIPS/eip-7773) lists what belongs to the fork.

## What changes

| EIP | What it changes | Where it is |
|---|---|---|
| [2780](https://eips.ethereum.org/EIPS/eip-2780) | A transaction pays for what it does, no longer a flat 21,000: 12,000, then 3,000 for an account that isn't warm yet, 6,000 for value, 12,000 for a creation. What depends on the state is paid after the start, where running out no longer makes the transaction invalid | `base_costs` in `vendor/evm/tx.blood` |
| [7708](https://eips.ethereum.org/EIPS/eip-7708) | Each transfer of ether leaves a log, from the address `0xff…fe` | `vendor/evm/calls.blood` |
| [7778](https://eips.ethereum.org/EIPS/eip-7778) | What a sender gets back no longer makes room in the block | `Run.put` in `pkg/chain/execute.blood` |
| [7843](https://eips.ethereum.org/EIPS/eip-7843) | The slot is in the header and in the payload, and `SLOTNUM` (0x4b) gives it | `evm.Header.slot`, `evm.Env.slot` |
| [7928](https://eips.ethereum.org/EIPS/eip-7928) | The header has the hash of a list with all accounts and slots that the block looks at, and what they hold after each part that changed them | made in `vendor/evm/access_list.blood`, compared in `compare` in `pkg/chain/execute.blood`, read in `pkg/access_list` |
| [7954](https://eips.ethereum.org/EIPS/eip-7954) | Code may have 65,536 bytes, and the code that creates it twice as many | `vendor/evm`; for waiting transactions `pkg/live/arrived.blood` |
| [7976](https://eips.ethereum.org/EIPS/eip-7976) | The least that a transaction pays is 64 gas for each byte of its input, zero or not | `base_costs` |
| [7981](https://eips.ethereum.org/EIPS/eip-7981) | The same for each byte of its access list, on top of the list's price | `base_costs` |
| [7997](https://eips.ethereum.org/EIPS/eip-7997) | A contract that creates others is at `0x4e59…956c` on every network. Clients must not check that | nowhere |
| [8024](https://eips.ethereum.org/EIPS/eip-8024) | `DUPN`, `SWAPN` and `EXCHANGE` | `vendor/evm/run.blood` |
| [8037](https://eips.ethereum.org/EIPS/eip-8037) | New state has a gas of its own, 1,530 for each byte. A block counts the two kinds apart, and the larger one is its gas | in a run `vendor/evm`, in the block `Run.put` and `evm.Used.block_gas` |
| [8038](https://eips.ethereum.org/EIPS/eip-8038) | New prices for reading and writing state | `vendor/evm/gas.blood` |
| [8246](https://eips.ethereum.org/EIPS/eip-8246) | `SELFDESTRUCT` burns no ether any more | `vendor/evm` |
| [8282](https://eips.ethereum.org/EIPS/eip-8282) | Two more kinds of requests, for builders, from two more contracts | `Run.end` in `pkg/chain/execute.blood` |

The fork is a field of `evm.Schedule`, beside the numbers for blobs. Whoever knows the time of a block has both at once, and there is no other switch. `pkg/chain` runs the blocks of both forks with the same code.

## How a block is checked

1. The header against its parent. It has 23 fields from the fork on, and 21 before. The first block of the fork takes the blob gas of its parent, which is of BPO2, like any other.
2. The two calls of the protocol before the first transaction. For the list they are part 0.
3. The transactions, in order. Part 1 is the first one. Each has two sums of gas. The first one of the block is what its transactions have used before anything is given back, the second one is their gas for state. A transaction needs room in both, and the header has to have the larger one. The receipts have a third sum, what the senders have paid.
4. Withdrawals and the four contracts for requests. All of that is one part more. If one of the contracts isn't there, or its call fails, the block is invalid.
5. The list, made from what the run has looked at. First its length is compared, one account or slot for each 2,000 gas of the block's limit at most, then its hash. After that come the sums of gas, the roots, the bloom and the requests, and last the state root.

The list that comes with a payload is only hashed, since that hash belongs to the block's. So it says nothing that anybody believes: the block is valid only if the run gives the same bytes. A list that is wrong makes the block `INVALID`, and the answer names the parent as the last valid block. For bytes that are no list at all the specification wants `INVALID` without a hash, also while the parent is unknown. So if a block isn't valid, `access_list.has_form` looks at its list. For this, a list with the right parts in a wrong order is a list, as in Geth. eth-rattle names no hash for it, which the specification's words allow as well. `ethtest` does read each list of the official tests with `pkg/access_list`, and writes it again.

**What counts as looked at.** An instruction has to have paid for it first. What a frame has looked at stays in the list if the frame fails. What the client reads for itself, or ahead of the payment, doesn't count. The EVM keeps that apart from what it has loaded, by `World.touch`, and so must everything that runs a part of a block by itself.

**The state is read ahead by the list, and the transactions run ahead by it.** Several tasks read all accounts, slots and codes that the list names while the block runs, and make the tries of the slots that it changes. Others run its transactions, each with the state that the list says it will find ([DESIGN.md](DESIGN.md#by-the-list-of-accesses)). They leave what they have looked at together with their writes, and the block takes both, in order. None of them believes the list: a run is taken only if the block itself has the same values at that place.

## Building blocks

The consensus client says for which slot, and to which gas limit the block should go (`targetGasLimit`). The builder takes transactions while either sum of gas has room for 12,000 more.

Withdrawals and the calls of the protocol look at accounts and slots, too, but pay nothing for it. So a block with hardly any gas could get a list that is longer than allowed, although each transaction in it fits. Then the builder starts again with half as many transactions, down to none. If the withdrawals alone are too many, no valid block exists, and it says so. With a gas limit of 60 million the list may have 30,000 entries, so on a real network this can't happen.

## What a store keeps

The headers with 23 fields, blocks and receipts are kept like those of Osaka. A network may begin with a block of Amsterdam. A node may be stopped before the fork and started after it, and heads may go back and forth over it: `tools/drive.py ETHBLOOD amsterdam` does all of that with the real program.

## How others do it

Read in December 2026: Geth 1.17.12, Reth 2.12.1, Nethermind at 8b187c8 and eth-rattle. Only ideas come from there, no code.

| | Geth | Reth | Nethermind | eth-rattle | here |
|---|---|---|---|---|---|
| Rules of a list | after decoding, in a second pass | after decoding | in the decoder and in a pass that makes no objects | while decoding, order at the end | none needed for a verdict. The decoder checks all while it reads |
| Building it | tables by address, sorted at the end | in the state's journal, from parts in order | a slice for each transaction, merged in order | ordered trees | notes of each part, sorted once |
| Transactions at the same time | yes, each on its own state with the list laid over the parent's | yes, a pool of workers. Their results are taken in order | yes, a bounded pool of processors | yes, by a plan made from the list | yes, each on what the list says. The block takes their results in order, if they still fit |
| State root | beside the run, from the list | beside the run, from the list | beside the run, from the list | the nodes for it are read ahead, by the list | after the run |
| Checking the list | built again, hashes compared | built again, hashes compared | transaction by transaction, stops at the first difference | part by part, stops at the first difference | built again, hashes compared |
| Two kinds of gas | a pair that is passed along with each call | in its EVM | a policy as a type parameter | a meter with both | a second counter in each frame |

Three things that follow from it for us:

1. **Everybody runs by the list, and then checks it.** If each part starts with what the list says, and leaves what the list says, then the list is right by induction, from the first part on. So all parts can run at once.
2. **Reth runs nothing twice.** A transaction that looks at something the list doesn't name makes the block invalid at that place. That is right as long as what is missing was really looked at by the rules.
3. **Nobody trusts the list for a verdict.** All of them compare it with what the run has done, also when the root is right.

## All transactions by the list

If each transaction starts with what the list says, and leaves what the list says, all of them can run at once. `access_list.decode` reads such lists, with all rules that the list alone can show: one way to write each number, rising order of accounts, slots and parts, no slot both changed and only read, no changed slot without a change, parts that the block has, the size of codes, and the limit of entries. It stops at the first fault. It takes 1.5 ms for a list of 2 MB with 30,000 slots on a laptop, and 53 ms for the worst one, 2.5 million changes of three bytes each in 7.4 MB. Neither the rules nor `decode` limit how many changes a slot has beyond one for each part. So a list with more than a byte for each 20 gas of the block isn't read at all. No block can pay for so many bytes.

One rule makes this safe: **the list of a payload is only a claim until the block has run.** It may decide what is loaded early, and with what somebody begins. It never decides what counts as read, or as empty:

- What the list names and the database lacks is loaded as "isn't there" by asking the database, never because the list has nothing about it.
- What a run asks for and the list doesn't name is read when the EVM asks for it, as today, and the block goes on, and the comparison at the end refuses the block. After 64 such things nobody goes by the list anymore.
- The list that is compared at the end comes from what the EVM has noted, not from what was loaded.
- The limit of one item for 2,000 gas is checked before anything is loaded. So a list can't make the client read more than about 30,000 things for a block with 60 million gas.
- Codes: a list can name many more accounts with long codes than the block can run. So they are read ahead only up to half a byte for each gas of the block, and beyond that only as many as the block itself has asked for. Those that run ahead have the first of these limits together.

## What is missing

- **Lists of blocks that weren't run here.** EIP-7928 says that the client MUST keep the lists for at least 14,299 epochs, about 64 days, and give them to the consensus client (`engine_getPayloadBodiesByHashV2`). The store keeps the list of each block that was run here as long as the block, with the bytes that the header's hash covers (`store.accesses_of`, [DESIGN.md](DESIGN.md#old-blocks)). Blocks from before the start of a sync with a state come with them from nodes that speak eth/71, and without them from others. Then the answer has null in their place. That isn't harmless: Lighthouse 9.0.0 and Lodestar 2.1.1 delete the payloads of final blocks and get them back with this call when another node or their own API wants them. While the store kept no lists, Lighthouse behind Geth and behind eth-rattle gave back all 28 payloads of the first final epoch after the fork, and behind ethblood none: `PayloadBodyMissingBlockAccessList`. No official test shows this. Since then it gets all of them, and so does Lodestar ([RPC.md](RPC.md#over-the-fork-to-amsterdam)).
- **The root while the block still runs.** The list has all changes of a block, so the tries could be done before the last transaction is. Only those of the slots are made ahead now. Then what the block has written itself would have to be compared with the list first.
- **`snap/2`** with lists between nodes ([NET.md](NET.md)).
