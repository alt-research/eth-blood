# Other nodes

How eth-blood finds other nodes and what it exchanges with them: devp2p with RLPx, discovery v4 and v5, `eth/69` to `eth/72`, `snap/1` and `snap/2`.

`apps/ethblood` uses it: [in the client](#in-the-client) says how, and with which options. There all of this but the sync itself runs [in a process of its own](DESIGN.md#other-nodes-in-a-process-of-their-own), so that a fault caused by another node doesn't end the client. `apps/peer` is a node with its chain in memory, to try all of it against other clients.

| Package | What it has |
|---|---|
| `pkg/keys` | AES in counter mode, sealed messages (ECIES), and `keys.Curve`, an interface for what a node does with its key |
| `pkg/curve` | `keys.Curve` for real nodes, on libsecp256k1 |
| `pkg/testcurve` | `keys.Curve` on the EVM's own curve code. Only for tests, since its steps depend on the key |
| `pkg/wire` | Everything that has a form on the wire: handshake, frames, Hello, node records, packets of discovery, fork identifiers, messages of `eth` and `snap`. It does no input or output |
| `pkg/net` | The node: whom it calls, what it answers and asks, all limits, the sockets and the tasks |
| `pkg/peers` | The client's own chain among other nodes: what they get, what is fetched, and who goes first |
| `pkg/seek` | Discovery v5 beside v4, with `vendor/discv5` |
| `pkg/snap` | The sync by snapshots: a whole state out of parts from other nodes. It does no input or output but through `snap.Stock` |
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
- **`eth/69` to `eth/72`**, the highest that both know. Status, headers, bodies, receipts (from 70 on also in parts), announced and asked transactions with their blobs, and the range of blocks. From 69 on, blocks aren't announced any more. `eth/71` has the lists of accesses of Amsterdam's blocks (EIP-7928, EIP-8159), both ways, and an empty string for one that isn't here. With `eth/72`, [blobs go around in cells](#blobs-in-cells-eth72).
- **`snap/1`**, all four questions, both ways. Each answer is checked against the root of the state with its proofs.
- **`snap/2`** (EIP-8189), which has the lists of accesses of blocks in the place of the nodes of tries. Each list is checked against the hash in its block's header. Two nodes speak only the newest version that both have. So a client that needs the nodes of tries for its own state offers only the first version.
- **Discovery v4** with node records (EIP-778, EIP-868). The records have the fork identifier (EIP-2124), so that nobody calls a node of another chain.
- **Discovery v5.1**, at the same port and with the same record.

### Two ways to find nodes at one port

The protocol of discovery v5 is `vendor/discv5`, a copy of `pkg/discv5` of our consensus client at the commit in `vendor/discv5.commit`. `tools/discv5.sh check CLONE` compares the two. Nothing is changed in it.

`net.Table`, which speaks v4, stays the one that makes this node's record and decides where this node is. A packet that begins with the hash of its rest is one of v4, and all others go to v5, as in Geth. Each new record of `net.Table` goes to v5 with the same number and the same entries, and the signature comes out the same too, so nobody ever sees two records with one number.

Most nodes of the network that v5 finds belong to consensus clients. `pkg/seek` looks only at records with an entry `eth`. A record may have any address in it, so it asks each such node at its address whether it is there. Only then the node is called, and only if its fork identifier fits. The address at which it sees this node counts as a vote, together with those from v4.

Blocks are fetched from the wanted one back, by hash. So nobody can make this node keep headers that don't lead to a block that its user has asked for. Bodies follow from the oldest block on, from several nodes at once.

Transactions are only announced, never sent unasked. This node asks one of those who have a transaction, and the next one only if that one doesn't give it.

### Blobs in cells: `eth/72`

With EIP-8070, transactions with blobs come without them, and `GetCells` asks for the cells of chosen columns, 128 for each blob. So a node could take only an eighth of most blobs. This follows

- [EIP-8070](https://eips.ethereum.org/EIPS/eip-8070) as of 23 November 2026, in the state "Last Call",
- `eth/72` in the devp2p repository as of 11 December 2026, where the cells of an answer stand blob after blob,
- and for two things that these texts leave open, their open pull requests. Column i is the bit `i % 8` of the byte `i / 8` ([devp2p#293](https://github.com/ethereum/devp2p/pull/293)). The announced size of such a transaction is the one without blobs ([devp2p#281](https://github.com/ethereum/devp2p/pull/281)). Geth 1.17.12 does both.

Of the released clients, Geth 1.17.12, Nethermind 2.3.0 and ethrex 35 offer `eth/72`. This client was tried only with Geth. Reth 2.12.1 has the code and offers only 71.

**What this node does.** It always takes whole blobs, and gives all that it has:

- It announces all 128 columns, and with each transaction the size that the version of the other node needs.
- It asks for a transaction only where all 64 columns with the blob itself are announced, and then asks the same node for these 64. The EIP wants a question for all 128 there and the devp2p text for more than half. The other 64 can be computed, so Geth also asks only for the first ones.
- Commitments and the number of proofs have to fit the names in the transaction before it asks for blobs. The pool checks the proofs, when all is here.
- Whoever gives other columns, a wrong number of cells, or a transaction that nobody asked for, has to go. What is left out is asked of the same node again if it comes after the last given one, and else of others.
- Asked for the second half, it computes the cells, which takes 2.4 ms for each blob on a laptop. It doesn't keep them. One answer has at most 32 such blobs.

**What it doesn't do:**

- *Take only some columns*, as the EIP means it. The pool, `engine_getBlobs` and the making of blocks would have to live with parts of blobs. So this node costs the network as much as before, and a node that counts could hold that against it.
- Put a blob together from any 64 cells. So it takes nothing from nodes that have only some columns.
- Look at nonce, fee and balance before it asks for the blobs. `eth/72` would make that possible.

**Why not yet only a part** (looked at again on 29 December 2026). The rules are settled enough: EIP-8070 has not changed since 23 November, and Geth 1.17.12 and Nethermind 2.3.0 both follow it by default. They take all of a blob with a chance of 15 %, and otherwise only the columns that their consensus client keeps, once two nodes have offered the whole. Lighthouse names its columns in `forkchoiceUpdatedV4`. Two questions about the messages are still open in devp2p, 281 and 293 above, but Geth has answers for both. Against it speaks what it brings and costs here:

- *It saves little.* A block has 14 blobs at the target, so all blobs of the network are about 150 KB in a second. A node that takes an eighth of 85 % of them saves about 110 KB in a second of what it receives.
- *A node that makes blocks gains nothing.* The EIP wants it to take every blob whole.
- *It reaches far into other parts.* The pool would hold transactions that no block of this node can have, and later ones of the same account would have to wait behind them. `engine_getBlobs` would have to tell apart what is whole and what isn't. When the consensus client keeps other columns, the pool has to ask for those too.
- *It would add a way to be cheated*: somebody can offer a transaction whose blobs nobody has whole.

Taking blobs from nodes that have only some columns would be of more use first, if few nodes nearby have whole ones. How often that happens, only a public network can show.

## In the client

```sh
ethblood --genesis genesis.json --folder data --jwt-secret jwt.hex \
    --listen 0.0.0.0:30303 --public 203.0.113.5 --peers enode://..,enode://.. --bootnodes enode://..,enr:.. --discovery on
```

| Option | What it does | Without it |
|---|---|---|
| `--listen ADDRESS:PORT` | Where other nodes can call. `[::]:30303` is for IPv4 and IPv6 | 127.0.0.1, at any free port: nobody outside this machine |
| `--public ADDRESS` | The address that others hear, if it isn't the one of `--listen` | The one of `--listen` |
| `--peers NODES` | Nodes to stay connected with | None |
| `--bootnodes NODES` | Looks for nodes, beginning with these, which can be records as well. Discovery v5 can begin only with records. Each one with a port for connections is also called | None |
| `--discovery on`, `v4` or `v5` | Looks for nodes with both protocols or with one, beginning with those that it knows from before | It looks for none |
| `--sync snap` or `--sync blocks` | How a new folder gets to the head: with the state from others, or by running all blocks from the first one on. `snap/1` and `snap/2` instead of `snap` choose [how that state is put right](#with-lists-of-accesses-snap2) | `snap` if the network begins before Osaka, which this client can't run, and `blocks` otherwise |
| `--admin on` | `admin_addPeer` names more nodes to stay connected with | It is refused, since everybody who reaches the port could let the client call any address |

At 127.0.0.1 or ::1 it talks only to nodes on the same machine, and at a private address, or 0.0.0.0 or [::] without `--public`, also to those in private networks. With a public address it calls private ones only if `--peers` names them.

Its record has one address: the one of `--public`, or else what others see. At `[::]` that can be one of IPv4 or of IPv6, whichever most of the others see.

`node.key` in the folder is the node's key, which only its owner can read, and `nodes.txt` has up to 100 nodes that have answered. So a node is the same after a restart, and finds others without anybody's help. `admin_nodeInfo` gives its name, `admin_peers` the connected nodes, and `eth_syncing` and `net_peerCount` have real numbers.

### Blocks that are missing

The consensus client names a head with `forkchoiceUpdated`, and it isn't here. Then the client answers `SYNCING` and fetches: headers from that head back to a block that it has, then bodies, and it runs the blocks in order. Every block runs in the same way as one of the consensus client, so nothing is ever called valid that wasn't run.

- Payloads whose parents are missing wait in memory, up to 64 blocks or 64 MiB. What is fetched is the block before the first of them. So the newest block needs no other node that has it already.
- `newPayload` alone fetches nothing. A payload that nobody makes the head could be anything.
- If a newer head is named meanwhile, that one counts. What is fetched already is of use for it, also on another branch.
- On the way, the head goes along every 32 blocks. After a crash, the client goes on from there.
- When the wanted block is here, the last `forkchoiceUpdated` is weighed again, by the same rules as one that comes just then. The next one gets `VALID`.
- If a block on the way is invalid, the head that was named is `INVALID`, with the last valid block. If this client can't check one, the answer stays `SYNCING`.
- A node that gives an invalid block has to go, and so does one that says three times that it lacks blocks before one that it gave. One that doesn't answer for 4 seconds is passed over, and asked again only if there is no other. Each node is asked for 64 headers and 4 bodies at first. After an answer within 2 seconds it is twice as many the next time, up to 512 and 64, but only if it was asked for that many: a quick answer to a short question says nothing about a long one. After one that took more than 4 seconds it is half as many. No question is for more headers than are missing. That is clear from the numbers of the wanted block and of this node's own head, as in Reth. If nobody knows, as on another branch, the first question is for 8 and each next one for as many as have come. A walk that gets nothing whole for 5 seconds makes way for a newer head, but not while an answer is coming in.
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

Snapshots don't outlive the program. After a restart, and after a sync, there is only the state after the head, and the others come back with new blocks. Others mostly want the state 64 blocks behind the head, so for about 13 minutes on mainnet this client has nothing for them. It says so, and they ask somebody else. That does no harm in a network with other clients. If all nodes start at the same moment, nobody can sync by snapshots for that time.

The changes of each block are on the disk, so the client could go back 127 blocks at the start and forward again, and take a snapshot after each. By the times above that is one to two minutes in which it doesn't follow the chain. go-ethereum writes its last 128 states to a file when it ends, and loses them in a crash. Neither is done here.

### A state from others

`pkg/snap` gets the state after one block by `snap/1` or `snap/2`, so that a client can begin in the middle of a chain. This client knows no fork before Osaka, so it is the only way into an older network.

**Whom it believes.** Only the consensus client. The head that it names is a hash. The headers from there down are linked by their hashes, and the block 64 before the head, the pivot, has the root of the wanted state. Each range is proved by that root, each code by its hash, each node of a trie by the one above it. Then the client fetches the blocks after the pivot and runs them, and says `VALID` only to what it has run. Until then it says `SYNCING`.

**What it does**, one phase after the other:

1. *Clear.* What an earlier attempt or the first block left behind goes away.
2. *Fill.* The accounts come in many ranges side by side, and with them their slots and codes. An account whose slots don't fit one answer gets ranges of its own. What has come waits until everything before it is here, at most 128 MiB in 512 ranges. Then it passes in one strict order: all slots of an account, the account, the slots of the next one. On the way the nodes of all tries are made from the leaves. When a table has 64 MiB, the run is full, and another task writes it to the disk as whole files, sorted, up to one for each of the four tables. The database only has to take them in: no log, no merging.
3. *Heal.* While the client was filling, the chain went on, and the parts come from different states. With `snap/2`, [the lists of accesses](#with-lists-of-accesses-snap2) say what has changed. With `snap/1`, the client walks down from the root of the newest one, asks for each node that is another than its own, and puts that and what belongs to it right. Other tasks look at what is on the disk, many places at the same time. The old node says what has to go, so only a few ranges have to be read.
4. *Look.* It reads all of the state once more, makes all tries anew from the leaves, and compares every node, every root and every code. The state counts only after that, and one batch makes the pivot the head. The keys are cut into 256 parts by their first byte, and all but one of the machine's threads read one part each.

**The rule at all times**, with `snap/1`: if a node of a trie is in the database, all below its place is there and fits it. A node goes away before anything below it changes, and comes only when all below it is right. So healing can stop at every node that it has, and a kill between any two batches does no harm. One mark, an account and a slot, says how far the fill has come. It is written after the files of a run, and a new start clears everything behind the mark and goes on from there. So a kill costs at most what waited in memory and two runs.

Where a run begins, some nodes have leaves in the run before. They go into the batch with the mark and not into the files, since their keys lie among those of the older files. A node above the mark at a new start isn't written at all, as nobody knows the hashes of what came before. Healing fetches these few.

**When the head moves on**, others forget old states after 128 blocks. When the pivot is 112 blocks behind the head, or isn't in the chain anymore, a newer one takes its place. Answers for the old one don't count from then on, but ranges that are whole already stay.

**Whom it asks.** The node that will probably be done first, by how fast it was so far, with at most 4 questions for each and 32 in all. The first answer may have 64 KiB. Who answers within 2 seconds gets asked for twice as much, up to 512 KiB, and who needs more than 5 for half as much, down to 8 KiB. The time that an answer waited behind others doesn't count for that. A small answer that comes soon lets the size grow only if one of twice the size would still come within 5 seconds at that speed. Nobody gets a second question if both answers together would take more than 5 seconds. An answer of less than 32 KiB says little about the speed, unless it took a second or longer. That holds for codes and nodes of tries as well. Who gives only crumbs counts as slow.

**Twice.** If there is nothing new to ask, and everything waits for a question that is late, one other node gets it too. Late is three times what such an answer usually takes from that node, but at least 2 seconds and at most 15. There is one copy, none of what has come meanwhile, and none of a copy. What the first of the two answers leaves out is asked for anew. The second one is welcome, but what it leaves out isn't missing.

 One that has nothing for this state rests for 5 seconds, or until the pivot moves. One that lies has to go at once: a wrong proof, a gap, a value too many, or a range that ends too early. So does one that lets the time run out three times in a row without any answer.

There is one exception. A list of slots without a proof says that it is whole. Geth 1.17.12 sometimes gives such a list with slots missing. From its code, that happens when a block comes in while it reads. For the same reason it sometimes gives no account at all, though its own proof says that there are some. So this client drops that list and all after it, uses the lists before it, each of which has the right root, and asks again. Ten of them in a row end the connection, or more than a fifth of all: if every second list is wrong, that is after 12 of them. An answer that is asked for has about 512 KiB, and one of a hostile node at most 10 MiB, so that costs 120 MiB and their hashing at the very most.

**Meanwhile** the store has a mark of its own, which a kill doesn't take away. With it, no block runs, the pool is empty, questions about the state get an error, and other nodes get no states. `--sync blocks` refuses such a folder.

**Afterwards** the pivot is the oldest block here. Of the 256 blocks before it the headers are here, which the opcode `BLOCKHASH` needs, and more if the finalized block is older than those. Everything else before the pivot comes [after that](#blocks-from-before-that-state). Nobody can go back behind the pivot, and a choice of an older block as head changes nothing, as the Engine API allows.

#### With lists of accesses: `snap/2`

From Amsterdam on, each block has a list of everything that it reads and changes (EIP-7928), and `snap/2` (EIP-8189) gives these lists instead of nodes of tries. They are small, they come in one step instead of level by level, and nobody has to look for what is different. *Clear* and *fill* stay as they are.

**The changes.** A list says what each value is after its block, not by how much it changed. So the client takes all blocks after the first state that anything here is from, up to the wanted one, and keeps the last value of each account and slot. That is right for every leaf, whichever of these states it came from: what a block has changed gets its last value, and what no block has changed was the same in all of them. It would be wrong if an account could lose all of its slots at once, since no list would name them. That can't happen any more since EIP-6780. Codes are in the lists too.

**The order.** The lists are fetched as soon as their blocks are known, before anything else, 64 at once at most, from whoever has them: by `snap/2`, or by `eth/71` from a node that speaks only `snap/1`. Each is checked against the hash in the header. They are put together in the order of their blocks, and at most 32 MB of them wait for one that is missing. A node that lacks one isn't asked for that block and older ones for a minute. An empty list isn't asked for at all, since its hash says enough.

**Healing.** When the fill is over and all changes are together, they go into the leaves, 256 parts side by side. The nodes above don't fit then, and neither do the roots of the slots in the accounts. *Look* reads everything and makes all tries anew in any case. So here it also writes what is another, missing or too much, and the root of the slots into each account. It only has to put the nodes of a trie, which are ready from below, into the order of the table. The root of all has to be the wanted one, or else the state is wrong and doesn't count.

**Too many changes.** If they take more than 256 MiB in memory while the fill goes on, the client stops filling, puts them in as far as the mark, and goes on from there with a newer first state. So memory has a bound, however long it takes.

**After a stop**, the note with the mark also has the number and the hash of the first block. The client gets the headers from the new head down to that one, and then all lists since. If that block isn't in the chain any more, or if it is more than 16,384 blocks back (2.3 days), no list can help, and the sync begins again.

**When.** The first wanted state has to be one after which all blocks have lists. So a new sync uses lists if Amsterdam began more than 1,152 seconds ago, and nodes of tries before that. A sync that is under way goes on as it began. `--sync snap/1` and `--sync snap/2` choose one of them. A client with `snap/2` also offers `snap/1`, since ranges and codes are the same in both. If nobody has the lists, neither by `snap/2` nor by `eth/71`, it waits and says that nobody gives anything.

#### How fast a large state comes

`apps/syncspeed` has nodes in its own process, so there is no network between them. They read a state from one folder, and the sync puts it into another. Measured on 28 December 2026 on a machine with 32 threads and other work, with 14 tasks at the lowest priority. Values are accounts and slots, four slots for each account:

| Values | Fill | Values a second | Own memory at the end | On the disk | Last look |
|---|---|---|---|---|---|
| 5.0 million | 16 s | 304,000 | 0.9 GB | 0.8 GB | 2.6 s |
| 25.0 million | 71 s | 350,000 | 1.4 GB | 3.8 GB | 8.8 s |
| 90.0 million | 358 s | 252,000 | 1.6 GB | 14 GB | 37 s |
| 90.0 million, with 6 GB of memory for everything, files included | 278 s | 323,000 | 1.7 GB | 14 GB | 37 s |

With 25 million, making the files was the limit, and with 90 million the nodes that were asked. The one task with the sync needs 2.6 µs for a value, and one file maker takes about 40 MB a second. While other work kept 120 to 220 threads busy, 25 million took up to 172 s. Ten times SIGKILL in one fill of 25 million left a state that was whole after 49 healed nodes.

*Healing.* While 25 million values came, 900 blocks changed 8,900 nodes each, a few more than a block on mainnet does. Then 2.4 million nodes had to be healed. That took 149 s, and the nodes that were asked were the limit again. When one task did all the reading, it took 437 s.

The same with 90 million values, and with 8 GB of memory for the source and the client together, page cache included. The two states have 32 GB on the disk. 921 blocks changed 10,200 nodes each, and 3.0 million nodes were healed in 304 s. That is 9,700 a second, against 15,900 above, and the source was busy all the time. The last look took 45 s and found everything right. The fill took 39 minutes there, but that says nothing about the client: it waits in this test when the source can't make its blocks fast enough.

*With lists of accesses instead* (`syncspeed sync .. lists`), again 25 million values and 900 blocks, with 5,800 changed nodes each. Both ways took turns, two times each, while other work kept 20 to 50 threads busy:

| | After the fill | Last look | Both | Nodes |
|---|---|---|---|---|
| `snap/1`: ask for nodes | 102, 99 s | 14, 13 s | 115, 112 s | 1.5 million asked |
| `snap/2`: put changes in | 7, 5 s | 18, 15 s | 26, 20 s | 1.7 million made anew, none asked |

The lists of 833 blocks came during the fill, which therefore has a little more to fetch. The source and the client share one machine, and the source needs most of the time to find nodes. So this shows what the client itself saves, and that the others have less work, but not the time on a real network.

*Mainnet* has 2.13 billion values, by the sync of eth-rattle. By these numbers the fill would take 1.7 to 2.4 hours, healing 3 to 11 minutes and the last look 15 to 25 minutes, with 330 GB on the disk. For that the others have to give 13 to 18 MB a second. Nobody has tried it. There the state is also much larger compared to the memory than in any test here, so healing could take longer.

What it doesn't do yet:

- A state of mainnet's size was never tried. The largest one so far is in [How fast a large state comes](#how-fast-a-large-state-comes).
- If the whole network has fewer than 65 blocks since Osaka, it waits.

### Blocks from before that state

After such a sync, the client has no block from before the pivot. A consensus client that keeps no payloads asks for them with `engine_getPayloadBodiesByHash` and `ByRange`, and other nodes ask for bodies and receipts. So `pkg/past` fetches them, from the pivot back, while the client already follows the chain.

**How far back.** As far as consensus clients have to serve blocks to each other: 33,024 epochs, or 14,299 once the finalized block is after Gloas, or what `--history` says. The store decides that (`store.oldest_wanted`), and drops what is older by the same number, so the two can't work against each other.

**What is checked.** Nothing has to be believed, and no block runs again:

- The first block that was run names the hash of the one before it, and so on. So each header is right or it isn't, and at the end block 1 has to lead to the network's first block.
- The body has to give the header's roots of transactions, ommers and withdrawals, and the receipts its root of receipts. `net.Question.OldBodies` and `OldReceipts` have the headers' facts in them, so a wrong answer ends the connection before anybody else sees it. A block whose header names nothing but empty lists is never asked for.
- **The list of accesses** of a block of Amsterdam has to have the hash in its header.
- **The requests** of a block (EIP-7685) can't be checked, since `eth` doesn't carry them. Only their hash in the header is known to be right.

**In stretches.** The blocks go in stretches of up to 2,048 numbers, each of which is one file of the store. A stretch is there as a whole or not at all, and only right below the lowest block that is here. So there is never a gap, and the lowest block moves only when a stretch is safe on the disk. Other nodes hear that number as the start of this node's range, and `earliest` means it in JSON-RPC. The Engine API gives null for a body from before it, as for any other that isn't here. Up to four are under way at once, each with a task that writes. After a kill only those begin anew.

**Whom it asks.** Only nodes that say they have the block (EIP-7642), with 32 questions in all. The first one is for about 64 KiB. After an answer in less than 2 seconds it is twice as much the next time, up to 1 MiB, after one that took more than 6 seconds half, and after none a quarter, down to 8 KiB. Only a node whose last answer was quick has two questions at once. A new node begins with what the last one has shown, so that all who share a slow line do not have to find out again. At most 64 MiB are here or on the way.

No question can say how many bytes the answer may have, only which blocks it is about. So the client guesses how long each block is from the gas in its header, and learns from each answer how many bytes there are for a million gas. If the guess was far too low, the number of blocks in a question goes down as well, to one if need be. After an answer that ended before the last block, the node gets as many blocks in the next question as it gave in this one, and twice as many after each whole answer. Otherwise it would have been asked for all that is missing, and the others for nothing. If the receipts of one block don't fit into an answer, the same node is asked for the rest (EIP-7975), for at most 64 parts. A node that gives nothing rests for 10 seconds, and after three times in a row the connection ends. One that lies has to go at once, as everywhere.

**Lists that nobody has.** Nodes keep lists of accesses for 14,299 epochs, and some have none from before their own sync. So to lack one is no fault, and a node that lacks a list isn't asked for older ones. If other nodes have a block, but none of them its list, this waits a minute for one that does. Then the block goes to the store without, and so do those before it. `engine_getPayloadBodiesByHashV2` has null for such a list, as it may, and the log says at the end how many are missing. Nothing brings them later.

**New blocks go first.** While a block after the head is missing, nobody is asked for old ones, and before each block the tasks that write wait until the consensus client has its answer.

**How others do it.** Geth fetches headers from the head down, links them, and keeps them in the database (its skeleton). Then bodies and receipts come from the oldest wanted block up, beside the state, and its sync ends when all are here. eth-rattle also gets them before the state counts, back to `--history`. Nethermind has the state first, and then goes from the pivot back to a barrier, bodies and receipts each on their own, with a list that says which numbers are here. Reth runs all blocks from the first one on, or takes a copy of a database, and has nothing to fetch later. This client does it like Nethermind, so that it follows the chain as soon as it can. But bodies and receipts of a block come together, and whole stretches take the place of the list: a hole can't be there, so nobody has to look for one.

### Who goes first

`live.Node` has one lock, and a block holds it while it runs. Geth, Reth, Nethermind and Erigon read their databases beside a writer, so nobody waits there. eth-rattle has one lock as well, and lets the consensus layer go before everybody else. This client does it like eth-rattle, with more in memory:

1. The task that has the sockets never asks the chain. What it needs at once is on a desk (`pkg/peers/desk.blood`) with a lock of its own: the head, the hashes of the last 1,024 blocks, and what the pool has.
2. Answers about the last 128 blocks come from there too, up to 64 MiB.
3. Older things are read from the chain by one task at a time, one thing for each time the lock is taken. So a payload waits for at most one such read.
4. Blocks that were fetched, and transactions from others, wait while the consensus client wants something. The signature and the proofs of blobs are checked before the lock is taken.

### Blocks from before Osaka

This client has the rules of Osaka and Amsterdam only. What that means in a network with an older beginning:

| | What the client does |
|---|---|
| The first block and the forks | Reads the usual file with all forks since Homestead. From it come the hash of the first block and the fork identifiers, so other nodes know that this one is on their chain |
| A start without other nodes, or with `--sync blocks` | Refuses with a message: it would have to run blocks that it can't |
| The state | Comes from others, after a block of Osaka or later. If Osaka began fewer than 64 blocks ago, the client says so and waits |
| Blocks before that state | Are never run, and nobody hears that they are valid. The client compares their hashes, transactions, withdrawals, ommers, receipts and lists of accesses with what the headers say, back from a block that the consensus client has named. So they are the right ones, of any fork |
| Payloads of the consensus client before Osaka | Can't come, since the client starts at the head. If one came, the answer would be `SYNCING` and never `VALID` |
| Calls and traces in old blocks | Get an error, also in later ones than Osaka if their state is gone |
| A fork that it doesn't know | Said at the start, with its time. From then on no block counts as checked |

### Joining a network that runs

`tools/join.py` starts this client beside Lighthouse in containers, as a plain node without validators or keys. Lighthouse begins with the last final state of a checkpoint server, after a second server has named the same block. With `--witness URL`, a JSON-RPC node of somebody else takes the place of the second one: a block names the consensus block before it, so its chain shows whether that one is part of it. `networks/hoodi` has what Hoodi needs, from its official lists: the file with the first block, the first nodes and the checkpoint servers.

```sh
tools/join.py make FOLDER --network hoodi --ethblood PROGRAM --public ADDRESS
tools/join.py start FOLDER --go-public
tools/join.py watch FOLDER --other URL --seconds 86400
```

Without `--go-public`, `start` only says what it would do. It was tried on private networks first, [see below](#a-network-that-begins-with-cancun), and then on [Hoodi](#hoodi).

- *Memory*: 15.5 GB for everything, at 10^9 bytes each, which the system enforces: 6 for this client, 9 for Lighthouse and the rest for two helpers.
- *Disk*: a guard in the container of each client looks at the disk every 5 seconds, and at the folder every 20. With less than 150 GB left on the disk, or more than 250 GB in the folder, it stops the client in good order, and the other guard stops the other client. If a guard can't read these numbers, it stops the client too. `start` refuses until there is room.
- *Time*: `start --hours N` sets an end by the clock. It is in the same guards, so it doesn't depend on any terminal. Nothing starts by itself after a restart of the machine.
- *Ports*: JSON-RPC and the API of Lighthouse are open at 127.0.0.1 only, and the Engine API only inside of the containers. Others can't call the two clients without `--open`.
- *What `watch` looks at*, each minute: the head and its hash against another node, how old the head is, blocks called invalid, connected nodes, memory, disk, and how long `newPayload` took. Every ten minutes it compares accounts and slots with another node, with proofs if that one gives any. They are those that random blocks have touched. With `--strangers` for a server of somebody else, that is 25 accounts every half hour and the head every 5 minutes, and nothing any more once the server has said that it is too much.
- *At the end*, `examine` reads all of the state and makes its tries anew. That finds faults in places that no block has touched since.

The first nodes of public networks only help to find others. Their names have port 0 for connections, as in `enode://KEY@ADDRESS:0?discport=30503`. `--bootnodes` takes these, and `--peers` doesn't. This client reads no lists of nodes from DNS (EIP-1459).

### Hoodi

The first public network, on 29 December 2026, on one machine that others can't call, beside Lighthouse 9.0.0, one run after the other. All three began with an empty folder. The times are UTC. In the third run, other nodes had a process of their own, [as they have since then](DESIGN.md#other-nodes-in-a-process-of-their-own).

| | An earlier version | v0.1.0 | The code of `9dcedce` |
|---|---|---|---|
| The state for the first time: about 58 million accounts, 284 million slots and 5.1 million codes | From 13:46 on, 36 min 40 s, or 155,000 accounts and slots a second | From 16:54 on, 36 min 27 s | From 19:43 on, 34 min 15 s |
| The changes of the blocks since then, put in with their lists of accesses, and all of the state read once more | 196 blocks, 8 min | 313 blocks, 6 min | 208 blocks, 6 min 30 s |
| The blocks after that, until it was at the head | 120 blocks, less than 30 s | 21 s | 22 s |
| About 459,000 older blocks with their receipts, while it followed the head | 11 min 26 s | 11 min 25 s | 8 min |
| From the start of Lighthouse to the head | 45 min | 47 min | 44 min |

All of it has 65 GB on the disk, of which 3.8 GB are old blocks. The client's own memory was 1.6 GB at most during the sync, or 2 GB with the process for other nodes, and 0.1 to 0.3 GB after a restart.

What v0.1.0 did at the head:

- *Restart*: it ended 0.6 seconds after SIGTERM and gave its first answer 1.5 seconds after the start, with the same block at the head. After a SIGKILL that was 0.8 seconds. It followed new blocks both times.
- *Against a public server*, which was asked little: 25 accounts with the roots of all their slots after the sync, and again after the SIGKILL, with 18 slots and their proofs. All were the same. 510 blocks each time, some of them the oldest ones, were linked and had all of their receipts, and 7 hashes were the server's.
- *`newPayload`* in the first 58 minutes, 296 calls: 21 ms at the median of the minutes' medians. The longest was 78 ms, until another program began to read 65 GB from the same disk for 41 minutes. In that time four minutes had one of 169 to 485 ms. Blocks had 180 to 200 million gas then, and few of the client's files were in memory after the restarts. The third run was alike: 43 ms at most in the first 9 minutes, 182 ms in the minutes after the restarts and the kills, and 319 ms while something else read 64 GB. That the disk was the reason is likely, but not proven.
- *A folder of the version before*, format 6 with 65 GB: v0.1.0 changed it to format 7 and read everything in it with `--examine on`. All was right. That took 41 minutes with 3 cores and 117 MB of its own memory, without a network. The program of the third run then found everything right in the folder of v0.1.0, in 34 minutes with up to 6 cores.
- *No block was called invalid.* Ten times the client reported that another node had accused it of breaking the rules. The logs don't identify those nodes. In a separate test on one machine, ethrex had no room for peers. In one minute v0.1.0 reported one breach of protocol. The newer client read the [packed reason](#everything-from-outside-is-hostile) correctly and counted two refusals for too many peers.

What the third run has shown of the process for other nodes:

- *A fault.* With the first try, the client ended that process 6 times in 5 minutes, since it had "said something that can't be". The log didn't say what. A test shows a cause that fits: a node that says its status and leaves in the same moment was reported with version 0, and the client takes that for a lie. So anybody could have ended all connections again and again. v0.1.0 has no such process. Now the versions go with the report, and in the next run the client found no lie.
- *Killed alone*, four times: the client went on with the chain. The process was there again after 0.2 to 0.7 seconds and had its first node after about one. As many nodes as before were there after 1.4 seconds, 3.8 seconds and 218 seconds, and once there was one less after 4 minutes.
- *Memory*: that process had 0.6 GB after the state and the old blocks, and 0.02 GB after a restart. In 3 hours and 40 minutes at the head it went from 22 to 47 MB, and the client from 241 to 426 MB, most of it in the first two hours. That is too short to rule out a slow leak.
- *At the head* for 4 hours and 10 minutes: 1,296 calls of `newPayload`, 20 ms at the median of the minutes' medians. All 59 hashes that were compared were the public server's. One call took 4.9 seconds, in a minute in which a folder of 67 GB was deleted on the same disk and a large build began. The deletion is the likely reason, but not proven. Without it the longest was 319 ms.
- *A power cut* ended the run: the provider took the machine away without the time to end its programs. The client then went on from the very block that Lighthouse had last seen verified, so it lost none. The machine went away twice more while nothing was written. `--examine on` then found all of the state right.

On 30 December 2026 a later build went on with that folder, for the eight hours that it had been given:

- *At the head* after 7 minutes, in which it took about 700 blocks, and then for 7 hours and 53 minutes, until the end that was set. Looked at once a minute, it never was more than two slots behind. No block was called invalid, the process for other nodes never ended by itself, and no node was found to break the rules.
- *Against the public server*: 96 hashes were the same, and so were 400 accounts with the roots of all their slots and 78 slots with their proofs, in 16 comparisons. The last one was 15 minutes before the end.
- *`newPayload` depends on what else the machine does.* In the first 3 hours and 46 minutes the machine had nearly nothing else to do: 1,210 calls, 16 ms at the median of the minutes' medians, and one above 100 ms, with 156 ms. Then builds, tests and a private network of six nodes ran beside it: 1,298 calls, 23 ms at the median, 52 minutes with one above 100 ms, and 674 ms at most. In parts of ten minutes, the longest call was 47 ms at the median while less than 15% of the machine was busy, 94 ms up to 50%, and 209 ms above that. The client had a quarter of the usual share when processors were short. Whether it waited for the processor or the disk wasn't measured.
- *Memory*: the process for other nodes had 70 MB after 20 minutes and 95 MB at the end, with 3 nodes at first and 11 at the end. The client had 370 MB and then 483 MB. It grew by 72 MB until the end of the third hour, by 27 MB in the next two hours, and by 13 MB in the two hours and 40 minutes after that. That looks like an end, but eight hours can't rule out a slow leak.
- *Other nodes*: 3 to 12, and for the first time not only Geth, but also Nethermind, Erigon, Reth and Nimbus.

What all runs have shown:

- *Other nodes are the limit.* In the first three runs 2 to 9 were connected, all of them Geth. Of 891 connections that ended in the first 21 minutes, 504 did with "too many peers", and at 157 addresses nobody answered. Some nodes that still take calls are stuck at an old block themselves, and have nearly nothing to give.
- *It stood still at first.* The way down from a new head was asked for in several questions, from each node in turn, and one answer with nothing threw away all that had come. With a head that was 84 blocks further and one such node among three, it never got there. Now only as many empty answers in a row as there are nodes mean that nobody has it.
- *Counters of nodes* (`enrscout`) close each connection once they have seen a status. This node called them every 30 seconds, since each visit counted as a success. Now it waits twice as long each time that a node goes soon.
- *One of the official checkpoint servers was two weeks behind*, from about the time of Amsterdam. So `join.py` took none of the two, until another node confirmed the block of the first one.

## Everything from outside is hostile

All numbers are in [`limits.blood`](../pkg/net/limits.blood), each with its reason. The most important ones:

| What | Limit |
|---|---|
| Connections | 50, of which this node opens at most 25, and 32 more that haven't said yet who they are, for at most 10 seconds |
| Connections with one network (256 addresses, or a /32 of IPv6) | 10 |
| Calls from one address, or from a /64 of IPv6 | One in 30 seconds |
| Before both have said that they are on the same chain | 2 KiB for a message |
| A message that comes unasked | 1 MiB, also after it is unpacked |
| Unasked bytes from one node | 16 MiB at once, and 2 MiB a second after that. Then nobody reads from it for a while |
| A question | 128 KiB. The longest one that others send asks for 1,024 nodes of tries, in about 72 KB |
| Questions of one node | One after the other, and 16 that wait, or 256 KiB. Then nobody reads from it |
| An answer | 2 MiB, then it ends. Never above 10 MiB, but 16 MiB for receipts from a node with `eth/69`, which can't send them in parts |
| Bytes that a node doesn't take | No new answer above 1 MiB, and the end after 20 seconds |
| Transactions that this node wants | 16,384, and 4,096 of one node |
| Transactions of one node that the pool looks at | 4 groups, or 1 MiB. Then nobody reads from it |
| Hashes of transactions that a node announces | 4,096 in one message. Each counts as 128 unasked bytes more, so about 12,500 a second |
| Transactions in a body | The gas of its block, which the header says, divided by 12,000. That is the least that any transaction adds, from Amsterdam on; before, it was more. They are counted before anything else is done with them |
| The shortest withdrawal in a body | 25 bytes |
| Transactions that can't be right | The third one ends the connection. Whoever sends mostly refused ones has to pause |
| Blobs in one question for cells | 16 in 64 transactions, but always at least one transaction |
| Blobs in a transaction from others | 6 |
| An answer with cells | 64 transactions, 32 blobs whose second half has to be computed, and 32 MiB read from the pool |
| Headers on the way to a wanted block | 100,000, and 64 MiB of bodies that wait |
| Packets of discovery v4 | 64 a second from one address or a /64 of IPv6, 2,000 from all |
| Packets of discovery v5 | 100 at once from one address, and 50 a second after that |

More rules that aren't numbers. Most are from faults that audits of eth-rattle have found:

- The answer to a ping counts only from the address that the ping went to. Nobody gets more than a short answer before that, so this node can't be used to flood others.
- A question of discovery brings at most 16 nodes, and a stranger never takes the place of a node that answers.
- Tables whose keys others can choose, such as hashes of transactions, codes and parts of the state, are either mixed with a secret (`std.SecureMap`) or trees (`std.BTreeMap`). A plain `std.Map` needed 14 seconds for 80,000 keys that were chosen to be alike. Until 29 December 2026 the sync had two of those, for codes and for spare nodes. The state's proofs don't help there, since anybody can put contracts and slots with such hashes into the state.
- A node is silent if nothing comes from it for a minute, not even a part of a message. One message may take 3 minutes.
- An answer has 15 seconds. On a slow line a large one takes longer, and the others wait behind it. So the time goes on while a long message is coming in, and each answer gives 15 more seconds to those behind it, but none has more than a minute. Questions that run out together count as one fault, and three in a row end the connection. Geth also waits up to a minute, by how long answers took lately, and never hangs up for that. Reth asks somebody else after 2 to 20 seconds, and hangs up after two minutes.
- Whoever breaks a rule, or has another chain or version, isn't called again for half an hour. A node that was only too slow, or without what it was asked for, rests for 30 seconds, and twice as long each time after that. One that the user has named with `--peers` is called again after 35 seconds at most, whatever ended the connection and however often it had no room, as Geth does it with its static nodes. Otherwise a line that is bad for a minute could leave a node alone for half an hour.
- A reason to disconnect counts packed or not. ethrex packs it with snappy even before both have said Hello, so "too many peers" comes as `02 04 c1 04`. Read without that, the size at the front looks like reason 2, a breach of protocol.
- Who goes before Hello has no name yet, so the log has the address, the key if the handshake was done, and the bytes of the goodbye. That is one line each, 10 at most from one count to the next, and none for those without room or without an answer. Of these the count names the last one.
- This node believes its own address only if nodes in three different networks see it there.
- Addresses of private networks, of this machine and for special uses are never called because somebody else named them.
- The length of an unpacked message is checked before it is unpacked.
- The task with the sockets does no work that grows with what others have sent before. One message of 4,096 hashes takes it 0.6 ms on a laptop, whether 4,096 or 16,384 transactions are wanted. Until 28 December it went through all of them for each hash, which took up to 234 ms.
- A body of 10 MB in 469 KB of snappy, with 5 million items of 2 bytes, took 3.9 s and 0.9 GB. Now it is refused after as many items as its block has gas for.
- Names of other clients are cleaned before they get into news.

## Secrets

A node's key is used for signatures and shared secrets. Both are done by **libsecp256k1**, whose steps and memory places don't depend on secrets. `pkg/curve` and `vendor/secp256k1` bind it. `vendor/secp256k1` is a copy from eth-cl-blood at the commit in `vendor/secp256k1.commit`, and `tools/secp256k1.sh check` compares the two.

`keys.Curve.is_safe` says whether an implementation keeps secrets. With `pkg/testcurve` it says no, and then a node listens only on its own machine and talks to nobody else.

What isn't certain:

- **AES is written without branches or places that depend on secrets**, sixteen blocks at a time in bits instead of with tables. But Blood promises nothing about the machine code that comes out of that. [It was looked at once](#the-machine-code-of-aes), for one compiler and one machine, and never measured. MACs are compared with the standard library's `ct_eq`, which is made for that.
- **Secrets are copied.** `keys.Key` can be wiped, but Blood passes arrays by value, and copies on the stack stay until something else is written there. The keys for one handshake are wiped after it, but those of the connection that follow from it aren't.

### The machine code of AES

On 29 December 2026, for `apps/ethblood` with `--release`, by Blood 0.0.25 (store vintage `#e480e909`) for x86-64 with AVX2. `--symbols` keeps the names of functions. All 20 functions of `pkg/keys` with a name there have the same instructions in the program without names, apart from addresses.

A script followed all values through the ten functions of the cipher: `Aes.new`, `Aes.encrypt_batch`, `Aes.encrypt`, `Stream.new`, `Stream.refill`, `Stream.apply`, `turn`, `substitute`, `shift_rows` and `mix_columns`, 1,481 instructions. It took everything that is loaded for secret, but for the addresses of code and constants. Nine loads were then read by hand and called public: lengths, addresses of buffers, the place in the stream, the counter, and the widths of shifts.

- **None of the 65 conditional branches, no address and no division depends on the key or the data.** What decides are the length of the key and of the data, the number of the round, the place in the stream, and the counter.
- `substitute`, `shift_rows` and `mix_columns` have no branch at all. There is no table that is read at a place that depends on a value.
- The one division, in `Aes.new`, divides the number of a word by the length of the key.

In other functions of the package, 19 branches depend on something loaded: whether an answer is there, whether a sealed message begins with 4, and the state of the hash. So whether a number can be a key does decide, and that is meant so.

The same script finds the planted fault in each of six small C functions (a table, a branch, a division, and three ways over the stack), and nothing in a seventh one without any.

This says nothing about another version of the compiler, other options or other processors, about the standard library (`sha256`, HMAC, `ct_eq`) and libsecp256k1, or about how long an instruction takes. Nobody has measured times.

## What it doesn't check

The node says of an answer only what it has checked, and the types of `Reply` have it in their comments.

- **Blocks.** It checks that headers follow from each other, and that bodies and receipts belong to them. Everything else is for `Chain.add_block`, with "not checked" as one of its three answers.
- **Transactions.** It checks their form, hash, kind and size. Signatures, fees, and whether blobs fit their proofs are for the pool behind `Chain.offer`.
- **Nodes of tries** come by their hash only. Whether one belongs to a state is for whoever has asked.

## What the client still needs

**Parts of blobs** in the pool, so that `eth/72` saves what it is made for.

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

`tools/net_sync.py ETHBLOOD` starts real clients on 127.0.0.1. One builds 800 blocks, and new ones get only the newest head, as from a consensus client. They have to come out at the same state root: also if the head moves or changes to another branch meanwhile, if payloads come before their parents, and after three times SIGKILL. With `--peer`, the program of `apps/peer`, other nodes lie: about headers or bodies, about having blocks, by silence, and with a whole chain whose hashes fit but which has an invalid block. A client at `[::]` gives its blocks to one that calls 127.0.0.1 and to one that calls ::1. It also sends transactions with and without blobs from one client to the other, and reads blocks from files with `--import`. With `--other`, eth-rattle's client, it does the same beside that one, in both directions. `--at-once N` runs so many of its parts at the same time, each with its own folder and ports.

### A large state from Geth and eth-rattle

`tools/snap_sync.sh` builds a chain on Geth 1.17.12 and syncs this client from it, from eth-rattle 0.3.0, or from both, in containers without a network. The chain begins with Prague, comes to Osaka at block 128, and has a million accounts, three contracts with 150,000 slots each, and 20,000 small ones, each with a code of its own. While the client syncs, a new block comes every 0.3 to 1 seconds, which changes, adds and removes accounts, slots and contracts.

Afterwards the client has to call the newest ten blocks valid, give the same answers as Geth to 701 questions about accounts, slots and codes, and pass `ethblood --examine on`, which reads everything again with code of the store that the sync doesn't use.

| State from | Kills | Whole after | Blocks meanwhile |
|---|---|---|---|
| Geth | 0, 4, 6 | 49, 72, 103 s | not counted; one came each 0.3 s |
| eth-rattle | 0, 6 | 51, 103 s | 40, 122 |
| Both | 0, 0 | 42, 42 s | 22, 22 |
| Both | 5, 19 | 85, 192 s | 23, 147 |
| Both, after discovery v5 and IPv6 had come | 0, 5 | 51, 78 s | 45, 101 |
| Both, with the store's files in memory maps | 0, 6 | 44, 62 s | 85, 127 |
| Geth, with the fill in one order and whole files | 0, 6 | 34, 38 s | 83, 94 |
| eth-rattle, the same | 0 | 38 s | 94 |
| Both, the same | 0, 5 | 19, 25 s | 48, 63 |

These are clients that ran beside each other on a machine with other work, so the times only show the order of magnitude. A kill is a SIGKILL at a random moment, up to 22 seconds after the last start, and a new start at once. All 18 came to the right state, and none ever called a block invalid. The whole state was then read again in 92 to 134 seconds each, and in the last five runs in 26 to 30.

With [lists of accesses](#with-lists-of-accesses-snap2), on the same chain after it has come to Amsterdam (`genesis amsterdam`), with a new block every 0.3 to 0.5 seconds:

| State from | Way | Kills | Whole after | Blocks meanwhile | Lists put in, nodes made anew |
|---|---|---|---|---|---|
| Geth | `snap/2` | 0 | 40 s | 80 | 49, 11,449 |
| Geth | `snap/1` | 0 | 50 s | 98 | None, 12,354 nodes healed |
| eth-rattle | `snap/2` | 0, 0 | 72, 77 s | 145, 154 | 98 each, 8,765 and 11,804 |
| Both | `snap/2` | 3, 6 | 41, 54 s | 95, 133 | None after the last kill, and 49, 10,363 |
| Geth | `snap/2` | 6 | 60 s | 184 | 49, 8,811 |
| Both, three clients at once, four times | `snap/2` | 0 to 19 | 29 to 79 s | 76 to 200 | 14 to 63, 3,922 to 18,672 |
| Both, two and three clients at once | `snap/1` | 0 to 9 | 27 to 46 s | 73 to 124 | None, 5,848 to 14,152 nodes healed |

All 18 clients with `snap/2` and all 6 with `snap/1` had the right state, found by reading all of it again, and none called a block invalid. For three of the 18, that is all that is known: their answers weren't compared with Geth's, which no longer had that state. The lists are those since the last kill. The machine had other work, from 20 to 150 tasks for its 32 threads, so these times can't be compared.

When the fill was new, this found the lists of slots that Geth cuts short: with Geth as the only node, three of three runs stood still. In two of them it is known that this client had taken such a list for a lie. Nobody looked for the reason in the first.

In memory, `pkg/snap` has the same with small states and hostile nodes, for both ways: ranges that end too early, have a gap or a forged value, are for another root, or are empty although there is something, wrong codes and nodes, and nodes that are slow, silent, give crumbs or go away. Kills come at random moments in all phases. For the last look, single faults of ten kinds are put into a finished state, and it finds each. The one that also mends gets up to 200 wrong, missing and extra nodes and wrong roots, and all are right afterwards. Deliberate faults in the code itself show whether the tests see them.

### The blocks from before that state

`tools/snap_sync.sh FOLDER old ..` lets a client go on after such a sync. While new blocks come, it gets all from before, and is killed or told to stop at random moments. `earliest` is asked for after each new block, and has to be a block that is here with its receipts. At the end, every payload body from the oldest wanted block to the head has to be the same as Geth's, with its list of accesses if the block has one, and so do 400 bodies by their hashes, the receipts of 400 blocks, and 400 whole blocks with their transactions. Then a second client gets everything from the first one, and has to pass the same.

| From | Kills and stops | Old blocks | Here after | `newPayload` meanwhile, ms | Afterwards, ms |
|---|---|---|---|---|---|
| Geth | 4 | 8,036 | 11.1 s | 8.1, 26.8, 50.3 | 7.5, 15.3, 19.9 |
| eth-rattle | 4 | 8,302 | 15.6 s | 10.1, 21.7, 35.3 | 8.8, 18.0, 20.0 |
| Geth and a liar | 3 | 8,514 | 9.6 s | 10.3, 18.9, 35.2 | 9.4, 18.9, 21.4 |
| Geth | 5 | 2,379, at least 2,500 to the head | 9.3 s | 8.4, 14.6, 20.0 | 9.3, 19.8, 30.8 |
| Both | 6 | 2,912, at least 3,000 to the head | 13.3 s | 20.1, 41.0, 66.9 | 14.7, 36.3, 45.9 |
| Geth, long blocks | 0 | 8,848 | 26.8 s | 22.6, 64.4, 101.0 | 16.0, 35.5, 49.4 |
| Geth, long blocks | 4 | 1,625, at least 1,700 to the head | 7.8 s | 9.7, 15.0, 26.7 | 10.3, 17.4, 21.3 |
| Geth, Amsterdam | 4 | 4,179 | 10.9 s | 11.7, 21.2, 27.8 | 11.6, 25.4, 33.0 |
| eth-rattle, Amsterdam | 4 | 4,457 | 22.5 s | 14.7, 32.0, 56.7 | 14.8, 26.1, 28.0 |
| Geth and a liar, Amsterdam | 3 | 4,666 | 9.9 s | 14.8, 31.6, 37.2 | 13.9, 29.7, 38.1 |
| Both, Amsterdam | 1 | 1,147, at least 1,200 to the head | 3.8 s | 8.1, 12.9, 12.9 | 8.9, 15.9, 23.5 |

The times for `newPayload` are the median, what 95 % stay under, and the longest. With "long blocks" 1,500 of the blocks have two transactions with 60 KB each, to a contract that puts what it gets into a log. So their bodies and their receipts have 120 KB each, about as much as on the main network. With "at least" only so many blocks up to the head had to be here, with 64 in a file, so that many files come and also go again. With "Amsterdam" the chain has 167 blocks before that fork, and all after it have lists of accesses. In the four runs the Engine API gave 14,631 of them, and all were Geth's. A run ends before its last kills if everything is there by then. The liar is this client with one line changed (`tools/liar.patch`): in each second answer with bodies, receipts or lists, one byte is wrong. It had to go in both runs, two and four times.

All 401 checks of these eleven runs passed. With short blocks, a client that fetches old ones answers its consensus client about as fast as one that has them all. With long ones it takes about 40 % longer at the median, 23 ms and not 16. There was no network in between, and other work ran on the same machine at the same time, so small differences mean nothing.

These runs found five faults that no test had seen. `earliest` meant block 0, though blocks after it were missing. A body from before the lowest block was an error for the Engine API, and so a range that began there gave nothing at all. And the store threw the network's first block away when the ones after it came. An answer with lists of accesses from Geth ended the connection, as this client held it for a message of a later version. And Geth had to go when it gave no accounts by [its fault](#a-state-from-others) at the very start of a sync. All five have tests now.

### Over a slow line

With `LINE=40`, `tools/snap_sync.sh` puts one line that brings 40 KB in a second between the clients and all others. `SCALE=20` makes the state 20 times smaller, about 4 MB. The client got it from Geth and eth-rattle, and had the right state in the end each time.

| Line | | Whole after | Connections that this client ended |
|---|---|---|---|
| 40 KB/s, a block every 3 s | before | 153 s | at least 4 |
| | now | 99 s | 0 |
| 15 KB/s, a block every 12 s, 2 kills | now | 360 s | 0 |

With 15 KB/s for two clients and a block every 3 seconds, neither came to an end in 20 minutes: each block changed more than the line could carry meanwhile.

Before 29 December 2026 three faults held a client up on such a line, or kept it from the head for good. A network with a node behind 40 KB/s has shown the first two, and the third came up with 15 KB/s:

- Each node was asked for 64 blocks at once, or for four parts of the state. After 15 seconds all questions ran out, with their answers half here. The smaller ones that followed waited behind the old answers and ran out as well, and that ended the connection. After the next one it began with 64 again.
- If a newer head was wanted and nothing whole had come for 5 seconds, all began anew.
- The 321 headers down from the head were thrown away if there was a newer head by the time that they came.

In memory, `pkg/net` lets a node fetch 170 blocks from three others over one line, with a new head every 6 seconds. If the line needs 40, 80, 160 or 320 seconds for the whole chain, the node has all of it after 120 (when the last head is named), 120, about 186 and about 450. Before, all three connections ended from 80 seconds on.

**Old blocks.** Their fetch had such faults as well, and one of its own: after 150 empty blocks it took all blocks for empty, and asked for 128 full ones at once. In a network, a client behind 40 KB/s needed 19 minutes for 1,006 old blocks, and called eth-rattle silent once a minute, though the bytes of a long answer were coming all the time.

In memory, 100 empty blocks and then 150 of about 20 KB each come from three nodes over one line:

| Line | Before | Now |
|---|---|---|
| 10 KB/s | 337 s, 3 connections ended | 277 s, 0 ended |
| 20 KB/s | 158 s, 1 ended | 138 s, 0 ended |
| 40 KB/s | 69 s, 0 ended | 69 s, 0 ended |

`tools/snap_sync.sh FOLDER long 40 200` puts 40 long blocks and then 200 empty ones onto the chain. This is how long all of them took from Geth and eth-rattle, one run each. Whatever came was the same as Geth's:

| Line | Before | Now |
|---|---|---|
| 80 KB/s, a block every 6 s | 108 s after the state | 108 s after the state |
| 25 KB/s, a block every 12 s | Not finished after 25 minutes, and 18 connections to eth-rattle ended as silent | 480 s after the state, and none ended |

**The way to the head, and questions that came back.** In a network with 40 KB/s, a node had its state after 9 and a half minutes and then needed 6 more to the head, though only 80 blocks of 1 KB were missing. A second run with a trace showed three faults, two of them in the fetch of the state. In that run the way to the head took only 25 seconds, so for the 6 minutes this is a conclusion from the trace and from the tests in memory:

- The question for headers was always for 512, about 170 KB there, however few were missing. The client keeps the last 64 payloads of its consensus client, and each new one pushes the oldest out. So the hole between the state and those payloads moved on by a block every 6 seconds, and each time 512 headers were asked for again. While they came, no body did.
- A question that was late by 2 seconds went to a second node, and that copy to a third one, also if the answer had come meanwhile. Over a full line every answer is late by that measure. In the trace, 5.4 MB came in 135 seconds and 1.1 MB of it was new. The agent that runs the network has found this one.
- A node that was fast once stayed fast for the client, since small answers didn't count. So it got four questions of 8 KiB at once, of which about 40 percent are proofs.

In memory, over one line from three nodes:

| | Line | Before | Now |
|---|---|---|---|
| To the head: 16 blocks are missing before the 64 payloads, a new head every 6 s | 20 KB/s | 102 s | 0.4 s |
| The same without the payloads, so 80 blocks | 20 KB/s | 36 s | 1.3 s |
| The same with up to 24 transactions in each | 20 KB/s | Not in 10 minutes | 10 s |
| A state of 2.0 MB with 16 codes of 60 KB | 39 KB/s | 95 s and 3.5 MB, one question 5 times | 65 s and 2.1 MB, none more than twice |

And in the network, one run each, from empty folders. The chain grew from run to run, and with it the state a little. Other work ran on the machine:

| 40 KB/s, a block every 6 s | State whole after | Nodes healed | From there to the head |
|---|---|---|---|
| Before | 574 s | 20,937 | 354 s |
| Before, with the trace | 427 s | 8,110 | 27 s |
| Now | 227 s | 0 | Less than 5 s, with 94 blocks |

### A network that begins with Cancun

`tools/network.py .. --early --find` makes a private network with the past of Hoodi: it begins with Cancun, and Prague, Osaka and Amsterdam come within 8 minutes. Three Geth 1.17.12 run it, two behind Lighthouse 9.0.0 and one behind Teku 26.12.1, with transactions of every type all the time. They find each other by discovery. `tools/join-trial.py` then starts this client and a Lighthouse of its own with `tools/join.py`. All it knows are checkpoint servers and one first node without a port for connections.

| | Joined while Amsterdam began | Joined 19 minutes after that |
|---|---|---|
| How the state was put right | `snap/1` | `snap/2`, chosen by itself |
| Three kills in the first seconds, and then 6 or 8 kills or stops of one client or both | At the head again after 0 to 17 s each time | After 0 to 16 s each time |
| The folder gets larger than it may | Both guards stop their clients within 20 s | Within 20 s |
| The disk gets too full | Within 5 s | Within 7 s |
| A start while there is no room, and one after there is | Refused, and back at the head after 15 to 35 s | Refused, and after 17 to 21 s |
| All blocks and receipts from the first one on, against Geth's | 532 answers, 0 different | 1,180 answers, 0 different |
| Accounts with the root of their slots, and slots, all with proofs | 720 and 327, 0 different | 798 and 375, 0 different |
| `examine` | Right | Right |

So the client fetched and checked blocks of Cancun and Prague that it can't run. In between it followed for 4 minutes without kills. All 23 looks had the block of Geth, `newPayload` took 5 to 6 ms at the median and 36 ms at most, and 1,492 accounts and 1,020 slots were the same.

What this doesn't show: a state of Hoodi's size with a real network's nodes, hours and days, and first nodes that are far away. The state here had only some thousands of accounts. For a large one there are [other runs](#a-large-state-from-geth-and-eth-rattle).

### Beside eth-rattle and Geth

`tools/net_beside_others.py` starts `apps/peer` and up to three other clients on 127.0.0.1, with the private chain that go-ethereum has for its own tests: 600 blocks with the rules from Shanghai to Amsterdam. Its beginning says how to use it. The first client has the chain, and is eth-rattle 0.3.0 or Geth 1.17.12. `--eth N` lets our node offer versions of `eth` only up to N. On 29 December 2026:

| Highest version of our node | First client eth-rattle | First client Geth |
|---|---|---|
| `eth/69` | 15 passed, 0 failed | 11 passed, 0 failed |
| `eth/70` | 15 passed, 0 failed | 11 passed, 0 failed |
| `eth/71` | The same as in the next row | 11 passed, 0 failed |
| `eth/72` | 15 passed, 0 failed, with `eth/71` | 15 passed, 0 failed |

- Our node gets all blocks, all receipts and two whole states, and all roots are right. One block has more than 10 MiB of receipts. From `eth/70` on they come in two answers. With `eth/69` both others send them in one, and this node ended the connection until 29 December. Now it takes them.
- One client, always eth-rattle, gets the chain from our node and runs all of its blocks. Another one gets a state from it by `snap/1`, and then the last 64 blocks.
- Transactions of three kinds, also with a blob, go in both directions and through our node to others.
- Without Geth: by discovery each of the four finds all others, though each knows only one at first.
- With Geth and `eth/72`: Geth is told to keep 8 columns, 4 from each half. Two of our nodes have 9 transactions with 18 blobs and true proofs. Geth took 8 of them as 8 cells for each blob and one whole, and stayed connected with both nodes. With one wrong byte in a computed cell that it asks for, it ends the connection.

### Finding each other

`tools/discovery.sh` starts Geth 1.17.12 and this client in a container without a network. Each knows only the record of the first one, and in the end all have to be connected with all. Discovery is v4 alone, v5 alone or both, the addresses are 127.0.0.1 or ::1, and Geth isn't there, is the first one, is all of the others, or is both. On 28 December 2026, all of these 24 ways passed, 0.5 to 6.6 seconds after the last client had started. Geth always has 127.0.0.1 in its record too, so beside Geth some of the connections went over that one, and in one run of one way all did. This client's own nodes used only ::1 among each other.

What came of it:

- Two nodes that call each other at the same moment could each end the connection that the other one kept, and then waited for 30 seconds. In random orders of what they say, that happens in 3 of 59 cases. Now one calls again within 5 seconds.
- Two faults of discovery v5, which our consensus client has put right since: over IPv6, two Geths that knew only this client didn't hear of each other, because only the IPv4 address of a record was compared with the place a packet came from. And in small networks a changed record stayed unknown for hours, because every answer put off the next check.

### go-ethereum's own tests

`tools/devp2p.sh` runs go-ethereum's test program for devp2p against a client, in containers without a network, on a chain of 600 blocks that begins with Osaka. This client ran them on 29 December 2026, and eth-rattle 0.3.0 and Geth 1.17.12 a day before. Those of discovery ran while the client spoke v4 and v5 at one port. Those of `eth`, `snap/1` and `snap/2` ran once more with this client and Geth on a chain that begins with Amsterdam, with the same results. Only there do the blocks have lists of accesses, which `snap/2` and one test of `eth` ask for.

| Tests | This client | eth-rattle 0.3.0 | Geth 1.17.12 |
|---|---|---|---|
| Discovery v4 (15) | 15 passed | Not possible: it has no discovery | 15 passed |
| Discovery v5 (10) | 10 passed | Not possible | 10 passed |
| `eth` (26) | 25 passed, 1 failed, and that one passes alone | 23 passed, 3 skipped | 26 passed |
| `snap/1` (5) | 3 passed, 2 not possible | 3 passed, 2 not possible | 3 passed, 2 not possible |
| `snap/2` (3) | 3 passed | Not run | 3 passed |

The one of `eth` is `BlobTxWithInvalidCells`. It wants a node to end the connection with whoever gives wrong cells. Alone it passes. After `GetCells`, the pool has a transaction of the same account with the same number and the same fees, so this client refuses the new one before it looks at its blobs, since that is the most work of all checks. So it has nothing against the node. Geth checks the cells first.

The three that are skipped need `eth/72`. The program itself calls them passed. The two of `snap/1` (`AccountRange` and `GetTrieNodes`) have fixed values of go-ethereum's own chain in them, which begins with older forks. On this chain they fail with every client. All three clients gave the same answers there.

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

- Public networks but [Hoodi](#hoodi), and any client but eth-rattle and Geth
- As many old blocks as the main network's window has, a million
- Old blocks from before Cancun. Headers, ommers and receipts of all forks can be read, but no run had any
- `eth/72` with another client than Geth, and a Geth that keeps its blobs whole
- Routers that change addresses, long connections, and slow ones with blocks as large as the main network's
- Speed, and how it holds up for hours

## Where the ideas are from

The [specifications of devp2p](https://github.com/ethereum/devp2p), the EIPs named above, go-ethereum, and eth-rattle's own network code. No code was copied, except for the binding of libsecp256k1 and discovery v5, which are from our consensus client.

For the sync by snapshots: go-ethereum has the pivot 64 blocks behind the head, many ranges side by side, pieces for large contracts, nodes that are made from the leaves as they pass (its stack tries), healing from the root down, and questions that fit how fast a node answers. Reth collects rows and gives them to its database sorted. Nethermind showed how to keep several nodes busy, what to do with those that have nothing, and that old blocks can wait until the state is here. For `snap/2`, go-ethereum also puts lists into the leaves only and makes the tries in the end. Putting the lists together first, so that the order in which ranges come doesn't matter, is from here. One strict order for all that comes, with one mark, that a node is there only if all below it is right, and the last look at everything are from this client's own design.
