# Engine API and JSON-RPC

```sh
blood build ethblood.main --lto full -o ethblood
./ethblood --genesis genesis.json --folder data --jwt-secret jwt.hex
```

This starts the client on a network that begins with Osaka. The genesis file has Geth's format, and `apps/ethblood/dev-genesis.json` is an example. It listens on 127.0.0.1 only: port 8551 is for the consensus client (`--engine-port`), port 8545 for everybody else on this machine (`--port`). If there is no file with the secret, one is made that only its owner can read. `--gas-limit` is what the blocks that it builds aim at, 60 million if it isn't given. `--import FILE,FILE` runs the blocks of files before the ports open, as RLP one after the other. What is wrong in them is said on standard error and left out.

A block whose parent isn't here gets `SYNCING`. Once `forkchoiceUpdated` names it or one after it, the client fetches what is missing from other nodes, see [NET.md](NET.md#in-the-client).

### A new version

- **Going on with an older folder can't be undone.** If the new version has another format, the first start changes the folder, also with `--examine on`, and the old version refuses it from then on. Whoever may want to go back stops the client and copies the folder first. A folder that is too old is refused in words and stays as it is ([DESIGN.md](DESIGN.md#the-database)).
- After a change from format 6 to 7, `bigstate renew FOLDER GENESIS` writes all files anew at once, while the client is stopped. Until all are, some lookups can be made slow [on purpose](DESIGN.md#keys-that-others-choose). It needs as much room again as the files have. A folder that format 7 has made doesn't need it. `blood build bigstate.main -o bigstate` makes the program.
- SIGTERM ends the client within a second. `docker stop` may take some seconds more for its own work after that. It loses nothing that a kill wouldn't, and a kill loses nothing that had an answer.

## Packages

| Package | What it does | Access to the host |
|---|---|---|
| `pkg/rpc` | Requests, answers and all methods. Reads a chain only through the service `rpc.Chain`, and has calls run by `rpc.Runner` | none |
| `pkg/live` | `rpc.Chain` and `rpc.Runner` on `pkg/chain` and `pkg/store`: the head, an index of transactions, calls, traces, simulated blocks, proofs, the pool | files |
| `pkg/blob_proofs` | Checks the proofs of blobs for the pool, with c-kzg-4844 | files, native code |
| `pkg/rpc_server` | The two ports: tokens, limits, HTTP | network, clock |
| `pkg/apart` | The public port in a process of its own: what goes between the two, and how that process is started again | a socket between them, processes |
| `apps/ethblood` | The program | all of these |
| `apps/enginetest` | Official tests and examples through `pkg/rpc` and `pkg/live` | files, native code |

`rpc.Chain` names blocks by their hashes, never by "latest", so an answer stays right while the head moves. The tests of `pkg/rpc` put a small scripted chain behind it. All others use the real database, on files in memory or on the disk, so there is no second chain that could behave in its own way.

## Methods

Engine port, with a token:

- `engine_newPayloadV1` to `V5`, `engine_forkchoiceUpdatedV1` to `V4`, `engine_getPayloadV1` to `V6`
- `engine_getPayloadBodiesByHashV1` and `V2`, `engine_getPayloadBodiesByRangeV1` and `V2`, `engine_getBlobsV1` to `V4`
- `engine_exchangeCapabilities`, `engine_getClientVersionV1`
- `engine_hasBlobs` (Geth extension) takes a list of versioned hashes. It returns one boolean per hash in request order, including repeats. A blob is available if it is waiting in the pool or still held after inclusion. The answer describes the pool at the time of the request, even while syncing.
- the `eth_` methods that the Engine API asks for: `blockNumber`, `call`, `chainId`, `getCode`, `getBlockByHash`, `getBlockByNumber`, `getLogs`, `sendRawTransaction`, `syncing`

Each version takes only the forks that the specification gives it, and answers -38005 to others.

Public port, without a token:

- `eth_`: `accounts`, `baseFee`, `blobBaseFee`, `blockNumber`, `call`, `capabilities`, `chainId`, `config`, `createAccessList`, `estimateGas`, `feeHistory`, `gasPrice`, `getBalance`, `getBlockByHash`, `getBlockByNumber`, `getBlockReceipts`, `getBlockTransactionCountByHash`, `getBlockTransactionCountByNumber`, `getCode`, `getHeaderByHash`, `getHeaderByNumber`, `getLogs`, `getProof`, `getRawTransactionByBlockHashAndIndex`, `getRawTransactionByBlockNumberAndIndex`, `getRawTransactionByHash`, `getStorageAt`, `getStorageValues`, `getTransactionByBlockHashAndIndex`, `getTransactionByBlockNumberAndIndex`, `getTransactionByHash`, `getTransactionBySenderAndNonce`, `getTransactionCount`, `getTransactionReceipt`, `getUncleByBlockHashAndIndex`, `getUncleByBlockNumberAndIndex`, `getUncleCountByBlockHash`, `getUncleCountByBlockNumber`, `maxPriorityFeePerGas`, `sendRawTransaction`, `simulateV1`, `syncing`
- `net_`: `listening`, `peerCount`, `version`
- `web3_`: `clientVersion`, `sha3`
- `txpool_`: `content`, `contentFrom`, `inspect`, `status`
- `debug_`: `getRawBlock`, `getRawHeader`, `getRawReceipts`, `getRawTransaction`, `traceBlock`, `traceBlockByHash`, `traceBlockByNumber`, `traceCall`, `traceTransaction`

Like Reth, `eth_getTransactionBySenderAndNonce` takes an address and a nonce. It looks in the pool first, including queued transactions. For a spent nonce it searches retained states and checks the sender and nonce in the corresponding block. A nonce spent only by an authorization gives `null`. If the retained history cannot establish which transaction spent it, the client reports a history error.

As in Geth, the two raw transaction lookups by block and index return `0x` for an unknown block or an index past the last transaction. A pruned block still gives the history error.

The two uncle lookups take a block and a zero-based index. They return `null` for an unknown block or an absent uncle. Blocks since the Merge have no uncles. For a retained older block, the answer includes the selected header, its hash, the size of a block with that header and an empty body, and an empty list of uncles.

The newest version of each is for Amsterdam ([AMSTERDAM.md](AMSTERDAM.md)):

- `engine_newPayloadV5` checks a block like the versions before. The list that comes with it only counts by its hash, which the header has: the client makes the list itself, and says `INVALID` if the bytes differ.
- `engine_forkchoiceUpdatedV4` starts blocks for the slot and towards the gas limit that the consensus client names. It checks `custodyColumns`, and nothing uses them.
- `engine_getPayloadV6` has the slot and the list.
- `engine_getPayloadBodiesBy…V2` has the list of a block as `blockAccessList`, and null for a block from before the fork. It is null too for a block whose list isn't here, since it was never run here or is too old ([AMSTERDAM.md](AMSTERDAM.md#what-is-missing)). Lighthouse and Lodestar need these lists: they delete the payloads of final blocks and ask for them again.
- Calls, estimates, access lists, simulated blocks and traces follow the rules of the block that they name, see [Messages in Amsterdam](#messages-in-amsterdam).
- While syncing blocks or fetching a state, `engine_getBlobsV2`, `V3` and `V4` return a single `null` for a valid request, even if the pool already contains some of the blobs.
- `engine_getBlobsV4` works, also before Amsterdam. The pool has whole blobs only, so no single cell is ever missing. Cells 64 to 127 are computed when asked for, outside of the node's lock: 4 ms for a blob on the test machine, so 82 ms for the 21 of a full block and 0.5 s for the 128 that one call may ask for. The call has a limit of 1 s, and this is one thread's work.

- `eth_subscribe`, `eth_unsubscribe`: only over a [WebSocket](#websocket)

Not there: `testing_*`.

`txpool_inspect` groups pending and queued transactions by checksummed sender address and decimal nonce. Each line gives the recipient or contract creation, value in wei, gas limit and maximum price per gas in wei. The response limit is 64 MiB.

`eth_config` (EIP-7910) is there so that operators can compare clients before a fork. Its answer comes from what the client runs with: the addresses are the constants that blocks are run with, a test compares the list of precompiled contracts with the EVM's, and the name of a fork is computed from the first block. It showed a mistake at once: the client took the deposits of any network from the main network's deposit contract, whatever `depositContractAddress` said. On a network with another one, it would have called the first block with a deposit invalid. The address comes from the genesis file now. If the file names none, it is the main network's.

`eth_capabilities` says how far back this client can answer, for somebody who has several nodes and wants to ask the right one. Blocks, transactions, receipts and logs go back as far as `--history` leaves them, or to the block after which a state sync began. `retentionBlocks` is what stays at least, so `oldestBlock` can be further back. States and proofs go back 128 blocks before the head, and a few more until the client starts again. `tools/drive.py past` asks for the oldest block and state that it names, and for some before them.

`txpool_content` has an end at 64 MiB, since what waits can be 128 MB, and twice that as text. Then it is an error, and `txpool_contentFrom` still answers for each account.

## Traces, access lists and simulated blocks

`debug_traceCall`, `debug_traceTransaction` and `debug_traceBlock…` know three tracers: the plain log of steps (none named), `callTracer` and `prestateTracer`, with all of their settings. Others get an error, also those in JavaScript. `eth_call`, `eth_estimateGas`, `eth_createAccessList` and `debug_traceCall` take changes of the state (`balance`, `nonce`, `code`, `state`, `stateDiff`, `movePrecompileToAddress`) and of the block.

The specifications say little about these answers, so Geth 1.17.12 is the measure. `tools/beside-geth.py` starts it beside ethblood, gives both the same random blocks and asks both the same questions: it traces each block with 11 settings, then asks random calls, estimates, access lists, traced calls and simulations, with and without changes. It compares each field, and in errors also the words. What differs is made smaller until the cause shows. With `--amsterdam` the chain goes through that fork after a third of its blocks. On 29 December 2026, 40 blocks for each seed:

| Seeds | Rules | Transactions | Answers | Different | Errors in other words |
|---|---|---:|---:|---:|---:|
| 1 to 8 | Osaka, then Amsterdam | 1,865 | 35,240 | 0 | 14 |
| 21 to 25 | Osaka | 1,167 | 22,018 | 2 | 11 |
| 51 to 54, with 400 questions of each kind | Osaka, and Osaka, then Amsterdam | | 18,357 | 2 | 10 |

The four that differ are on purpose: `BLOCKHASH` in a block with a later number, an account that Geth's `prestateTracer` lists though nothing changed there (twice), and settings that don't go together for a block without transactions, see below. Seed 53 found a fault first: if a caller of `eth_simulateV1` left the fee recipient of a block empty, it stayed in the state, and so the state root was another one than Geth's. Any call touches the recipient, even if the fee is nothing. The errors in other words are access lists that never settle, but for one, which comes from that `BLOCKHASH`: Geth goes on until its 30 s are over, ethblood stops after 32 rounds. Not compared are Geth's entries in `diffMode` for accounts that exist neither before nor after, which have only `codeHash` 0. ethblood leaves them out. After the change of the gas for new state, seeds 1 to 6 and 21 to 23 ran again: 39,637 answers, none different, and 16 errors in other words.

The EVM does the watching itself (`vendor/evm/trace.blood`). It runs one opcode, looks at what that did, and goes on, so the rules are the same code as without a watcher. All official tests of states and blocks from Osaka to Amsterdam give the same results with every message watched: 76,503 passed, 0 failed, 0 skipped, both with each step and in the faster way below. Of six deliberate faults in the watcher, its own tests find five. Only the comparison with Geth would find the sixth, a wrong reason for a SELFDESTRUCT that lacks gas. Only a trace of each step needs that. For the others, `callTracer`, `prestateTracer` and `eth_createAccessList`, a second copy of the code covers just the opcodes that name an account or a slot, start other code or copy the code, and the EVM runs all others in a row. A contract that spends 16 million gas on arithmetic and jumps took `eth_createAccessList` 1.3 s before and takes 11 ms now, as long as `eth_call`. If nobody watches, the EVM looks once at the start of a message whether somebody does. The number of instructions in its main loop stays the same.

| | Limit |
|---|---|
| Gas | 50 million, and since Amsterdam 150 million more for new state, as for calls |
| Memory of one trace | 64 MiB, then an error. A log of steps gets there after a few hundred thousand steps |
| Bytes of the answer | 128 MiB |
| Opcodes that are watched one by one for one request | 20 million, then an error. That takes 1.6 s on a laptop and 4 s on a server |

Deliberate differences and limits:

- Transactions of a block can be traced if the state before it is here: the last 128 blocks. For `eth_simulateV1` the new state roots need the nodes of the tries, so it works on the last 3 blocks, or 128 with other nodes, and older ones get "missing trie node".
- If a call changes the number of its block to a later one, `BLOCKHASH` still gives the hash of the block that the call names. In Geth it is 0 then.
- In `diffMode`, `prestateTracer` leaves out every account that the transaction didn't change. Geth keeps one in `pre` if a creation at its address failed and it ran SELFDESTRUCT after that.
- Settings of a tracer that don't go together, such as `diffMode` with `includeEmpty`, are always an error. Geth looks at them only with the first transaction, so for a block without any it answers `[]`.
- If the changes replace a precompiled contract or move it, all methods follow that. In Geth, `eth_estimateGas` and `eth_createAccessList` ignore it, and `eth_call` doesn't.
- For a point that isn't in the right subgroup of BLS12-381, the reason in the trace has the same words as for one that isn't on the curve.

### Messages in Amsterdam

Since Amsterdam gas has two parts, one for work and one for what a transaction adds to the state ([AMSTERDAM.md](AMSTERDAM.md)). A transaction may use 16,777,216 for work, and what its limit has beyond that is for the state only. The specifications don't say yet how this goes with a message that is no transaction, so here too the answers are Geth's:

- `eth_call`, `debug_traceCall`, and `eth_simulateV1` without `validation` give a message up to 50 million gas for anything, as before the fork. What the state costs is taken from the same gas. Geth does that with all gas, 200 million if nobody sets another limit. ethblood has 150 million more too, but for new state only, which costs a client less work than its gas says. So a contract of the new largest size can be tried, which takes 100.5 million, and nobody can keep a core busy for longer than before.
- `eth_simulateV1` counts that for all calls of a request together. Those that name no gas share 50 million, as the examples of execution-apis have it.
- `eth_estimateGas`, `eth_createAccessList`, and `eth_simulateV1` with `validation` hold to the limit, since their answer is for a transaction. If the start alone costs more than it, that is an error.
- An estimate for a call without data to an account without code is what that call uses, so no longer always 21,000: 21,000 for ether to somebody, and 207,391 for ether to nobody.
- `callTracer` adds `regularGasUsed`, `stateGasUsed` and `stateGasReservoir` to each call, and `gasRefund` to the first one. The log of steps adds `stateGasCost` and `stateGasReservoir` where they aren't 0. A creation that can't even start (too deep, too little ether) is no call in a trace anymore.
- Unresolved `safe` and `finalized` tags have the same result as an unknown block number. A forkchoice update without a new safe block retains the old one only if it is still on the chosen chain. State queries by hash return -32001 for an unknown block and -32000 for a known side block when `requireCanonical` is true (EIP-1898).
- A zero block count in `eth_feeHistory` returns empty `baseFeePerGas` and `gasUsedRatio` arrays.
- `eth_feeHistory` finds the reward at a percentile by the rule that execution-apis has since 15 December 2026: all of the gas is the sum of what the receipts say. Geth 1.17.12 takes the gas in the header, which since Amsterdam is only the larger one of two sums. So its rewards are too low at high percentiles. In one block it said 1 gwei for the 100th percentile, although 29 of its 190 transactions had paid 100 gwei. The two tools that compare with Geth compute the rewards from the receipts.
- A simulated block has the slot after its parent's and the hash of its access list. Transfers of ether are logs by the rules of the fork itself, so `traceTransfers` adds none.

If the time of a block is changed, for a call or a simulated block, the rules are those of that time.

## What the client says about a block

| Status | When |
|---|---|
| `VALID` | The block was run on its parent's state, and everything in its header came out |
| `INVALID` | It breaks a rule, or its parent is invalid. `latestValidHash` is the last valid block before it, or `null` if the payload itself is wrong: its hash, a transaction that can't be read, or other hashes of blobs |
| `SYNCING` | Its parent isn't here, or this client can't check it: `chain.NotChecked`, such as a contract that the EVM lacks |
| `ACCEPTED` | Never with `pkg/live`, which runs each block whose parent is here, also on other branches. `pkg/rpc` has it for a chain that puts such blocks aside |

A block that wasn't checked can't become the head either: `forkchoiceUpdated` answers `SYNCING`. A call that would need a missing contract fails with "not checked: ...".

The head, the safe and the finalized block are written down with each `forkchoiceUpdated`, and are there again after a restart, also after a kill. A block that was run but never chosen isn't the head then.

`VALID` comes once the block's bytes are in their file and a batch that names it is in the file of the database's log. The state after the block is written right
after the answer, and then a sync follows ([DESIGN.md](DESIGN.md#what-is-on-the-disk-when)). If the client ends in between, the next start brings the state there
from the block's bytes. So a kill loses nothing, and a loss of power can take the last blocks, 16 at most. They are gone together with the choices that came after them, so the head, the safe and
the finalized block are always blocks that are here.

If the disk fails, whatever the consensus client asks for gets an error, "the database has a fault: ... The client has to start again", and nothing is `VALID`
anymore, also no block that was valid before. The client doesn't end by itself, but it says the same once on stderr. When it starts again, it writes everything
once more that no sync has covered, and says from which block it goes on ([DESIGN.md](DESIGN.md#what-is-on-the-disk-when)).

A block that takes 2 seconds or more gets a line on stderr that says where the time went, such as `block 17 took 2.3 s: 2.3 s until the disk had those before it`. The parts can be: reading the block, waiting for the node, running it with all that it reads, the root, its file, the log with the wait for the lock of the database, the sync of blocks before it, a table that has to go to a file, a merge, and a rest because the housekeeping is behind. Someone looks every 20 ms what the block is at (`pkg/store/where.blood`), so the parts are not exact, and those below 0.05 s are left out.

If the folder was damaged or has lost something, the client says so on stderr when it starts, with one line for each: a gap in the log (what is behind it goes
into a file), a batch that is cut off at its end, a log that is missing or ends too early, with the blocks that are lost, and a head, safe or finalized block that isn't there anymore. The index of transactions and the last choice are in the same
database as the blocks. A damaged one isn't repaired: the client doesn't start, or it answers with errors. `tools/random-chains.py play ... --damage 40` changes the files 40 times for each chain and looks at that.

`--history BLOCKS` says how many blocks the client keeps with their transactions and receipts, up to the head: 1,056,768 if it isn't given, and 457,568 once a block of Amsterdam is final. Fewer than that isn't accepted, since the network counts on them, and `all` keeps everything ([DESIGN.md](DESIGN.md#old-blocks) has the reasons and the space on the disk). Older ones go, a file of 2,048 numbers at a time, once they are final, and only their headers stay.

After a sync that began with a state ([NET.md](NET.md)), the client has no bodies and receipts of the blocks before. Whoever asks for one of these, or for one that was given up, gets the error 4444 "pruned history unavailable", as EIP-4444 and execution-apis want it, and never `null`, which would say that there is no such block. The network's first block is always here, since it has no transactions and its header says all of it. `earliest` means the first block from which on all are here as a whole, as in Geth. Right after such a sync there is none yet, and then it means the network's first block, while a search for logs from there gets the same error 4444. A search for logs that begins before is refused too, since a list with a gap would look whole. `eth_feeHistory` begins with the first block that has its receipts. `engine_getPayloadBodiesBy...` gives `null` in the place of such a block, as the Engine API wants it. With a valid head, an unknown nonzero safe or finalized hash gives error -38002 even after body pruning. During checkpoint sync, while the continuous run of headers back from the pivot has yet to reach block 1, a missing hash can still refer to an earlier block. In that case the client leaves the corresponding marker unchanged.

A block to be built is only noted at `forkchoiceUpdated`, and built at the first `getPayload`, so it has all transactions that came until then. A second `getPayload` gives the same block. The last 16 orders are kept.

## Filters

`eth_newFilter`, `eth_newBlockFilter`, `eth_newPendingTransactionFilter`, `eth_getFilterChanges`, `eth_getFilterLogs` and `eth_uninstallFilter`.

- **One list of news for all filters** (`rpc.Feed`): blocks that came to the chain of the head, blocks that left it, and transactions that a block could have by now, the last 65,536 of them. Each filter only has the number of the next one that it hasn't told. So a filter costs a few hundred bytes, however long nobody asks for it, and a new block costs nothing for each filter.
- **Another branch**: the logs of the blocks that go come first, with `"removed": true`, and then those of the new ones, oldest block first both times. A block filter only tells the new blocks, since it has no way to say that one is gone. A head that goes back gives only removed logs.
- **Pending transactions** are told as soon as all before them of the same account are there. If the block of one goes with its branch, it waits again and is told again, as in Geth. With `true` as parameter come whole transactions instead of hashes.
- `eth_getFilterLogs` is for log filters only, as in Geth. Others get "filter not found".
- Names are random numbers, so nobody can guess the filter of somebody else.
- **They end** 5 minutes after the last question, when 1,024 newer questions are about other filters, or when the process of the public port ends, also with the client. A filter that has missed more than 65,536 pieces of news ends as well, since a list with a gap would look like a whole one. The same goes for one that sees a jump of more than 8,192 blocks. All log filters together may name 100,000 addresses and topics; the ones that nobody has asked for the longest go first then.
- An answer has at most about 16 MiB. The rest comes with the next question.
- Two questions for one filter at the same time never get the same news. If a question ends before its answer is whole, since its caller is gone or its time is over, its news come with the next one, and so may those that another question got meanwhile.
- News come from the head as the consensus client chooses it. The public process hears of it after the answer to `forkchoiceUpdated`, so a filter may be a few milliseconds behind that answer.

## WebSocket

`--ws-port N` opens a port for WebSockets (RFC 6455), at the same address as the others, without `--address` 127.0.0.1. Without the option there is none. It has all methods of the public port, one request or a batch in each message, and these subscriptions:

| `eth_subscribe` | What comes |
|---|---|
| `newHeads` | The header of each block that comes to the chain of the head, oldest first, also if one new head brings several. Geth only names the newest one then |
| `logs`, with addresses and topics as in `eth_newFilter` | The logs of each such block. If the chain changes its branch, first those of the blocks that go, with `"removed": true` |
| `newPendingTransactions`, and `true` for whole transactions | Those that a block could have by now, as in [Filters](#filters) |
| `transactionReceipts`, for all or for up to 200 hashes | The receipts of each new block |

- **The same news as filters have.** All subscriptions read the one list `rpc.Feed`, each from its own place. A slow reader so costs nobody memory: his place stays where it is, and he gets the rest once he has read. If more than 65,536 pieces of news have come meanwhile, the connection ends with code 1013, since a list with a gap would look like a whole one.
- **One task has all sockets** and never waits for any of them. 16 others write answers, of which 12 at most have long work, and one writes the news: new heads and transactions first for everybody, and then logs and receipts, one connection after the other. So a caller who doesn't read, or who sends half a frame, takes a place and at most his own limits, and nobody else waits for him.
- **Order**: the answer to `eth_subscribe` always comes before the first news of that subscription. Answers of one connection come in the order of the questions.
- **Which pages may connect**: a browser lets any page open a WebSocket to 127.0.0.1 and only names it in `Origin`. So a page has to be in `--ws-origins`, which is `http://localhost` without the option. A rule may leave out the scheme or the port, and `*` lets all pages in. A program that isn't a browser sends no `Origin` and may connect. `Host` has to be an address or `localhost`, as for HTTP.
- **Lines that may be there once**: a request with two lines `Host`, `Origin`, `Authorization`, `Content-Type`, `Content-Length`, `Sec-WebSocket-Key` or `Sec-WebSocket-Version` gets 400 at every port, also if both say the same. Until 29 December 2026 the first `Origin`, token, type or key counted and the second one was ignored. A second `Host` or `Content-Length` was refused before that too, by the HTTP library.
- **It is part of the public process** ([below](#what-a-fault-in-one-request-ends)). If that ends, all WebSockets end, and their callers have to subscribe again.
- News come from the head as the consensus client chooses it, after the answer to `forkchoiceUpdated`.

What a caller may cost:

| What | Limit |
|---|---:|
| WebSockets | 96, and HTTP has its own 128 connections |
| Bytes of a message, of all its frames together | 5 MiB. Then it ends with 1009 |
| All bytes that have come and that nobody has read yet | 128 MiB |
| Messages of one that wait for an answer | 16, or 1 MiB. After that nothing more is read from him |
| Bytes that wait for one until he gets no more answers or news | 64 KiB |
| Subscriptions of one, and addresses, topics and hashes in all of them | 128, 10,000 |
| Time for the opening request, and for a whole message | 10 s, 60 s |
| Time without taking a byte of what is sent | 30 s, and 120 s for one long answer |
| Silence until the client asks with a ping, and until it ends | 30 s, 90 s |

## Numbers for Prometheus

`--metrics-port N` opens a port with `http://127.0.0.1:N/metrics`, in the text format 0.0.4. Without the option there is none. It is at 127.0.0.1 even if `--address` names another address for the two ports for requests. `--metrics-address` changes that, and then everybody who reaches it can read the page. It has no secrets, and nothing of what callers ask.

| Name, after `ethblood_` | What it says |
|---|---|
| `head_block`, `safe_block`, `finalized_block` | Numbers of these blocks. The last two are missing until the consensus client has named one |
| `head_timestamp_seconds`, `head_gas_used`, `head_gas_limit` | From the head's header. `time() - ethblood_head_timestamp_seconds` is how old the head is |
| `highest_block` | Where the client is on its way to. It is missing if it isn't behind |
| `oldest_block` | The oldest block with transactions and receipts |
| `peers` | Other nodes that this one is connected with |
| `pool_transactions{state="pending"}`, `{state="queued"}` | Those that a block could have by now, and those that others have to come before |
| `pool_blob_transactions`, `pool_bytes` | Those with blobs, and the size of all with their blobs |
| `block_seconds` | A histogram: how long each valid block took, from the call to the answer, also one that came from another node. Steps from 5 ms to 8 s |
| `last_block_seconds` | The same for the last one |
| `invalid_blocks_total` | Blocks that were run and are invalid. On a public network this is most likely a fault of this client. A payload with a wrong hash was no block, so it isn't counted |
| `unchecked_blocks_total` | Blocks that couldn't be checked, mostly for want of a parent. It grows while the client is behind |
| `branch_changes_total` | How often the old head wasn't on the new head's chain |
| `memory_bytes{process="client"}`, `{process="public"}` | What the system says that the two processes have in memory, with the parts of files there. Only on Linux |
| `public_up`, `public_ends_total` | Whether the process of the public port is there, and how often it has ended by itself. If this grows, somebody has found a fault |

Worth an alarm: the head is older than a few minutes, `invalid_blocks_total` or `public_ends_total` grows, `peers` is 0 for minutes on a public network, and blocks beyond the step of 2 s.

The page is made in the client itself, so that it is there when the other process isn't. It has 8 connections. All counts begin with 0 at each start.

## Transactions that wait

A transaction with blobs has to come with its blobs, commitments and 128 proofs for each blob (version 1 of EIP-7594). The commitments are compared with the hashes in the transaction, and the proofs are checked before it gets into the pool. A block that is built takes the blobs along in `blobsBundle`. Used blobs stay for a while, for `getBlobs` and in case their block doesn't count in the end.

The pool forgets everything when the client stops.

## Limits

Callers may be hostile. What goes beyond a limit gets an error, and the client goes on.

| What | Public | Engine |
|---|---:|---:|
| Connections | 128 | 32 |
| Bytes of a request | 5 MiB | 128 MiB |
| Numbers, strings, lists and objects in a request | 250,000 | 1,000,000 |
| Requests in a batch | 100 | 100 |
| Bytes of the answers to a batch | 128 MiB | 256 MiB |

| What | Limit |
|---|---:|
| Time for a whole request to arrive, between two pieces, and to send the answer | 60 s, 10 s, 30 s |
| Depth of JSON | 16 |
| Age of a token, either way | 60 s |
| Gas of a call | 50 million, and since Amsterdam 150 million more for new state |
| Blocks that a call, balance, slot or proof may lie before the head | 128 |
| Time for the work on a request, or on a whole batch | 20 s |
| Requests of the public port that take long and run at once | half of the processors, at most 8 |
| Proofs of states before the last three (or 128), at once, and those that wait for that | 2, and 4. The next one gets -32005 "too many proofs of old states at once, ask again in a few seconds" |
| Answers of the public port longer than 64 KiB, all together, until they are sent | 512 MiB |
| Time to send an answer longer than 1 MiB | 120 s, and 30 s without a byte |
| Slots in one proof | 1,024 |
| Blocks for `eth_getLogs`, and bytes of the answer if it is for more than one block | 20,000 and 32 MiB |
| Blocks in `eth_feeHistory`, and of bodies in one answer | 1,024 |
| Hashes in `engine_getBlobs` or `engine_hasBlobs` | 128 |
| Filters, and how long one stays that nobody asks for | 1,024, and 5 minutes |
| Transactions that wait | 4,096 places of 32 KiB |
| Those of one account | 64, and more while nobody else needs the room |
| Bytes of a transaction without its blobs | 128 KiB |
| Blobs that wait | 128 |

[LIMITS.md](LIMITS.md) has all limits of the client, also those for other nodes and the pool, with their places in the code and those of other clients.

The gate looks at the head of a request before its body is read. It wants the path `/`, the method `POST`, a JSON type, and a `Host` that is an address or `localhost`. The last two keep out pages in a browser on the same machine, also if they give their own name the address 127.0.0.1.


## What comes from Blood and what doesn't

| Need | Used | Written here, and why |
|---|---|---|
| HTTP | `pkg/http`: `serve_exchange_on` with its limits, and a `WorkerPool` for the answers | What the gate refuses before a body is read: `check_head` of an `Exchange`. Long answers in pieces: `pkg/rpc_server/texts.blood` |
| Paths and methods | | In the gate. A reactor with a single route hands on every path and every method |
| JSON | `std.json`: views to read, `Writer` to write | Reading of quantities, hashes and byte strings, with the exact rules of the Ethereum APIs |
| JSON-RPC 2.0 | `pkg/jsonrpc`: requests, batches and errors | The loop over a batch. Its `Server` takes a handler without access to services, and has no limit on the answers |
| HMAC, SHA-256, comparison in constant time, Base64 | `std.crypto`, `std.enc` | Reading the token: `alg` has to be HS256, and `iat` is the only claim that counts |
| Time, sockets, files, locks | `std.sys`, `std.sync` | nothing |

`"params": null` is refused with -32600, since JSON-RPC 2.0 allows only a list or an object there. Some clients take it as an empty list.

## What a fault in one request ends

Blood ends the whole program when an index is too high, a number runs over, a stack is full or an assertion fails. No task can catch that, and Blood has no border inside a program that would (tried with 0.0.25: a task of `all { }`, a pool of tasks, and a function that C calls all end it with exit code 101). Only the operating system has such a border. So **the public port runs in a process of its own** (`pkg/apart`): the same program, which starts itself with `--apart`. It reads requests, runs calls, traces and simulations, and writes the answers. The database, the chain, the pool and the engine port stay in the client, and other nodes have a process of their own as well.

They talk over a Unix socket in the data folder that only this user can open. It is there only while that process starts: its 32 connections are made at once, and then the socket is closed and its file removed. If the process ends, whatever the reason, the client says so on stderr and starts it again after 10 ms, and after twice as long each time if that happens again soon, 1 s at most. If the client ends, that process ends too, before it gives any answer without it.

| A fault in | What it ends |
|---|---|
| A request to the public port: reading it, a call, an estimate, a trace, a simulation, the answer | The process of the public port. All its callers lose their connections, and their filters. It was open again after 13 to 23 ms |
| Reading a transaction that somebody sends to the public port | The same, since that process looks at it first |
| A request of the consensus client, or a block | The client |
| What other nodes send | The process that talks to them ([DESIGN.md](DESIGN.md#other-nodes-in-a-process-of-their-own)). The client reads much of it once more, so it would end only by what that process has let through |
| What the client does for the public port: reads of the database, proofs, the last checks of a sent transaction | The client |
| Native code for curves and hashes | The process where it runs |

So whoever finds such a fault can take the public port away from others again and again, but not the client, its head or its database. While faults came without a pause, 30 blocks went through the engine port, the slowest in 6 to 10 ms.

`--test-faults on` adds a method `test_fault` that makes such a fault on purpose: an index that is too high (`"0x0"`), or a function that calls itself without an end (`"0x1"`). `tools/drive.py ./ethblood faults` uses it. Without that option the method isn't there.

What this costs: each read of the database is a question to the other process. So that process keeps what it has read of the last states (32 MiB for each, 64 MiB in all), of codes, and of blocks, headers and receipts (32 MiB each). They are named by their hashes, so nothing there can be wrong, and what the client has given up is given up there too. Senders of transactions are asked for 128 at a time. For a full block with its transactions a caller waits 184 to 264 ms, before 174 to 176, and for most other things as long as before. The senders of a block are then kept, so on a busy machine the first question for a block with 2,857 transfers took 271 to 298 ms and the next ones 33 to 41 (before that change 246 to 335), and its receipts 27 to 32 ms (263 to 330). Fees over 1,024 blocks take 12 to 16 ms the first time after a start (49 to 84 when each header was a question of its own), and 6 to 8 after that, as before. [STATUS.md](STATUS.md#engine-api-and-json-rpc) has what blocks take beside many callers.

## Who waits for whom

Each connection gets its answers one after the other. The two ports have tasks of their own: 8 at the engine's, and one for each connection at the public one. At the engine's port, `newPayload`, `forkchoiceUpdated` and `getPayload` wait for each other, in the order in which they get their turn. `getBlobs` and everything else overtakes them.

A request of the public port that takes longer than 50 ms, or that asks for a run of the EVM or for a proof, needs one of a few places (`pkg/rpc_server/waits.blood`). While others have them it waits, and its task sleeps. So a small question finds a task at once, whatever the others ask. The places aren't given in the order of arrival. Whatever goes through many blocks or receipts looks between them whether its caller is still there and whether its time is over: -32002 "request timed out".

A single run of the EVM stops in the middle too. Each request has a ticket with the place of its connection and its number, and both ports write on one board which requests are over (`rpc.Board`): HTTP says when a caller has hung up, and twice a second somebody looks whose time is up. The EVM asks for that at each jump back, before calls, and at hashes and long copies. A contract sees a call that was stopped as one that failed, and may still end well, so nothing of such a run counts, whatever it looks like. The runs of a block never ask.

Blocks go first. While one is imported or built, or the head moves, a request that has taken longer than 50 ms rests at the next of these places, for 2 s in all at most, since a client that catches up has one block right after the other. It holds no lock there, and no block waits for the snapshot that it reads. Its time goes on, so it still ends after 20 s. Short requests go on, and what the consensus client asks for never rests.

Some things are read once and then kept: 12,288 to 24,576 headers and as many hashes of older blocks (`pkg/live/notes.blood`), what the transactions of a block have paid (`Desk.tips`), 32 MB at most, and who has signed the transactions of a block that somebody has asked for (`Desk.senders`), 13 MB at most. The process of the public port asks for 64 headers at once as soon as somebody goes back from a block to its parent. So a search for logs that nobody has looks at one bloom filter in memory for each block, and `eth_feeHistory` reads the receipts of a block the first time only.

The others do it like this: Geth ends a call after 5 s and a batch after 30 s, or once its answers have 25 MB. Nethermind has 20 s for a request. Reth limits how many proofs and calls run at the same time. Here one limit of 20 s holds for all that a request asks for, also for a whole batch: what is left of the batch then gets the error.

One thing at a time happens to the node, so it is behind one lock. In front of it is what callers ask for most, behind a lock of its own that is held for a moment only (`pkg/live/front.blood`): the head, the last blocks that lead to it (at most 128, and 64 MB) with their receipts and the places of their transactions, and the pool. Whatever these can answer waits for no block. That is the block number, blocks, headers, receipts, transactions, logs, gas prices, `eth_syncing` and `getBlobs`. Whoever holds the lock in front never asks for the node's.

Most often the next head is the block that was run last. So the import hands it to the front with its receipts and the hashes of its transactions, and `forkchoiceUpdated` reads nothing of it from the database again. It writes the choice, but not a row for each transaction: `keep_house` adds those to the index within about 100 ms, and until then the front knows where they are. Whoever looks for a transaction that the front doesn't have waits until the index is complete. If the client is killed before, the next start completes it, since the index notes up to which block it goes (`pkg/live/index.blood`, checked against a model with branches and stops at any step). After four blocks without a pause, or for another branch, the choice itself brings the index up to date.

Balances, nonces, codes, slots, proofs, calls, estimates and new transactions don't ask for the node's lock either (`pkg/live/ask.blood`, `pkg/store/views.blood`). The database has a third, short lock, which is taken for one read, or for one block's batch. After each block the store keeps a snapshot of the database, and one of the head. Whoever asks for a state reads all of it at one snapshot, which stays for as long as that takes. So nobody sees half a block, and a block that runs keeps nobody waiting for longer than its batch takes. While one with 50 million gas was built and imported, 1,300 to 2,200 such questions took 13 ms at most on a laptop, and 3 to 6 ms on a server.

This is what it brought. A block of 50.3 million gas (KECCAK256 in a loop) is imported, while one client asks for a balance again and again, and another one makes a call. Both
versions took turns, 7 blocks each, on 28 December 2026. "Before" is commit `bee5354`, "after" `ae70202`. The laptop is an Apple M1 Pro, the server has 32 threads of an
Intel Xeon with 2.2 GHz and did other work beside.

| | Block | `eth_getBalance`: half, 99 %, longest | `eth_call`: half, 99 %, longest | Answers during one block |
|---|---|---|---|---|
| Laptop, before | 336 ms | 312, 328, 328 ms | 312, 328, 328 ms | 1 of each |
| Laptop, after | 353 ms | 0.1, 0.3, 2.0 ms | 0.1, 0.3, 1.9 ms | about 2,000 of each |
| Server, before | 662 ms | 642, 1,098, 1,098 ms | 642, 1,098, 1,098 ms | 1 of each |
| Server, after | 685 ms | 0.6, 1.4, 4.3 ms | 0.7, 1.4, 4.9 ms | about 1,000 of each |

Before, each question waited for the end of the block. Now the block takes 3 to 5 % longer while two clients ask without a pause.

Keeping the states of the last 128 blocks for other nodes (`85da7e3`) seemed to cost much at first: 793 small blocks in 25 s before, and 492 after. That was the machine, which had
other work the second time. In turns on the laptop, five runs of 10 s each, blocks in each run:

| Commit | Blocks in 10 s |
|---|---|
| `4f8d478`, before it | 414, 430, 438, 447, 448 |
| `85da7e3` | 355, 401, 424, 433, 453 |
| `2141936`, after it | 423, 435, 439, 443, 444 |

A block takes 2.0 to 2.1 ms with all three on the laptop, and 7.9 to 8.6 ms on the server.

- ethblood keeps 3 of these, or 128 if other nodes can connect to it, since the protocol asks for those.
- A state up to 128 blocks before a kept one comes from it and from what the blocks since then have changed. The nodes of the tries aren't among that. For a proof, those that differ are made in memory, and their root has to be the block's.
- Beyond that, the answer is an error, as with Geth. If a read fails, that is an error too, never a zero.
- What the blocks since then have changed is in ordered maps (`std.BTreeMap`), as are the accounts and slots of a trace, an access list and a simulation. Blood's usual map has no secret, so whoever writes a contract could choose slots that all share a place in it, and each look would go through all of them. Where there is a secret at hand, as for the hashes of transactions, `std.SecureMap` has it. An ordered map took 110 ms for the 384,000 slots of 128 very full blocks, the usual one 28 ms.

The ideas come from others: Geth finds a state by its root and lets readers of an old layer start again, Reth reads in one transaction of its database, and Nethermind lends out snapshots until the last reader has given them back.

A block that arrives is read, and its signatures are checked on all cores, before the node is locked. A moment after the head has moved, the database does its housekeeping, so that no block has to wait for that. It needs only the database's lock, and gives that up between its steps.

## Memory

What callers can ask for at once has a limit in bytes too, since a few logs can have more than thousands of others.

- **All long answers together** have 512 MiB (`rpc.MOST_HELD`). An answer is counted while it grows, and until it has been sent or its caller has gone. If there is no room, the request gets -32005 "too many long answers are on their way, try again later". Answers up to 64 KiB always find room.
- **An answer is there once.** It is written straight into the bytes that go out. Blood's HTTP server copies a usual answer twice, and forgets it as soon as it has copied it. So an answer of more than 1 MiB of the public port stays here, and the connection fetches 64 KiB whenever it has room. HTTP then sends it in chunks and closes the connection after it.
- **Proofs of older states** come two at a time. Their nodes are made in memory, which can take 250 MB for one.
- **Freed memory goes back** (`pkg/heap`). Blood tells glibc to keep all buffers up to 32 MiB in its heaps, and glibc has one for each thread. With 150 threads that had each written a long answer now and then, 5 GB stayed. Now there are as many heaps as cores that the client may use, but at least 4 and at most 16, and each gives back what is free at its end above 256 MiB. The client sets this itself, but only glibc has such settings (measured with glibc 2.39 on Linux). With another C library nothing is set, and nobody has measured the memory there. What is free in the middle of a heap stays there, and after some hostile blocks with many long codes that was 4 GB. So the client looks once a second, while no block is at work, and gives the system everything that nobody uses if it is more than 1 GB. That took 0.16 s for 1.5 GB on a server. A block that comes just then may wait for a part of it, and the blocks after that have to get new pages. With 147 real blocks the client had 750 MB at most, so there it never happens.

  | 24 callers of all kinds beside blocks (`tools/crowd.py`), on a server | `newPayload`, half under | Beside the callers | Memory at most |
  |---|---:|---:|---:|
  | 4 heaps, up to 256 MiB kept in each | 86 to 100 ms, mostly 88 | 85 to 100 ms, mostly 86 | 0.85 to 0.98 GB |
  | 4 heaps, buffers from 1 MiB on from the system | 92 to 109 ms, mostly 95 | 94 to 108 ms, mostly 95 | 0.55 to 0.66 GB |
  | 8 heaps | 84 to 94 ms | 82 to 91 ms | 0.99 to 1.27 GB |
  | 16 heaps (this is set with 16 cores or more) | 81 to 89 ms | 84 to 94 ms | 1.33 to 1.50 GB |
  | As glibc does it | 84 to 88 ms | 80 to 83 ms | 5.7 to 5.8 GB |

  28 December 2026, 2 to 8 runs of 50 blocks for each, by turns. A buffer that comes from the system has to be cleared page by page each time, which is what the second row pays for.

  More heaps are for the blocks of others: tasks that run transactions ahead make many small pieces, and with 4 heaps they wait for each other ([DESIGN.md](DESIGN.md#what-a-run-ahead-leaves)). Measured again on 29 December 2026 on a server with 32 cores where nothing else ran, two runs each in turns: with 16 heaps 64 and 65 ms beside the callers, 111 ms at most, and 1.57 and 1.65 GB; the version before, with 4 heaps, 65 and 67 ms, 109 ms at most, and 0.98 and 1.0 GB.

What one call takes at its peak beside what the client has anyway, on a server (`tools/crowd.py` has the figures for many callers):

| Call | Answer | Before | Now |
|---|---:|---:|---:|
| Two blocks of logs of 100 KB each (LOG0) | 24 MB | 76 to 189 MB | 41 to 44 MB |
| All logs, refused at 32 MiB | - | 71 to 98 MB | 63 to 68 MB |
| A full block with 2,857 transfers | 2 MB | 8 to 17 MB | 1 to 3 MB |
| Its receipts | 2.8 MB | 11 to 18 MB | 4 to 6 MB |
| A proof 120 blocks back | 0.01 MB | 119 to 251 MB | 120 to 153 MB |

"Before" grew with each of three calls, since the memory stayed. With four callers who ask for the two blocks of logs again and again, the whole client had 377 MB at most, and 398 MB with four who search all logs.

## Known gaps

- Logs and receipts for many WebSockets. Each gets a text of its own, and all receipts of a block with 2,857 transfers take about 20 ms for each. With 90 connections that want them, after blocks of that size that came one right after the other, the last one had its news 1.9 s after the head. Heads and transactions go first: somebody who only wanted headers had them 13 ms after the answer to `forkchoiceUpdated` at the median beside 90 connections with 32 subscriptions each, and 37 ms at most.
- Old proofs beside many callers. Two are made at once, and they rest while blocks are at work. With 24 callers who never stop and a block every 0.2 s, 18 of 44 proofs of a state 120 blocks back ran into the limit of 20 s, where nearly each of these blocks changes 2,200 slots of the same contract. One alone takes 2 s. With a block every 12 s, as on the main network, the blocks aren't the reason anymore, but the two places are: the client makes 0.4 to 0.5 of these proofs a second, however many ask. With one caller all 72 came in time, with 4 callers 110 of 111, with 8 111 of 139, and with 24 114 of 345. Since then only four wait, and whoever comes when they do hears at once that there are too many. Then all 119 that were taken had their answer in time beside 24 callers, and 164 were told to come again. `newPayload` took 98 to 109 ms at the median beside them, and 94 to 100 without them.
- A block still waits when more than 16 of them, or 64 MB, aren't on the disk yet. The client says so once on stderr. With syncs of 3 s and a block every 50 ms the longest answer took 3.0 s.
- 13 ms of a block that writes 2,200 new slots go into the database's table in memory (6,314 entries, 1 MB), and nobody can read there meanwhile. Making the batch takes 0.7 ms, and the write to the log 0.8 ms. The sync after the answer takes 7 ms (`bigstate writes`, on a server).
- The search for transactions that aren't among the last blocks, or nowhere at all, waits for the node.
- The trusted setup is there 2.6 s after the start. Until then, a transaction with blobs waits for it. No block needs it. The proofs of six blobs take 0.03 s then.
- Only networks that begin with Osaka. A genesis file with a later start of Osaka is refused.
- A fork that the genesis file names and this client doesn't know, such as `bogotaTime`: the client says so at the start, and from that time on a block isn't checked, so `newPayload` answers `SYNCING` and no payload is built. `eth_config` doesn't name such a fork, nor does the identifier that other nodes see.
- A block on an old parent moves the state back to it, however far that is, at about 4.5 ms for each block on a laptop. 1,200 blocks back and forward again work. -38006 for reorganizations that are too deep isn't used.

## Tests

```sh
blood test pkg/rpc pkg/live pkg/rpc_server pkg/blob_proofs

blood build enginetest.main -o enginetest
./enginetest fixtures/blockchain_tests_engine/for_osaka            # a release of execution-specs
./enginetest fixtures/blockchain_tests_engine_reorg/for_osaka

python apps/enginetest/example_states.py execution-apis/tests states.json
./enginetest --examples execution-apis/tests states.json

tools/drive.py ./ethblood                                           # about a minute
tools/beside-geth.py ./ethblood --seed 1 --blocks 40 --questions 300  # with Docker, some minutes
tools/news-beside-geth.py ./ethblood --seed 1                       # with Docker, about a minute
```

- The packages' own tests have round trips of headers, blocks and hex over random values, wrong requests of each kind, and 6,000 random requests over all methods, which may fail only with the codes that the specifications have.
- `enginetest` sends the official tests through the handlers as JSON, with the database on files in memory. After each test it compares the accounts and slots with the expected state, by `eth_getProof`, and checks the proofs against the state root. `--all` says why a test was skipped. A run requires at least one pass, no failures and no skips. Use `--max-skips N` to allow up to N known skips.
- `--examples` compares each answer with the one in execution-apis. The example chain begins before Osaka, and this client can't run those blocks. So Ethereum's specification in Python runs them first (`example_states.py`), and the client gets the changed accounts of each block, whose roots it checks.
- `tools/news-beside-geth.py` gives ethblood and Geth the same blocks and heads on many branches, and compares what filters and subscriptions tell, also in which order.
- Sixteen faults were put into the filters, the WebSockets, the page for Prometheus and what the public process keeps, one at a time: removed logs in the wrong order, any page let in, frames without a mask, news without a limit for who doesn't read, and others. The tests of the packages noticed 13 of them, and `tools/drive.py` the other three.
- `tools/listeners.py` measures `newPayload` and `forkchoiceUpdated` while many WebSockets are told of each block, and while they don't read.
- `tools/drive.py` starts the real program and talks to its ports. It builds blocks, changes branches, sends blobs, sends things that differ only in who has signed them (`signers`), plays a hostile caller, changes right requests at random, asks for old blocks and states, reads while a block with 50 million gas is built and imported, makes faults on purpose (`faults`), looks at what filters say over branches (`filters`), reads and doesn't read what WebSockets tell (`sockets`), compares the page for Prometheus with what has happened (`numbers`), and kills the client with SIGKILL.

`tools/network.py` and `tools/traffic.py` are for a network with real consensus clients, see below. [STATUS.md](STATUS.md) has the results.

## A private network with real consensus clients

```sh
tools/network.py make net ethblood/lighthouse/32 geth/teku/96 --ethblood ./ethblood    # execution client/consensus client/validators
tools/network.py start net
tools/network.py status net
tools/traffic.py send http://127.0.0.1:21545 1 trusted_setup.txt --seconds 600          # to ethblood, with key 1
tools/traffic.py send http://127.0.0.1:22545 11 trusted_setup.txt --seconds 600         # to Geth, with key 11
tools/traffic.py compare http://127.0.0.1:21545 http://127.0.0.1:22545
tools/network.py remove net
```

Each consensus client gets up to 3 processor cores (`--cores`), and `make` warns if the machine has fewer than all of them may want at once. [Below](#why-a-small-network-stays-split) is what happens with one.

This needs Docker and Python. `ethblood` has to be a program for Linux, and `trusted_setup.txt` is the one of c-kzg-4844. All containers and the network have names that begin with `ebl-`, and its ports are on 127.0.0.1 only: node N has JSON-RPC at 2N545, the Engine API at 2N551 and the beacon API at 2N052. With `make --second` another one can run beside it, with 3N545, 3N551 and 3N052.

The genesis comes from ethpandaops' generator, with the preset of the main network: Osaka and Fulu from the first block, BPO1 at epoch 1, BPO2 at epoch 6, no later fork, slots of 3 s. With `--amsterdam EPOCH`, Amsterdam and Gloas come in that epoch, and both changes of the blobs are there from the start. eth-rattle's client can be in it too (`rattle/lighthouse/32`, with `--rattle PROGRAM`). The fee recipient of a block (`0x…eb01`) tells which node has built it. The execution clients know each other, unless `make` gets `--alone`.

`send` makes 18 kinds of transactions: all five types, blobs with proofs, new contracts, precompiled contracts, reverts, too little gas, deposits, and requests to leave and to merge. `compare` asks both clients for the same things: each block, header and receipt as JSON and as bytes, logs, transactions, proofs, codes, balances, nonces, calls, estimates and the history of fees.

| Program | Image | Digest |
|---|---|---|
| Lighthouse | `sigp/lighthouse:v9.0.0` | `sha256:4f6d24df92686fcaabe0b8e16b84fbbfde652ceec9a3f9c77f835cb801cfb91b` |
| Teku | `consensys/teku:26.12.1` | `sha256:b93bd5ec93fe5726034fd76b81838a77ddd19b6cbe94e948b395fa8633c44673` |
| Lodestar | `chainsafe/lodestar:v2.1.1` | `sha256:daec22ea06bd00d254311dd90bb4cecad62f3e79003e0fcfb24c3afc21cd63db` |
| Geth | `ethereum/client-go:v1.17.12` | `sha256:0574f31f1fa9b8327b59eea5ec347c4d3e9ea9ec63e958c8ed0c7a2c9d0a31e2` |
| Genesis | `ethpandaops/ethereum-genesis-generator:6.2.15` | `sha256:64873c7e251f419a161e696138d4a7a6fa437797e0b3fc14200288c93c1b7a63` |
| Keys of the validators | `ethpandaops/eth2-val-tools:latest` | `sha256:8a14f58d4b3d299e1d0c9ae9480c52a3b15983120c086c5baa71430231e6727b` |
| Around ethblood | `ubuntu:24.04` | `sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09` |
| From 127.0.0.1 in a container to the machine | `python:3.14-alpine` | `sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193` |

### What a consensus client sends when ethblood is behind

Seen with Lighthouse v9.0.0:

| What happened | What it sends | What ethblood needs |
|---|---|---|
| ethblood was away for a while, and its folder is still there | Each block that was missed, in order | Nothing else |
| ethblood's folder is lost | Only the new blocks. It never sends the old ones again, stays optimistic, and its validators do nothing | Other nodes to fetch from |
| Both start late with empty folders | No block up to the finalized one, only choices of the head | The same. Or Lighthouse with `--disable-optimistic-finalized-sync`, which sends all blocks |

With Geth as a peer, ethblood recovers from all three by itself, behind Lighthouse and behind Teku. (For Teku, the last one wasn't tried.) With no peer it stays behind in the last two, and answers `SYNCING` all the time. With that option and no peer it was at the head again after about 12 seconds, 124 blocks.

When both folders were lost, the validators have to wait until the consensus client has caught up. Otherwise they make a block on the first one, and the other nodes break off the connection.

### Kills, cuts and memory over 90 minutes

```sh
tools/network.py make net ethblood/lighthouse/32 ethblood/teku/32 ethblood/lighthouse/0 geth/lighthouse/32 --slot-ms 6000 --ethblood ./ethblood
tools/network.py start net
tools/long-run.py net trusted_setup.txt --seconds 9000 --seed 10
```

`long-run.py` kills clients, cuts nodes off and has one begin with nothing, one after the other, while transactions go to all nodes. After each event it waits until all have the same head. On 29 December 2026 it did this 30 times in 92 minutes, over 735 blocks with 37,802 transactions, 4,773 blobs and 48,664 logs, and node 3 was never killed. All 735 blocks were compared between Geth and each ethblood afterwards, with proofs, calls and traces for the newest ones: no difference.

| What happened | How often | Until all agreed |
|---|---:|---|
| ethblood killed for 1 to 20 s | 8 | 6 to 21 s |
| Both clients of a node killed for 15 or 40 s | 4 | 20 to 24 s |
| A node cut off for 60 to 150 s | 10 | 6 to 28 s, and three times longer: 117 s with one core for Teku, 111 s since Lighthouse had no peer (see [below](#why-a-small-network-stays-split)), and 67 s when the machine had five times as much to do as it can |
| Cut off and killed meanwhile | 5 | 10 to 22 s |
| Both clients of a node begin with nothing | 3 | 184 s, 673 s, and not within 900 s, which ended the run |

The last row is Lighthouse's own time. From the first block it checks the columns of all blobs since then, 128 for each block, so it takes longer with each round. It got one block after the other as it had checked them, and three minutes after the run had ended, it was at the head. Since then `long-run.py` gives it the final state of another node as a start, as most people do, from the second round on.

The two ethblood that build blocks left a branch for another one 9 and 15 times, with up to 18 blocks, and Geth 3 times. The longest `newPayload` of node 3 took 133 ms in 759 calls, of the other two 154 and 188 ms, and of Geth 332 ms, on a machine with up to eight times more to do than it has cores. A second caller asked both ports of node 3 every half second, and the longest answer took 256 ms.

Node 3 needed 150 MB after 11 minutes, 213 after 31, 242 after 61, and 249 after 81 and 91. Geth needed 148, 211, 270, 330 and 317. `tools/memory.py` goes on from there with one ethblood and 40,000 small blocks in 24 minutes, as many as in five days. It got to 150 MB after 6,000 blocks, mostly since the database holds up to 128 MB of what is new before it writes a file. Then it grew more slowly, to 192 MB after 20,000 blocks, 217 MB after 40,000 and 229 MB after 60,000. With empty blocks it had 172 MB after 40,000 and stayed below 200 from there to 150,000. What still grows has limits: the hashes of the newest state's trie (up to four million nodes), and notes about old blocks for searches and fees (48 MB at most, [LIMITS.md](LIMITS.md#blocks)).

### Over the fork to Amsterdam

```sh
tools/network.py make net ethblood/lighthouse/22 geth/lighthouse/21 rattle/lighthouse/21 ethblood/lighthouse/0/snap/40 \
    --amsterdam 4 --slot-ms 6000 --gas-limit 150000000 --ethblood ./ethblood --rattle ./rattle
tools/network.py start net
tools/fork-run.py net trusted_setup.txt --first 1 --kill-in-first 1 --anew 4 --minutes 66 --trouble
```

Lighthouse 9.0.0 and Lodestar 2.1.1 know Gloas, the consensus side of the fork. `fork-run.py` sends transactions to all nodes before, during and after the fork: 18 kinds as above, and with the fork those with new prices, calls that make new state, and codes of the new largest size if the gas limit has room for one (150 million). It lets a chosen node build the first block (`--first`), kills a client right before the fork (`--kill-before`) or in its first block (`--kill-in-first`), cuts a node off across it (`--cut`), and has a node begin with nothing, so that its state sync starts before the fork and ends after it (`--anew`). A listener in each node's box notes each answer of the Engine API. If a client calls a block invalid, all containers stop at once and nothing is deleted.

What came of it on 29 December 2026, with ethblood, Geth 1.17.12 and eth-rattle v0.3.1, each behind Lighthouse, and a second ethblood that only follows:

| Run | Who built the first block of Amsterdam | What happened to the others | Blocks compared, of those in Amsterdam |
|---|---|---|---:|
| 1 | Geth | Nothing | 103, 40 |
| 2 | ethblood: 164 transactions, 21 blobs | A state sync from a block before the fork to one after it, over a line of 20 KB/s | 215, 88 |
| 3 | eth-rattle | ethblood killed 2 s before the fork, answers again after 1.1 s. The other ethblood killed in the first block, after 0.8 s | 125, 62 |
| 4 | Geth | ethblood cut off from 2 slots before the fork to 8 after it. All agreed after 4 s | 131, 68 |
| 5 | eth-rattle, on a branch of its own while it was cut off. The others had to leave their first block for it | All agreed after 18 s | 121, 58 |

No client called a block invalid that another one had built. In all runs together, ethblood and Geth said the same of each block, header, receipt, log, proof, call, estimate and trace that `traffic.py compare` asked for, but for the gas of a call that uses up all it gets, since both have other limits if nobody names one. The access lists of Geth and eth-rattle are the same bytes, and they fit the hashes in the headers. At that time ethblood kept no lists.

These two runs came after it, on the same day, with the lists:

| | 66 minutes after the fork, the four nodes from above | Ethblood behind Lodestar 2.1.1 and behind Teku 26.12.1, and Geth behind Lighthouse, 25 minutes after the fork |
|---|---|---|
| First block of Amsterdam | ethblood: 184 transactions, 21 blobs. It was killed in it and answered again after 1.9 s | ethblood behind Lodestar, killed in it, 0.8 s |
| What happened | 6 kills, two of them during a cut, and 3 cuts. Node 4 began three times with nothing: 58 s before the fork, and 16 and 37 minutes after it | 2 kills and 1 cut. The validators of Geth's node stood still for half a minute, by a fault of the tool |
| Until all agreed | 4 s after the fork, then 4 to 10 s. It took 49 s after both clients of a node were killed | 4 s after the fork, then 4 to 8 s |
| Blocks compared with Geth afterwards | 775 of node 1: 24,997 transactions, 3,690 blobs, 28,940 logs. No difference | 387: 13,948 transactions, 2,034 blobs, 17,374 logs. No difference |
| Built by ethblood, Geth and the third one | 259, 255, 261 | 125, 128, 134 (Lodestar, Geth, Teku) |
| Access lists, against each other and the headers | 634 blocks: ethblood, Geth and eth-rattle have the same bytes. 552 lists were hashed, and all of them fit | 251 blocks, the same in all three. 209 hashed, all fit |
| Payloads of final blocks from the consensus clients, which delete them and ask the execution client again | All of 95 that were asked for, from each of the three nodes | All of 188, from Lodestar and Lighthouse |
| Longest `newPayload` | ethblood 255 ms, Geth 383, eth-rattle 338 | ethblood 40 and 41 ms, Geth 153 |
| Slots without a block in the chain, after the fork | 32: 6 since the tool held validators back so that ethblood had the first block, 7 of ethblood's, 6 of Geth's, 13 of eth-rattle's, nearly all of them during cuts and kills | 9 in the whole run: 3 of ethblood's behind Lodestar, 1 of Geth's, 5 of ethblood's behind Teku |
| Memory | ethblood 175 MB after 10 minutes, 198 after 21, and 231 at the end, 16 minutes after a kill. Geth 175, 224, and 373 at the end, after 70 minutes without one | ethblood 173 after 20 minutes, 185 after 30. Geth 224, 277 |

The first of these two ran once more for 30 minutes after the fork, with the newest programs of that day. Node 1 was killed in the first block of Amsterdam, which it had built, and 5 minutes later, and cut off once. eth-rattle's node was killed once, and killed and cut off once. Node 4 began anew 58 s before the fork and 16 minutes after it. All agreed 4 to 8 s after each. 423 blocks of node 1 and 457 of node 4 with up to 17,758 transactions: no difference to Geth, no block called invalid. The longest `newPayload` of node 1 took 123 ms, of Geth 215, of eth-rattle 238. Node 1 took more memory than before, 364 MB 21 minutes after a kill against 198, since the client lets glibc have 16 heaps now, not 4 ([Memory](#memory)). Geth had 378 MB after 40 minutes.

Then node 1 got the program in which the transactions of a block run ahead by its access list ([AMSTERDAM.md](AMSTERDAM.md)). 94 blocks with 2,547 transactions, and it was killed twice: no difference.

No client called a block invalid. Four things from these runs that aren't ethblood's, or were:

- **A Lighthouse that starts before the first slot never looks for its execution client again.** It starts the task for that only if the clock is past genesis (`beacon_node/client/src/builder.rs`, version 9.0.0). If such a node has no validators, one lost connection is enough: it stays "execution engine offline" for good, until Lighthouse starts again. So `long-run.py` starts those Lighthouses once more after the first slot.
- **A slow line.** Only what ethblood gets from other execution clients goes over it. Its Lighthouse isn't held up, and got more than 1 GB in each of the last two runs below. Over 40 KB/s node 4 took 18 minutes to come back, with help: its own limits for an answer ended the connection to each peer after half a minute. Since `df458e5` it comes back by itself: in the same network two hours later, with a state of about 124,000 slots, it was at the head after 517 s, and no connection ended. The 1,006 blocks from before the state took another 19 minutes, and each connection ended once a minute meanwhile, since the questions for them are still too large for such a line. Then all of them were there with their lists, and Lighthouse got the payloads of all 1,088 final slots with a block from this node, too. With 200 KB/s they were there within a minute ([NET.md](NET.md)). Then it got faster in three steps, with one run for each:

  | Over 40 KB/s | `f1aab16`, on a machine with too much to do | `93c1bd5` | With the three corrections below |
  |---|---:|---:|---:|
  | The state is whole after | 574 s | 427 s | 227 s |
  | From there to the head | 354 s | 26 s | 2 s |
  | Blocks from before the state, and how long they took | 499 in 724 s | 878 in 460 s | 1,115 in 440 s |

  No connection ended in these three, and after the last one all 1,285 blocks of node 4 with 21,250 transactions were the same as Geth's. The trace of the second run showed the line full for more than two minutes, while only a fifth of what came was new slots: what is late was asked for once more, also if it had come meanwhile, and the copy could be copied again. A node that was fast once kept that speed, and so got many small questions, which are 40 percent proofs. And for a few missing blocks the client asked for 512 headers, again with each new block. That third one is probably why the first run took 6 minutes to the head, but it had no trace. What came to main after the third run also counts small answers that take a second or longer for the speed of a node. That is tested in memory only.
- **Weights, not faults.** Once three nodes left ten blocks for the branch of the one that had been cut off, and I looked for a fault there. By then both had about as many votes, 11 against 12 at most, since each validator votes once in an epoch. So the consensus clients had chosen, and all execution clients followed.
- **A start from another node's final state** works with Lighthouse, Lodestar and Teku (`network.py go NET N cl --checkpoint`), with both folders empty: all were at the head after 27 to 140 s. ethblood then fetches the old blocks with their lists from the others, so its consensus client gets the payloads of those, too.

### Why a small network stays split

If one of four nodes is cut off for a minute or two and comes back, all agree again after 4 to 30 s. It didn't start like that. In the first runs it took two to eight minutes, or never happened, and each time the consensus clients and the limits of my own network were the reason. With only a few nodes there is nobody else to hear a block from. ethblood answered all the while: a second caller on the port of the Engine API had each answer within 13 ms while Lighthouse said that this port had timed out, and a listener on the line saw no call longer than 0.3 s.

| What was seen | The reason | What `tools/network.py` does |
|---|---|---|
| Two Lighthouses are connected and never hear each other's blocks. `libp2p.log` says "too many subscriptions per request" | Around a fork Lighthouse has the topics of the old and the new one, and it takes no more than those of two forks from others. With three forks at once, a node that connects again is over that | It has at least four epochs between two forks |
| After a cut Teku says "Unable to import blocks: DATA_NOT_AVAILABLE" for minutes. Lighthouse says "system resources may be overloaded", needs minutes for 60 blocks, and calls the Engine API timed out | Each had one core at most. With 15 blobs in a block, checking the columns of all missed blocks takes more than that. After a limit of three cores, both were at the head within 13 seconds, and Teku needed 20 s for the next cut instead of 117, 480 and 482 | It gives each consensus client three cores (`--cores`), and warns if the machine doesn't have them. All of them together seldom use more than six |
| Teku has one peer left, or none, and says goodbye with "Bad Score" to whoever comes | One large fault is enough, such as columns that a node doesn't have in time, and Teku bans it for 12 hours | It makes all others fixed peers of Teku (`/teku/v1/admin/add_peer`), which are never banned |
| Lighthouse has no peer for more than a minute after a cut of 150 s | It lost all of them, and its search, every 30 s, finds nobody at first | It makes all others fixed peers of Lighthouse (`/lighthouse/add_peer`), which it calls by itself |
| Lighthouses on two branches with the same height, more than 32 blocks long. They ask for a parent again and again, and give up | Lighthouse goes back 32 blocks for unknown parents. It fetches longer ranges only from nodes that are 32 slots ahead | Nothing. So no cut may last longer than about 25 slots |

With `make --scores` there are no fixed peers, and Lighthouse and Teku judge others as they do by themselves.
