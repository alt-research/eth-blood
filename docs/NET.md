# Other nodes

How eth-blood finds other nodes and what it exchanges with them: devp2p with RLPx, discovery v4, `eth/69` to `eth/71` and `snap/1`.

`apps/ethblood` uses it: [in the client](#in-the-client) says how, and with which options. `apps/peer` is a node with its chain in memory, to try all of it against other clients.

| Package | What it has |
|---|---|
| `pkg/keys` | AES in counter mode, sealed messages (ECIES), and `keys.Curve`, an interface for what a node does with its key |
| `pkg/curve` | `keys.Curve` for real nodes, on libsecp256k1 |
| `pkg/testcurve` | `keys.Curve` on the EVM's own curve code. Only for tests, since its steps depend on the key |
| `pkg/wire` | Everything that has a form on the wire: handshake, frames, Hello, node records, packets of discovery, fork identifiers, messages of `eth` and `snap`. It does no input or output |
| `pkg/net` | The node: whom it calls, what it answers and asks, all limits, the sockets and the tasks |
| `pkg/peers` | The client's own chain among other nodes: what they get, what is fetched, and who goes first |
| `apps/peer` | The node to try things with |

## How a node works

`net.Node` is a machine without any input or output. It gets bytes, the time and finished work, and gives bytes, calls to make, work to do and news. `net.Table` does the same for discovery. So tests run whole towns of nodes in memory, with the same result every time.

`net.Host` has the sockets. One task waits for all of them at once, and moves the bytes. `Host.run` starts other tasks beside it, with Blood's `scope`, for work that takes longer: answers, checks of answers, blocks, transactions. No connection waits for such work, and all tasks have ended when `Host.run` returns. Work for one connection stays in its order.

Clock, random numbers, sockets, the curve and the chain are services, so a test can put its own in place of each.

A program provides these, once at its start:

```
provide { std.sys.Host, std.tasks.PoolTasks, std.os.Libc, secp256k1.Native, curve.Native, net.Callers.Live } {
    // ...
    let h = net.Host.open(own, move plan)?
    provide { YourChain(...), YourGuide(...) } { h.run(4)? }
}
```

- `net.Chain` is what the node asks about blocks, states and transactions. `pkg/net/memory.blood` is a simple one in memory.
- `net.Guide` is called at least ten times a second with the node. There a program reads its news (`h.node.news`), says which block to fetch (`h.node.want_block`), asks questions (`h.node.ask`), tells of new transactions (`h.node.tell`), and says when to stop.
- The program needs `allow_ffi: true` for `curve` and `secp256k1`, and the library from `tools/get_secp256k1.sh`. Before a build: `export LIBRARY_PATH="$PWD/.native/secp256k1"`.

`apps/peer/main.blood` has all of this in one place.

## What it speaks

- **RLPx** with the handshake of EIP-8, and with version 5 of the basic protocol, so with Snappy. An older handshake without EIP-8 is refused.
- **`eth/69`, `eth/70` and `eth/71`**, the highest that both know. Status, headers, bodies, receipts (from 70 on also in parts), announced and asked transactions with their blobs, and the range of blocks. From 69 on, blocks aren't announced any more. `eth/71` can ask for access lists. This node has none and says so. Geth offers 72 too, and this node doesn't.
- **`snap/1`**, all four questions, both ways. Each answer is checked against the root of the state with its proofs.
- **Discovery v4** with node records (EIP-778, EIP-868). The records have the fork identifier (EIP-2124), so that nobody calls a node of another chain. Discovery v5 is left out.

Blocks are fetched from the wanted one back, by hash. So nobody can make this node keep headers that don't lead to a block that its user has asked for. Bodies follow from the oldest block on, from several nodes at once.

Transactions are only announced, never sent unasked. This node asks one of those who have a transaction, and the next one only if that one doesn't give it.

## In the client

```sh
ethblood --genesis genesis.json --folder data --jwt-secret jwt.hex \
    --listen 0.0.0.0:30303 --public 203.0.113.5 --peers enode://..,enode://.. --bootnodes enode://.. --discovery on
```

| Option | What it does | Without it |
|---|---|---|
| `--listen ADDRESS:PORT` | Where other nodes can call | 127.0.0.1, at any free port: nobody outside this machine |
| `--public ADDRESS` | The address that others hear, if it isn't the one of `--listen` | The one of `--listen` |
| `--peers NODES` | Nodes to stay connected with | None |
| `--bootnodes NODES` | Looks for nodes, beginning with these | None |
| `--discovery on` | Looks for nodes, beginning with those that it knows from before | It looks for none |
| `--admin on` | `admin_addPeer` names more nodes to stay connected with | It is refused, since everybody who reaches the port could let the client call any address |

At 127.0.0.1 it talks only to nodes on the same machine, and at a private address, or 0.0.0.0 without `--public`, also to those in private networks. With a public address it calls private ones only if `--peers` names them.

`node.key` in the folder is the node's key, which only its owner can read, and `nodes.txt` has up to 100 nodes that have answered. So a node is the same after a restart, and finds others without anybody's help. `admin_nodeInfo` gives its name, `admin_peers` the connected nodes, and `eth_syncing` and `net_peerCount` have real numbers.

### Blocks that are missing

The consensus client names a head with `forkchoiceUpdated`, and it isn't here. Then the client answers `SYNCING` and fetches: headers from that head back to a block that it has, then bodies, and it runs the blocks in order. Every block runs in the same way as one of the consensus client, so nothing is ever called valid that wasn't run.

- Payloads whose parents are missing wait in memory, up to 64 blocks or 64 MiB. What is fetched is the block before the first of them. So the newest block needs no other node that has it already.
- `newPayload` alone fetches nothing. A payload that nobody makes the head could be anything.
- If a newer head is named meanwhile, that one counts. What is fetched already is of use for it, also on another branch.
- On the way, the head goes along every 32 blocks. After a crash, the client goes on from there.
- When the wanted block is here, the last `forkchoiceUpdated` is weighed again, by the same rules as one that comes just then. The next one gets `VALID`.
- If a block on the way is invalid, the head that was named is `INVALID`, with the last valid block. If this client can't check one, the answer stays `SYNCING`.
- A node that gives an invalid block has to go, and so does one that says three times that it lacks blocks before one that it gave. One that doesn't answer for 4 seconds is passed over, and asked again only if there is no other.
- If no node has the block for a minute, it is given up and wanted again 2 seconds later, for as long as the consensus client wants it.

Transactions are taken only while no block is missing, since before that nobody can say whether they are of use.

### Parts of states

Other nodes get the states after the last 128 blocks that this client has run, with `snap/1`. `Store.remember` takes a snapshot of the database after each of them, so the database keeps what later blocks write over for as long. That is only so if other nodes are expected: with `--listen`, `--peers`, `--bootnodes`, `--discovery on` or `--admin on`. `pkg/store/ranges.blood` reads from there. Each node of a trie is compared with the hash that the one above it names before it goes out, so a fault on the disk never becomes a wrong answer.

What it costs, with blocks that each change 500 of 1,200 accounts and 8 slots in each of those, 220 blocks, two runs of each in turns:

| | Without | With 128 states |
|---|---|---|
| Median for `Store.put` | 411 and 410 ms | 440 and 444 ms |
| Housekeeping between blocks, all and longest | 10.6 s, 1.4 s | 19.9 and 21.1 s, 4.0 and 4.5 s |
| Database afterwards | 292 MB | 635 MB |

Beside six nodes that ask for all blocks, receipts and a whole state, a small block with its choice as head took 7 to 8 ms in the median, as without them.

Snapshots don't outlive the program. After a restart there is only the state after the head, and the others come back with new blocks.

### Who goes first

`live.Node` has one lock, and a block holds it while it runs. Geth, Reth, Nethermind and Erigon read their databases beside a writer, so nobody waits there. eth-rattle has one lock as well, and lets the consensus layer go before everybody else. This client does it like eth-rattle, with more in memory:

1. The task that has the sockets never asks the chain. What it needs at once is on a desk (`pkg/peers/desk.blood`) with a lock of its own: the head, the hashes of the last 1,024 blocks, and what the pool has.
2. Answers about the last 128 blocks come from there too, up to 64 MiB.
3. Older things are read from the chain by one task at a time, one thing for each time the lock is taken. So a payload waits for at most one such read.
4. Blocks that were fetched, and transactions from others, wait while the consensus client wants something. The signature and the proofs of blobs are checked before the lock is taken.

## Everything from outside is hostile

All numbers are in [`limits.blood`](../pkg/net/limits.blood), each with its reason. The most important ones:

| What | Limit |
|---|---|
| Connections | 50, of which this node opens at most 25, and 32 more that haven't said yet who they are, for at most 10 seconds |
| Connections with one network (256 addresses, or a /32 of IPv6) | 10 |
| Calls from one address | One in 30 seconds |
| Before both have said that they are on the same chain | 2 KiB for a message |
| A message that comes unasked | 1 MiB, also after it is unpacked. 10 MiB while a question waits for its answer |
| Unasked bytes from one node | 16 MiB at once, and 2 MiB a second after that. Then nobody reads from it for a while |
| Questions of one node | One after the other, and 16 that wait. Then nobody reads from it |
| An answer | 2 MiB, then it ends. Never above 10 MiB |
| Bytes that a node doesn't take | No new answer above 1 MiB, and the end after 20 seconds |
| Transactions that this node wants | 16,384, and 4,096 of one node |
| Transactions that can't be right | The third one ends the connection. Whoever sends mostly refused ones has to pause |
| Headers on the way to a wanted block | 100,000, and 64 MiB of bodies that wait |
| Packets of discovery | 64 a second from one address, 2,000 from all |

More rules that aren't numbers. Most are from faults that audits of eth-rattle have found:

- The answer to a ping counts only from the address that the ping went to. Nobody gets more than a short answer before that, so this node can't be used to flood others.
- A question of discovery brings at most 16 nodes, and a stranger never takes the place of a node that answers.
- This node believes its own address only if nodes in three different networks see it there.
- Addresses of private networks, of this machine and for special uses are never called because somebody else named them.
- The length of an unpacked message is checked before it is unpacked.
- Names of other clients are cleaned before they get into news.

## Secrets

A node's key is used for signatures and shared secrets. Both are done by **libsecp256k1**, whose steps and memory places don't depend on secrets. `pkg/curve` and `vendor/secp256k1` bind it. `vendor/secp256k1` is a copy from eth-cl-blood at the commit in `vendor/secp256k1.commit`, and `tools/secp256k1.sh check` compares the two.

`keys.Curve.is_safe` says whether an implementation keeps secrets. With `pkg/testcurve` it says no, and then a node listens only on its own machine and talks to nobody else.

What isn't certain:

- **AES is written without branches or places that depend on secrets**, sixteen blocks at a time in bits instead of with tables. But Blood promises nothing about the machine code that comes out of that, and nobody has looked at it or measured it. MACs are compared with the standard library's `ct_eq`, which is made for that.
- **Secrets are copied.** `keys.Key` can be wiped, but Blood passes arrays by value, and copies on the stack stay until something else is written there. The keys for one handshake are wiped after it, but those of the connection that follow from it aren't.

## What it doesn't check

The node says of an answer only what it has checked, and the types of `Reply` have it in their comments.

- **Blocks.** It checks that headers follow from each other, and that bodies and receipts belong to them. Everything else is for `Chain.add_block`, with "not checked" as one of its three answers.
- **Transactions.** It checks their form, hash, kind and size. Signatures, fees, and whether blobs fit their proofs are for the pool behind `Chain.offer`.
- **Nodes of tries** come by their hash only. Whether one belongs to a state is for whoever has asked.
- **Addresses of callers** come from the operating system with a function that knows only IPv4. So a node listens only on IPv4, though it calls nodes with IPv6 too.

## What the client still needs

1. **A driver for the sync by snapshots**: which ranges to ask, and how to repair the tries when the state changes meanwhile. `apps/peer/tour.blood` shows the questions, but holds everything in memory. Until then a new client runs all blocks from the first one on, and a chain that doesn't begin with Osaka can't be followed at all.
   The plan for the store's side, agreed on but not written:
   - While a state is being filled, a mark of its own is on the disk, and it stays there after a kill. With that mark no block runs on the state, and neither the RPC nor answers to other nodes read from it.
   - Checked ranges go in with how far each one has come, in one batch. Then the tries are made from the leaves and corrected from above. A node is deleted before anything below it changes, and written only when all below it is there.
   - One last batch takes the mark away, after a look through the whole state, table by table.
   - Tests: kills at random moments, a wrong range, a range with a gap, and the right range for another root.
2. **Access lists** for `eth/71`, once Amsterdam is there, and `eth/72`, in which blobs go around in cells.

## Tests

```sh
export LIBRARY_PATH="$PWD/.native/secp256k1"
blood test pkg/keys; blood test pkg/wire; blood test pkg/net; blood test pkg/curve; blood test pkg/peers
```

| What | From where |
|---|---|
| Handshake, Hello, packets of discovery | EIP-8. It has no whole frame, so frames are checked by two links with each other, and against eth-rattle |
| Messages of `eth` | EIP-2481 |
| Node record | The repository of devp2p and EIP-778 |
| Fork identifiers | The cases of go-ethereum for its public chains |
| AES | FIPS 197, and the vectors of NIST for counter mode |
| Curve | `pkg/curve` and `pkg/testcurve` agree on 200 random keys, hashes and signatures |

The rest are nodes with each other: in memory, on a simulated network that cuts, delays and loses things, and over 127.0.0.1. Some of them lie, flood, say nothing, or send random changes of right messages.

### Clients with each other

`tools/net_sync.py ETHBLOOD` starts real clients on 127.0.0.1. One builds 800 blocks, and new ones get only the newest head, as from a consensus client. They have to come out at the same state root: also if the head moves or changes to another branch meanwhile, if payloads come before their parents, and after three times SIGKILL. With `--peer`, the program of `apps/peer`, other nodes lie: about headers or bodies, about having blocks, by silence, and with a whole chain whose hashes fit but which has an invalid block. It also sends transactions with and without blobs from one client to the other, and reads blocks from files with `--import`. With `--other`, eth-rattle's client, it does the same beside that one, in both directions.

### Beside eth-rattle

`tools/net_beside_others.py` starts `apps/peer` and up to three of eth-rattle's clients on 127.0.0.1, with the private chain that go-ethereum has for its own tests: 600 blocks with the rules from Shanghai to Amsterdam. Its beginning says how to use it. With go-ethereum v1.17.12 and version 0.3.0 of eth-rattle, on 28 December 2026: 14 passed, 0 failed.

- Our node gets all blocks, all receipts and two whole states, and all roots are right. One block has receipts for more than one answer, as `eth/70` allows.
- One client gets the chain from our node and runs all of its blocks. Another one gets a state from it by `snap/1`, and then the last 64 blocks.
- Transactions of three kinds, also with a blob, go in both directions and through our node to others.
- By discovery each of the four finds all others, though each knows only one at first.

The two always agree on `eth/71`. So `eth/69` and `eth/70` are tested only between two of our nodes.

### go-ethereum's own tests

`tools/devp2p.sh` runs go-ethereum's test program for devp2p against a client, in containers without a network, on a chain of 600 blocks that begins with Osaka. The same tests ran against eth-rattle 0.3.0 and Geth 1.17.12, on 28 December 2026.

| Tests | This client | eth-rattle 0.3.0 | Geth 1.17.12 |
|---|---|---|---|
| Discovery v4 (15) | 15 passed | Not possible: it has no discovery | 15 passed |
| `eth` (26) | 23 passed, 3 not possible | 23 passed, 3 not possible | 26 passed |
| `snap/1` (5) | 3 passed, 2 not possible | 3 passed, 2 not possible | 3 passed, 2 not possible |

The three of `eth` need `eth/72`, which this client doesn't speak. The program calls them passed, although it skips them. The two of `snap/1` (`AccountRange` and `GetTrieNodes`) have fixed values of go-ethereum's own chain in them, which begins with older forks. On this chain they fail with every client. All three clients gave the same answers there.

In the first run this client failed 7 of these tests that Geth passed. What was wrong, and is no longer:

- It took times beyond half of all numbers in packets of discovery for the far future. Now they are past, as with Geth, or else such a packet could be sent again forever.
- A question for more than 1,024 things ended the connection. Now it gets the first part of its answer.
- A node could announce a wrong size nine times. Now the first time ends the connection, and somebody else is asked for that transaction.
- Wrong blobs with a right transaction made this node refuse that transaction for a minute, from everybody. So one node could keep it out. Now the node with the wrong blobs has to go, and somebody else is asked.
- The empty code wasn't answered.
- It counted accounts in a longer form than the one it sends, so it gave about half as many as Geth for the same limit.
- Of an account, 64 transactions could wait at most, however empty the pool was.

Reading Geth's code for the comparison showed one more: the answer for nodes of a state that isn't here was a list of empty strings, for which Geth would have ended the connection. Now it is an empty list.

### Not tested

- Any public network, and any client but eth-rattle and Geth
- IPv6 with real sockets, routers that change addresses, and slow or long connections
- Speed, and how it holds up for hours

## Where the ideas are from

The [specifications of devp2p](https://github.com/ethereum/devp2p), the EIPs named above, go-ethereum, and eth-rattle's own network code. No code was copied, except for the binding of libsecp256k1.
