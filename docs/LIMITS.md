# Limits

What others may cost this client, for everything that it takes from outside. `-` in the last column means that the others have nothing of the kind, or that nobody looked. The others are Geth 1.16.7, Reth 1.9.3 and eth-rattle, read in December 2026.

What one answer or one block costs in time is in [RPC.md](RPC.md), [NET.md](NET.md) and [DESIGN.md](DESIGN.md#what-a-hostile-block-can-do).
Which keys others can choose, and what that does to each table, is in [DESIGN.md](DESIGN.md#keys-that-others-choose).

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
| While a state is fetched: what waits in memory or is on its way, nodes of earlier states, questions under way at one node and at all, the longest answer that is asked for (`pkg/snap`) | 128 MiB, 64 MiB, 4, 32, 512 KiB | - |
| Answer that this node gives | Ends at 2 MiB, never above 10 MiB | 2 MiB |
| Transactions that this node wants, and those of one node | 16,384, 4,096 | Geth 4,096 of one node |
| Transactions that can't be right | 3, then the connection ends | - |
| Transactions that the pool refused | If they are over a quarter of 128, a pause of 5 s | Geth 0.2 s, eth-rattle 0.2 s |
| Headers on the way to a wanted block, and bodies that wait | 100,000, 64 MiB | - |
| Payloads without their parents (`pkg/peers/desk.blood`) | 64, 64 MiB | - |
| Nodes that this one could call | 1,000 | - |

A frame can't nest: every message has a fixed form, and `pkg/wire` reads it with RLP that has to be the shortest one. A list in the wrong place ends the connection. The length that snappy names is compared with the limit before any memory is taken, and what comes out has to have just that length.

## The process that talks to other nodes

The client doesn't trust it ([DESIGN.md](DESIGN.md#other-nodes-in-a-process-of-their-own)), so these hold also if somebody has taken it over. No other client has such a process. All in `pkg/peers/frontier.blood`, if no other file is named.

| What | Limit |
|---|---|
| Message from it | 16 MiB |
| Its connections to the client (`pkg/peers/outpost.blood`) | 10, with one question at a time on each |
| Nodes that it can say are connected | 1,000 |
| Open questions to other nodes, and how long one waits for its answer | 4,096, 2 minutes. After that it counts as unanswered |
| Wanted blocks whose ways count | The last 16 |
| Blocks on one way | As many as a node goes back at most (`MOST_STEPS`) |
| Leaves of a state that it can ask for at once | 4 MiB |
| Text from it in a log or an answer | 300 characters, only printable ones |
| How long it can say nothing | 15 s, then it is ended |
| Nodes that rest after a fault | 1,000, for 1 minute to 1 hour |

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
| Connections between the client and the process of the public port | 32 | - | `pkg/apart/line.blood` | - |
| States that this process may have open, and what it keeps of what it has read | 256. 32 MiB for each state, 64 MiB for all, and 32 MiB each for codes and for blocks | - | `pkg/apart/near.blood`, `memory.blood` | - |
| Time until that process is started again after a fault | 10 ms, twice as long each time, at most 1 s | - | `pkg/apart/keep.blood` | - |
| Depth of the JSON | 16 | 16 | `pkg/rpc/params.blood` | - |
| Requests in a batch | 100 | 100 | `pkg/rpc/dispatch.blood` | Geth 1,000 |
| Answers of a batch | 128 MiB | 256 MiB | `pkg/rpc/dispatch.blood` | Geth 25 MB, eth-rattle 128 MiB |
| Time for the head and the body, and between two pieces | 60 s, 10 s | the same | `pkg/rpc_server/server.blood` | Geth 30 s |
| Time to take the answer | 30 s. For more than 1 MiB 120 s, and 30 s without a byte | 30 s | `pkg/rpc_server/server.blood`, `texts.blood` | Geth 30 s |
| Bytes of all answers longer than 64 KiB, until they are sent | 512 MiB | - | `pkg/rpc/caller.blood` | eth-rattle 1 GiB |
| Time for the work | 20 s | None: a block runs to its end | `pkg/rpc_server/waits.blood` | Geth 5 s for a call |
| Long work at once | Half of the processors, at most 8. Proofs of older states 2, and 4 more wait | 2 | `pkg/rpc_server/server.blood`, `pkg/rpc/caller.blood` | Reth 25 proofs |
| Rest of a long request while blocks are at work | 2 s in all | - | `pkg/rpc/caller.blood` | - |
| Age of a token, either way | - | 60 s | `pkg/rpc_server/token.blood` | 60 s |

The token has to be HS256, and its signature is compared in constant time. The path, the method, `Host`, the type and the token are looked at before the body is read.

| What one request may ask for | Limit | Where | The others |
|---|---|---|---|
| Gas of a call, or of all calls of `eth_simulateV1` | 50 million, and since Amsterdam 150 million more for new state | `pkg/rpc/run.blood` | Geth 200 million, Reth 50 million |
| Gas of an estimate | 16,777,216, the most that a transaction can have. Since Amsterdam 200 million, of which what is over 16,777,216 is for new state only | `pkg/rpc/run.blood` | Geth 200 million since Amsterdam |
| Opcodes that are watched, for a trace, an access list or `eth_simulateV1` | 20 million | `pkg/rpc/traces.blood` | - |
| Opcodes that run again to say why a call failed | 50,000 | `pkg/live/ground.blood` | - |
| Rounds for an access list | 32 | `pkg/rpc/access.blood` | - |
| Entries of access lists in a call, and accounts and slots that a request changes, in all blocks together | 10,000, 10,000 | `pkg/rpc/call.blood`, `over.blood` | - |
| `eth_getLogs`: blocks, bytes if it is for more than one block, topics, values of each | 20,000, 32 MiB, 4, 1,000 | `pkg/rpc/logs.blood` | Geth 1,000 values. Reth 100,000 blocks and 20,000 logs. eth-rattle 10,000 logs |
| `eth_feeHistory`: blocks, percentiles | 1,024, 100 | `pkg/rpc/fees.blood` | Geth the same |
| Filters, addresses and topics of all of them, time until one ends that nobody asks for | 1,024, 100,000, 5 minutes. Then the one goes that nobody has asked for the longest | `pkg/rpc/filters.blood` | Geth 5 minutes. eth-rattle 1,024 filters |
| News that are kept for all filters, and the way from one head to the next | 65,536, 8,192 blocks. A filter that needs more ends | `pkg/rpc/feed.blood` | eth-rattle 65,536 |
| Bytes of one answer with news | about 16 MiB, and the rest the next time | `pkg/rpc/feed.blood` | - |
| WebSockets, bytes of a message, bytes that have come and nobody has read yet | 96, 5 MiB, 128 MiB for all | `pkg/rpc_server/rooms.blood`, `socket.blood` | Geth 32 MiB. eth-rattle 96 |
| Messages of a WebSocket that wait, and bytes that it hasn't read, until it gets no more | 16 or 1 MiB, 64 KiB | `pkg/rpc_server/rooms.blood` | - |
| Subscriptions of a WebSocket, and addresses, topics and hashes in them | 128, 10,000 | `pkg/rpc_server/rooms.blood` | eth-rattle the same |
| Time to open a WebSocket, for a message, without taking a byte, for a long answer, silent | 10 s, 60 s, 30 s, 120 s, 90 s | `pkg/rpc_server/socket.blood` | Geth pings after 30 s and has 5 s for a write |
| Connections of the page for Prometheus | 8 | `pkg/rpc_server/numbers.blood` | - |
| Slots of a proof | 1,024 | `pkg/rpc/eth.blood` | - |
| `eth_simulateV1`: blocks, calls in one, calls in all, bytes of transfers | 256, 5,000, 10,000, 64 MiB | `pkg/rpc/simulate.blood`, `pkg/live/simulate.blood` | 256 blocks |
| A trace: bytes in memory, bytes of the answer | 64 MiB, 128 MiB | `pkg/rpc/traces.blood` | - |
| Bodies and blobs for the consensus client | 1,024, 128. Bodies end at 256 MiB of text, before the next one is read | `pkg/rpc/engine.blood` | Geth the same numbers |
| Blocks before the head whose states are there | 128, or up to 130 while older snapshots are kept | `pkg/store/views.blood` | Geth 128 |

## Blocks

| What | Limit | Where |
|---|---|---|
| Entries of any list in a payload | 1,000,000 | `pkg/rpc/payload.blood` |
| Bytes of a block | 8,388,608 (EIP-7934) | `vendor/evm`, `pkg/chain/build.blood` |
| Frames in a Bogotá type 6 transaction | 1 to 64. Each proof claim contains a key and message of 32 to 64 bytes each | `vendor/evm/frame_tx.blood` |
| Gas for a frame transaction | At most 16,777,216 execution gas including intrinsic costs or the calldata floor, whichever is larger. Execution plus state gas must fit 32 bits | `vendor/evm/frame_tx.blood` |
| Bogotá block access list | Amsterdam's gas-based limit plus 12,000 entries reserved for protocol work under EIP-8483 | `vendor/evm/gas.blood` |
| Invalid blocks that are remembered | 256 | `pkg/live/node.blood` |
| Blocks whose answer is out while the disk still writes them | 16, or 64 MB. Then the next one waits ([DESIGN.md](DESIGN.md#what-is-on-the-disk-when)) | `pkg/store/sync.blood` |
| Payloads that are being built | 16 | `pkg/rpc/desk.blood` |
| Notes about old blocks, so that searches and `eth_feeHistory` needn't read them again | 24,576 headers and as many hashes, about 16 MB, and what 800,000 transactions paid, 32 MB. When half of that is full, the older half goes | `pkg/live/notes.blood`, `pkg/rpc/desk.blood` |
| Nodes of the newest state's trie | 4,194,304 with about 200 bytes each. Beyond that it starts again from the root | `pkg/store/store.blood` |
| Signers that are kept | 65,536, which take 8 MiB. Those of a transaction and its authorizations get in when the pool takes it, or when it comes in a block from the consensus client or goes into one that is made here. What the pool refuses doesn't get in, and neither does what a contract asks. A new one takes the place of the older one of two | `pkg/senders/table.blood` |
| Codes that stay in memory, ready to run | 256 MB. Each one counts with 512 bytes besides its own, since a code of 9 bytes was measured to take 575. When half of that is full, those that nobody has used since the last time go, and come back from the database | `pkg/store/look.blood` |
| Work ahead of the block | A quarter of its time and a millisecond, three times its gas, and codes with half a byte for each gas of a full block, 2 MB of them for one transaction. Tasks that read by a list of accesses may load as much again as the block itself has asked for | `pkg/chain/ahead.blood` |
| What that costs at worst, measured with blocks made for it | Blocks that take 7 to 40 ms alone take up to 1.2 times as long, and one kind 1.39 times, which is 8 ms. Those of 70 ms and more lose 13 % at most ([DESIGN.md](DESIGN.md#what-a-hostile-block-can-do)) | `tools/hostile-blocks.sh` |
| Calls of as many accounts with long codes as 60 million gas allow, which are 22,500 with 24,576 bytes each | With the same code for all 83 to 114 ms. If each has a code of its own, that is 550 MB, more than stays in memory: 0.5 to 1.4 s for each such block, and the client's memory grows by up to 0.5 GB with each. Between two blocks it gives back what it doesn't need if that is more than 1 GB, so it had 1.9 GB at most over twelve of them, and 4.7 GB over eight before it did that. [With a cold disk](AMSTERDAM.md#very-many-codes) it takes 8 to 12 s. eth-rattle takes 5.6 to 5.9 s for the first one and 0.10 to 0.17 s for each after it, and grows by 1.2 GB. All of the state was in the system's memory | `tools/many-codes.py` |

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
| Blobs copied while building a block | At most the 128 in the pool, about 18 MB with commitments and proofs. The builder drops those of transactions it leaves out | |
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

On 29 December 2026 each of 157 limits and times was taken away, one at a time, and the tests of its package ran. 156 make a test fail. Most of the tests have the plain number and not the constant's name, so a change of the limit fails as well.

The one that is left is 1,000,000 entries in a list of a payload. It isn't needed: a request can't have more values than that. It is there since the function that reads a list wants a number.

Two things aren't among the 157. The connections of both ports and their times for slow callers are numbers that Blood's HTTP gets, and `tools/drive.py` tries the connections. And some numbers in `pkg/snap` only make the sync quicker: how long it waits for a late answer, how large the first questions are, and how many rows pass in one step.

The tests are in `limits_tests.blood` of `pkg/net`, `pkg/wire`, `pkg/peers`, `pkg/snap`, `pkg/live` and `pkg/rpc`, in `pkg/net/table_limits_tests.blood`, `pkg/rpc/sizes_tests.blood`, `pkg/rpc_server/waits_tests.blood`, and beside what they are about.

Some limits were also tried on a running client, on this machine only:

- `tools/drive.py` has the body and the head of a request, chunks, tokens, connections, calls and estimates with 50 million gas, batches, and callers that leave.
- Slow senders: 128 connections that each promise 5 MiB and send nothing cost 13 MiB, and a new caller got in after 11 s. 127 bodies that never end cost 654 MiB, which are free again after 60 s.
- JSON full of tiny values: 5 MiB from each of four callers cost 44 MiB, and 128 MiB at the engine's port 195 MiB and 0.35 s.
- A message of 4,096 known hashes costs 1.2 to 4 ms while 16,384 are wanted, and a body with 5 million items 15 ms and the connection.
- A pool that one account has filled with transactions behind a gap: all of 400 good ones got in.
