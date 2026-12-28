# Engine API and JSON-RPC

```sh
blood build ethblood.main --lto full -o ethblood
./ethblood --genesis genesis.json --folder data --jwt-secret jwt.hex
```

This starts the client on a network that begins with Osaka. The genesis file has Geth's format, and `apps/ethblood/dev-genesis.json` is an example. It listens on 127.0.0.1 only: port 8551 is for the consensus client (`--engine-port`), port 8545 for everybody else on this machine (`--port`). If there is no file with the secret, one is made that only its owner can read. `--gas-limit` is what the blocks that it builds aim at, 60 million if it isn't given. `--import FILE,FILE` runs the blocks of files before the ports open, as RLP one after the other. What is wrong in them is said on standard error and left out.

A block whose parent isn't here gets `SYNCING`. Once `forkchoiceUpdated` names it or one after it, the client fetches what is missing from other nodes, see [NET.md](NET.md#in-the-client).

## Packages

| Package | What it does | Access to the host |
|---|---|---|
| `pkg/rpc` | Requests, answers and all methods. Reads a chain only through the service `rpc.Chain` | none |
| `pkg/live` | `rpc.Chain` on `pkg/chain` and `pkg/store`: the head, an index of transactions, calls, proofs, the pool | files |
| `pkg/blob_proofs` | Checks the proofs of blobs for the pool, with c-kzg-4844 | files, native code |
| `pkg/rpc_server` | The two ports: tokens, limits, HTTP | network, clock |
| `apps/ethblood` | The program | all of these |
| `apps/enginetest` | Official tests and examples through `pkg/rpc` and `pkg/live` | files, native code |

`rpc.Chain` names blocks by their hashes, never by "latest", so an answer stays right while the head moves. The tests of `pkg/rpc` put a small scripted chain behind it. All others use the real database, on files in memory or on the disk, so there is no second chain that could behave in its own way.

## Methods

Engine port, with a token:

- `engine_newPayloadV1` to `V5`, `engine_forkchoiceUpdatedV1` to `V4`, `engine_getPayloadV1` to `V6`
- `engine_getPayloadBodiesByHashV1` and `V2`, `engine_getPayloadBodiesByRangeV1` and `V2`, `engine_getBlobsV1` to `V4`
- `engine_exchangeCapabilities`, `engine_getClientVersionV1`
- the `eth_` methods that the Engine API asks for: `blockNumber`, `call`, `chainId`, `getCode`, `getBlockByHash`, `getBlockByNumber`, `getLogs`, `sendRawTransaction`, `syncing`

Each version takes only the forks that the specification gives it, and answers -38005 to others.

Public port, without a token:

- `eth_`: `accounts`, `baseFee`, `blobBaseFee`, `blockNumber`, `call`, `chainId`, `estimateGas`, `feeHistory`, `gasPrice`, `getBalance`, `getBlockByHash`, `getBlockByNumber`, `getBlockReceipts`, `getBlockTransactionCountByHash`, `getBlockTransactionCountByNumber`, `getCode`, `getHeaderByHash`, `getHeaderByNumber`, `getLogs`, `getProof`, `getRawTransactionByHash`, `getStorageAt`, `getStorageValues`, `getTransactionByBlockHashAndIndex`, `getTransactionByBlockNumberAndIndex`, `getTransactionByHash`, `getTransactionCount`, `getTransactionReceipt`, `getUncleCountByBlockHash`, `getUncleCountByBlockNumber`, `maxPriorityFeePerGas`, `sendRawTransaction`, `syncing`
- `net_`: `listening`, `peerCount`, `version`
- `web3_`: `clientVersion`, `sha3`
- `debug_`: `getRawBlock`, `getRawHeader`, `getRawReceipts`, `getRawTransaction`

The newest version of each is for Amsterdam, which this client can't run yet ([AMSTERDAM.md](AMSTERDAM.md)):

- `engine_newPayloadV5` says `INVALID` for what is certainly wrong before a run, and otherwise `SYNCING`. It never says `VALID`. A block that was refused isn't remembered, so it is `SYNCING` as the head, and so are those that come after it.
- `engine_forkchoiceUpdatedV4` gives no `payloadId`, since no block of Amsterdam can be built. It checks `custodyColumns`, and nothing uses them.
- `engine_getPayloadBodiesBy…V2` always has null as `blockAccessList`.
- `engine_getBlobsV4` works, also before Amsterdam. The pool has whole blobs only, so no single cell is ever missing. Cells 64 to 127 are computed when asked for, outside of the node's lock: 4 ms for a blob on the test machine, so 82 ms for the 21 of a full block and 0.5 s for the 128 that one call may ask for. The call has a limit of 1 s, and this is one thread's work.

Not there: `eth_config`, `eth_createAccessList`, `eth_simulateV1`, `eth_capabilities`, filters and subscriptions, `debug_trace*`, `txpool_*`, `testing_*`, WebSocket.

## What the client says about a block

| Status | When |
|---|---|
| `VALID` | The block was run on its parent's state, and everything in its header came out |
| `INVALID` | It breaks a rule, or its parent is invalid. `latestValidHash` is the last valid block before it, or `null` if the payload itself is wrong: its hash, a transaction that can't be read, or other hashes of blobs |
| `SYNCING` | Its parent isn't here, or this client can't check it: `chain.NotChecked`, such as a contract that the EVM lacks |
| `ACCEPTED` | Never with `pkg/live`, which runs each block whose parent is here, also on other branches. `pkg/rpc` has it for a chain that puts such blocks aside |

