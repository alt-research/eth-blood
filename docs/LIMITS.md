# Limits

What others may cost this client, for everything that it takes from outside. `-` in the last column means that the others have nothing of the kind, or that nobody looked. The others are Geth 1.16.7, Reth 1.9.3 and eth-rattle, read in December 2026.

What one answer or one block costs in time is in [RPC.md](RPC.md), [NET.md](NET.md) and [DESIGN.md](DESIGN.md#what-a-hostile-block-can-do).

## Connections of other nodes

All in [`pkg/net/limits.blood`](../pkg/net/limits.blood), if no other file is named.

| What | Limit | The others |
|---|---|---|
| Connections, and those that this node opens | 50, 25 | Geth 50, 16. Reth 130, 100. eth-rattle 50, 25 |
| Connections that haven't said who they are | 32, for 10 s | Geth 50, for 5 s at each step. Reth 10 s |
| Connections with one network: 256 addresses, or a /32 of IPv6 | 10 | - |
| Calls from one address, or a /64 of IPv6 | One in 30 s | Geth and Reth the same |
| Packet of the handshake (`pkg/wire/link.blood`) | 2 KiB | Geth 2 KiB |
| Message before both have said that they are on the same chain (`pkg/wire/link.blood`) | 2 KiB | Geth 2 KiB for Hello |
| Message that comes unasked, unpacked | 1 MiB | 10 MiB |
| Message while a question waits, and for 60 s after that | 10 MiB | 10 MiB |
| Unasked bytes of one node | 16 MiB at once, 2 MiB a second. A message counts 1 KiB more, a hash 128 bytes more | - |
| A question, unpacked | 128 KiB | 10 MiB |
| Questions of one node that wait | 16, or 256 KiB, and nobody reads from it after that | Geth and Reth work on one after the other |
| Transactions of one node that the pool looks at | 4 groups, or 1 MiB | - |
| Bytes that a node doesn't take | No new answer above 1 MiB, and the end after 20 s | Geth 20 s for a write |
| Silence | 60 s | Geth 30 s |
| Hashes in one announcement, things in one question (`pkg/wire/eth.blood`) | 4,096, 1,024 | Geth 4,096, 1,024 |
| Entries of any list of `eth` (`pkg/wire/eth.blood`) | 65,536 | - |
| Transactions in a body | The gas of its block / 12,000 | - |
| Entries of an answer of `snap`, nodes in a proof, bytes of a node and of a code (`pkg/wire/snap.blood`) | 131,072, 130, 1,024, 1 MiB | - |
| Answer that this node gives | Ends at 2 MiB, never above 10 MiB | 2 MiB |
| Transactions that this node wants, and those of one node | 16,384, 4,096 | Geth 4,096 of one node |
| Transactions that can't be right | 3, then the connection ends | - |
| Transactions that the pool refused | If they are over a quarter of 128, a pause of 5 s | Geth 0.2 s, eth-rattle 0.2 s |
| Headers on the way to a wanted block, and bodies that wait | 100,000, 64 MiB | - |
| Payloads without their parents (`pkg/peers/desk.blood`) | 64, 64 MiB | - |
| Nodes that this one could call | 1,000 | - |

A frame can't nest: every message has a fixed form, and `pkg/wire` reads it with RLP that has to be the shortest one. A list in the wrong place ends the connection. The length that snappy names is compared with the limit before any memory is taken, and what comes out has to have just that length.

## Discovery

| What | v4 (`pkg/net/table.blood`) | v5 (`vendor/discv5`) | The others, v4 |
|---|---|---|---|
| Packet | 1,280 bytes | 63 to 1,280 bytes | 1,280 |
| Packets of one address, or a /64 of IPv6 | 64 a second | 100 at once, then 50 a second | Reth 60 a minute |
| Packets of all | 2,000 a second | From addresses beyond the 8,192 that are watched: 500 at once, then 500 a second | - |
| Answer to a stranger | A pong, no longer than the ping. Nodes only after he has answered from there within 12 hours | A challenge of 63 bytes | Geth and Reth 24 hours |
| Nodes in a bucket, and of one network in all buckets | 16, 10 | 16 and 10 more that wait, 10 | Geth 16, 10 |
| Nodes that haven't answered yet | 500, of which strangers named 250 | 200 in a search | - |
| Sessions and open challenges | - | 1,000 and 1,024, the latter for 3 s | - |

## Engine API and JSON-RPC

| What | Public port | Engine's port | Where | The others |
|---|---:|---:|---|---|
| Connections | 128 | 32 | `pkg/rpc_server/server.blood` | - |
| Head of a request | 8 KiB, 32 lines | the same | Blood's `http` | Geth 1 MB |
| Body | 5 MiB | 128 MiB | `pkg/rpc/dispatch.blood` | Geth 5 and 128 MiB, eth-rattle 4 and 256 MB |
| Body in chunks, with their frames | 10 MiB | 256 MiB | `pkg/rpc_server/server.blood` | - |
| Values in the JSON | 250,000 | 1,000,000 | `pkg/rpc/dispatch.blood` | eth-rattle 200,000 at the public port |
| Depth of the JSON | 16 | 16 | `pkg/rpc/params.blood` | - |
| Requests in a batch | 100 | 100 | `pkg/rpc/dispatch.blood` | Geth 1,000 |
| Answers of a batch | 128 MiB | 256 MiB | `pkg/rpc/dispatch.blood` | Geth 25 MB, eth-rattle 128 MiB |
| Time for the head and the body, and between two pieces | 60 s, 10 s | the same | `pkg/rpc_server/server.blood` | Geth 30 s |
| Time to take the answer | 30 s. For more than 1 MiB 120 s, and 30 s without a byte | 30 s | `pkg/rpc_server/server.blood`, `texts.blood` | Geth 30 s |
| Bytes of all answers longer than 64 KiB, until they are sent | 512 MiB | - | `pkg/rpc/caller.blood` | eth-rattle 1 GiB |
| Time for the work | 20 s | None: a block runs to its end | `pkg/rpc_server/waits.blood` | Geth 5 s for a call |
| Long work at once | Half of the processors, at most 8. Proofs of older states 2 | 2 | `pkg/rpc_server/server.blood`, `pkg/rpc/caller.blood` | Reth 25 proofs |
| Rest of a long request while blocks are at work | 2 s in all | - | `pkg/rpc/caller.blood` | - |
| Age of a token, either way | - | 60 s | `pkg/rpc_server/token.blood` | 60 s |

The token has to be HS256, and its signature is compared in constant time. The path, the method, `Host`, the type and the token are looked at before the body is read.

| What one request may ask for | Limit | Where | The others |
|---|---|---|---|
| Gas of a call | 50 million | `pkg/rpc/run.blood` | 50 million |
| Gas of an estimate | 16,777,216, the most that a transaction can have | `pkg/rpc/run.blood` | - |
| Opcodes that are watched, for a trace, an access list or `eth_simulateV1` | 20 million | `pkg/rpc/traces.blood` | - |
| Opcodes that run again to say why a call failed | 50,000 | `pkg/live/ground.blood` | - |
| Rounds for an access list | 32 | `pkg/rpc/access.blood` | - |
| Entries of access lists in a call, and changes of the state | 10,000, 10,000 | `pkg/rpc/call.blood`, `over.blood` | - |
| `eth_getLogs`: blocks, bytes if it is for more than one block, topics, values of each | 20,000, 32 MiB, 4, 1,000 | `pkg/rpc/logs.blood` | Geth 1,000 values. Reth 100,000 blocks and 20,000 logs. eth-rattle 10,000 logs |
| `eth_feeHistory`: blocks, percentiles | 1,024, 100 | `pkg/rpc/fees.blood` | Geth the same |
| Slots of a proof | 1,024 | `pkg/rpc/eth.blood` | - |
| `eth_simulateV1`: blocks, calls in one, calls in all, bytes of transfers | 256, 5,000, 10,000, 64 MiB | `pkg/rpc/simulate.blood`, `pkg/live/simulate.blood` | 256 blocks |
| A trace: bytes in memory, bytes of the answer | 64 MiB, 128 MiB | `pkg/rpc/traces.blood` | - |
| Bodies and blobs for the consensus client | 1,024, 128 | `pkg/rpc/engine.blood` | Geth the same |
| Blocks before the head whose states are there | 128 | `pkg/store/views.blood` | Geth 128 |

## Blocks

| What | Limit | Where |
|---|---|---|
| Entries of any list in a payload | 1,000,000 | `pkg/rpc/payload.blood` |
| Bytes of a block | 8,388,608 (EIP-7934) | `vendor/evm`, `pkg/chain/build.blood` |
| Invalid blocks that are remembered | 256 | `pkg/live/node.blood` |
| Payloads that are being built | 16 | `pkg/rpc/desk.blood` |
| Signers that are kept | 65,536, which take 8 MiB. Those of a transaction and its authorizations get in when the pool takes it, or when it comes in a block from the consensus client or goes into one that is made here. What the pool refuses doesn't get in, and neither does what a contract asks. A new one takes the place of the older one of two | `pkg/senders/table.blood` |
| Work ahead of the block | A quarter of its time, and three times its gas | `pkg/chain/ahead.blood` |

Until the hash of a payload has been compared, only its own bytes are used: they are read, written as a block and hashed. The rest begins after that: the parent is looked for, the header is checked, then the transactions, and only then something runs. A wrong hash is `INVALID` and isn't remembered, since the hash that was named could be a good block's.

## The pool

All in [`pkg/live/pool.blood`](../pkg/live/pool.blood).

| What | Limit | The others |
|---|---|---|
| Transactions that wait | 4,096 places of 32 KiB, so 128 MiB. One takes as many as it needs | Geth 5,120 that can run and 1,024 that can't. Reth 10,000 and 20 MB for each kind. eth-rattle 4,096 and 128 MiB |
| Bytes of one, without its blobs | 128 KiB | The same |
| Transactions of one account | As many as there is room for. From the 65th on they only take room that nobody needs | Geth 16 and 64. Reth 16. eth-rattle 64 |
| Transactions of an account with code, or that is about to get some (EIP-7702) | 1 | The same |
| What all of an account may cost | What it has | Geth and eth-rattle the same |
| Raise to replace one | A tenth, or twice with blobs | The same |
| Blobs that wait, and those of a block that are kept | 128, 128 | Geth 2.5 GB on the disk. eth-rattle 1,024 |
| Blobs of one account, of one transaction | 32 as for the 65th transaction above, 6 | Geth 16 transactions |

When the pool is full, the worst goes first. In this order:

1. Those that no block could have now: one before them is missing, or their sender has too little
2. Those that have 64 or more of the same account before them
3. Those that offer less than the next block wants, the lowest offer first
4. All others, the lowest tip first

So one that could run now always beats one with a gap before it, and a better one always finds a place. Whoever wants to keep others out has to pay more than they do.

Cheap checks come first: form, length, fees, nonce and balance. Signatures of delegations and proofs of blobs are looked at only if the transaction would find room.

## Files

A cut or changed file ends in a clear error or an older head, never in a wrong answer. [TESTS.md](TESTS.md#power-cuts-and-files-that-dont-belong-together) says how that was tried.

## Which of these a test holds

On 29 December 2026 each limit was taken away, one at a time, and the tests of its package ran. If none of them fails, nobody would notice that the limit is gone.

| Package | Noticed | Not noticed |
|---|---|---|
| `pkg/net` | Starting connections, those of one network, calls of one address, all times but two, unasked bytes and what counts more, a question's length, questions and transactions that wait in bytes, the number of these questions, transactions that are wanted, wrong and refused ones, known nodes | All 50 connections, questions to one node, transactions wanted of one node, remembered hashes, sources, the number of groups for the pool, what waits to be told or sent, 10 MiB for an answer and the 60 s for late ones, calls at once, callers, steps and bodies on the way |
| `pkg/wire` | The handshake, the first message, announced hashes, wanted things | Entries of a list, parts, proofs and nodes of `snap`, records, packets of discovery |
| `pkg/peers`, `pkg/seek` | Payloads that wait, nodes that a user names | The bytes of those payloads, blocks and bytes for others, invalid blocks, transactions in line and those seen before, older headers, misses, pings and nodes that were asked |
| `pkg/live` | Everything of the pool, blobs of one transaction, the blocks in front | Invalid blocks, bytes of transfers |
| `pkg/rpc` | Batches, values, depth, rounds, accesses, changes, blocks and bytes of logs, their topics and values, fee history, slots of a proof, `eth_simulateV1`, bodies, blobs, orders | The size of a body and of an answer, gas of calls and estimates, blobs of a call, bytes of traces, entries of a payload |
| `pkg/rpc_server` | The age of a token, long work | 20 s for the work, which its test sets to less |

"Not noticed" means that the limit is only in the code, and was read there. Some of them were tried on a running client all the same, on this machine only:

- `tools/drive.py` has the body and the head of a request, chunks, tokens, connections, calls and estimates with 50 million gas, batches, and callers that leave.
- Slow senders: 128 connections that each promise 5 MiB and send nothing cost 13 MiB, and a new caller got in after 11 s. 127 bodies that never end cost 654 MiB, which are free again after 60 s.
- JSON full of tiny values: 5 MiB from each of four callers cost 44 MiB, and 128 MiB at the engine's port 195 MiB and 0.35 s.
- A message of 4,096 known hashes costs 1.2 to 4 ms while 16,384 are wanted, and a body with 5 million items 15 ms and the connection.
- A pool that one account has filled with transactions behind a gap: all of 400 good ones got in.