A block that wasn't checked can't become the head either: `forkchoiceUpdated` answers `SYNCING`. A call that would need a missing contract fails with "not checked: ...".

A block to be built is only noted at `forkchoiceUpdated`, and built at the first `getPayload`, so it has all transactions that came until then. A second `getPayload` gives the same block. The last 16 orders are kept.

## Transactions that wait

A transaction with blobs has to come with its blobs, commitments and 128 proofs for each blob (version 1 of EIP-7594). The commitments are compared with the hashes in the transaction, and the proofs are checked before it gets into the pool. A block that is built takes the blobs along in `blobsBundle`. Used blobs stay for a while, for `getBlobs` and in case their block doesn't count in the end.

The pool forgets everything when the client stops.

## Limits

Callers may be hostile. What goes beyond a limit gets an error, and the client goes on.

| What | Public | Engine |
|---|---:|---:|
| Connections | 128 | 32 |
| Bytes of a request | 5 MiB | 128 MiB |
| Requests in a batch | 100 | 100 |
| Bytes of the answers to a batch | 128 MiB | 256 MiB |

| What | Limit |
|---|---:|
| Time for a whole request to arrive, between two pieces, and to send the answer | 60 s, 10 s, 30 s |
| Depth of JSON | 16 |
| Age of a token, either way | 60 s |
| Gas of a call | 50 million |
| Blocks that a call, balance, slot or proof may lie before the head | 128 |
| Runs, and their gas, for one request | 1,000 and 2 billion |
| Slots in one proof | 1,024 |
| Blocks and logs for `eth_getLogs` | 20,000 and 100,000 |
| Blocks in `eth_feeHistory`, and of bodies in one answer | 1,024 |
| Hashes in `engine_getBlobs` | 128 |
| Transactions that wait, and those of one account | 4,096 and 64 |
| Bytes of a transaction without its blobs | 128 KiB |
| Blobs that wait | 128 |

The gate looks at the head of a request before its body is read. It wants the path `/`, the method `POST`, a JSON type, and a `Host` that is an address or `localhost`. The last two keep out pages in a browser on the same machine, also if they give their own name the address 127.0.0.1.

The limit on runs is there because the EVM can't ask for state while it runs, so a call runs again for each thing that it finds on its way ([DESIGN.md](DESIGN.md)). Once that is solved, the limit can go.

## What comes from Blood and what doesn't

| Need | Used | Written here, and why |
|---|---|---|
| HTTP | `pkg/http`: its parser, reactor, limits and `HeadGate` | The loop around it. No ready `serve` takes a `HeadGate`, and the token has to be checked before the body is read |
| Paths and methods | | In the gate. A reactor with a single route hands on every path and every method |
| JSON | `std.json`: views to read, `Writer` to write | Reading of quantities, hashes and byte strings, with the exact rules of the Ethereum APIs |
| JSON-RPC 2.0 | `pkg/jsonrpc`: requests, batches and errors | The loop over a batch. Its `Server` takes a handler without access to services, and has no limit on the answers |
| HMAC, SHA-256, comparison in constant time, Base64 | `std.crypto`, `std.enc` | Reading the token: `alg` has to be HS256, and `iat` is the only claim that counts |
| Time, sockets, files, locks | `std.sys`, `std.sync` | nothing |

`"params": null` is refused with -32600, since JSON-RPC 2.0 allows only a list or an object there. Some clients take it as an empty list.

## Known gaps

- One lock is around the whole node. Reads wait while a block is imported, and the other way round. An older block's proof moves the state back and forward again under that lock.
- The first transaction with blobs loads the trusted setup, which takes about 1.7 s. Only that transaction waits for it. After that the proofs of six blobs take 0.03 s. The EVM's contract has a setup of its own, so it is in memory twice.
- The safe and the finalized block aren't kept over a restart. The consensus client sends them again with its next `forkchoiceUpdated`.
- Only networks that begin with Osaka. A genesis file with a later start of Osaka is refused.
- A block on an old parent moves the state back to it, however far that is, at about 4.5 ms for each block on a laptop. 1,200 blocks back and forward again work. -38006 for reorganizations that are too deep isn't used.

What this part needs from others: state that the EVM asks for while it runs (core).

## Tests

```sh
blood test pkg/rpc pkg/live pkg/rpc_server pkg/blob_proofs

blood build enginetest.main -o enginetest
./enginetest fixtures/blockchain_tests_engine/for_osaka            # a release of execution-specs
./enginetest fixtures/blockchain_tests_engine_reorg/for_osaka

python apps/enginetest/example_states.py execution-apis/tests states.json
./enginetest --examples execution-apis/tests states.json

tools/drive.py ./ethblood                                           # about 40 seconds
```

- The packages' own tests have round trips of headers, blocks and hex over random values, wrong requests of each kind, and 6,000 random requests over all methods, which may fail only with the codes that the specifications have.
- `enginetest` sends the official tests through the handlers as JSON, with the database on files in memory. After each test it compares the accounts and slots with the expected state, by `eth_getProof`, and checks the proofs against the state root. `--all` says why a test was skipped.
- `--examples` compares each answer with the one in execution-apis. The example chain begins before Osaka, and this client can't run those blocks. So Ethereum's specification in Python runs them first (`example_states.py`), and the client gets the changed accounts of each block, whose roots it checks.
- `tools/drive.py` starts the real program and talks to its ports. It builds blocks, changes branches, sends blobs, plays a hostile caller, changes right requests at random, and kills the client with SIGKILL.

[STATUS.md](STATUS.md) has the results.
