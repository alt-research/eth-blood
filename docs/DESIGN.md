# Design

## Packages

| Package | What it does | Access to the host |
|---|---|---|
| `vendor/evm` | The EVM of evm-blood, with RLP, transactions, headers, signatures and the rules of blocks | none |
| `pkg/signer` | Who has signed a transaction: secp256k1, about six times as fast as the EVM's plain way | none |
| `pkg/bn254`, `pkg/p256`, `pkg/inverse` | Precompiled contracts on curves, faster than the EVM's plain way ([CRYPTO.md](CRYPTO.md)) | none |
| `pkg/precompiles`, `pkg/bls12`, `vendor/kzg` | Those that need native code, and the EVM's way to all of them | native code |
| `pkg/kzg_setup` | The trusted setup for KZG proofs, one for the whole program | native code |
| `pkg/mpt` | Merkle Patricia tries that change a little at a time | none |
| `pkg/state` | Accounts and slots as the tries hold them, and what a block changes in them | none |
| `pkg/store` | State and blocks on disk | files |
| `pkg/chain` | Which blocks are valid; puts them onto the store and moves the head | files |
| `pkg/rpc`, `pkg/live`, `pkg/blob_proofs`, `pkg/rpc_server` | Engine API and JSON-RPC on top of `pkg/chain` ([RPC.md](RPC.md)) | files, network, clock, native code |

## The interface

```
let s = store.Store.open(folder, kv.Config { })?      // linear: ends with s.close()? or s.close_quiet()
s.put_aside                                           // not 0 if a power cut left a batch in pieces: say so in the log
s.is_new()  s.head()                                  // no state yet; {hash, number, root} of the block whose state is here
chain.begin(mut s, state.first_changes(world, codes), header)?        // the first state of a network, once

let c = chain.Chain.new(chain.Network { chain_id, blobs }, secret)    // secret: 32 random bytes
let header = c.put(mut s, block)?                     // a block's RLP: run it on the state after its parent, check it, keep it
let built = c.build(mut s, parent, attributes, transactions)?         // a new block, for engine_getPayload; it isn't kept
chain.go_to(mut s, hash)?                             // set the head to a block that is here

s.knows(hash)?  s.header(hash)?  s.header_of(hash)?  s.block(hash)?  s.receipts(hash)?  s.hash_at(number)?
s.account(address)?  s.slot(address, key)?  s.code(hash)?             // in the state after the head
s.account_at(block, address)?  s.slot_at(block, address, key)?        // after one of the last 1024 blocks before it

let w = evm.World.new(key)                            // to run anything else on the head's state, such as a call
machine.execute(mut codes, env, mut w, message) { mut w, mut codes, want => s.give(mut w, mut codes, want)? }?
```

`Chain.put` fails with

- `Invalid { why }`: the block breaks a rule. `BadSignature`, `NotRlp` and `TooLong` mean that its bytes do.
- `NotChecked`: nobody may call this block valid or invalid. Its parent isn't here (`Parent`), its fork isn't one of this client's (`Fork`), it calls a precompiled contract that the EVM lacks (`Contracts`), or nobody gave what it reads (`State`).
- `kv.Error`, `Broken`, `OtherRoot`: the database has a fault. After an error in writing it has to be opened again.

`put` moves the state to the block that it puts, even if that isn't the head of the chain that the consensus client has chosen. So the head for JSON-RPC has to be kept beside it for now.

## The EVM

evm-blood is a private repository, and the machines that build this one have no keys for it. So `vendor/evm` is a copy of its folder `evm` at the commit in `vendor/evm.commit`, with the changes in `vendor/evm.patch`. `tools/evm.sh check CLONE` says whether that is so, and `tools/evm.sh update CLONE COMMIT` makes it anew. The patch adds the contracts of `pkg/precompiles` and lets `pkg/signer` find the signers. `vendor/evm-reads.patch` comes on top of it, with all of the next section and nothing else.

## State that is asked for

A block starts with an empty world and gets each account, slot and code from the database when the EVM comes to it. `World.new` makes such a world. In one of `World.whole` everything is there from the start, and what isn't there is empty; tests and the first state of a network use that.

`World.find` and `World.find_slot` give `NOT_HERE` for what wasn't read, and note it as a `Want`: an account, a slot, or the code with a hash. The loop in `run.blood` then leaves with `Exit.Lacks`, before it has paid for the opcode or marked anything as warm. The machine lets the caller's `read` give just that one thing and runs the same opcode again. `Machine.go_on`, the loop over the frames, knows nothing of `read`, so that messages for which all is here cost what they did before. What a caller has to know:

- **Nothing is taken for empty.** If `read` fails, that error comes out. If it gives nothing, or there is nobody to read, the error is `NotGiven`. `World.undo_transaction` then undoes what the transaction has done so far. `pkg/chain` makes `NotChecked.State` out of `NotGiven`, so such a block is neither valid nor invalid.
- **Nothing is paid or marked twice.** A call to an account with a delegation (EIP-7702) needs two accounts and two codes. It asks for all of them before it pays for the first one.
- **Nothing is asked for that the gas isn't enough to read.** The opcode would fail there anyway, and a witness has only what was really read. So a witness that lacks something is an error, and there is nothing to guess.
- **Naming isn't reading.** The coinbase, the precompiled contracts, access lists and the caller of the protocol's own calls are marked as warm (`place`, `place_slot`) and read only if something needs what they hold.
- **An account with slots isn't free for a new contract** (EIP-7610), even if its nonce is 0 and it has no code. The root of its slots, which comes with the account, says so before any slot was read. An account without slots never asks for one.
- **What was read stays** when a frame or a transaction is undone. Only the warm marks go.

`World.changed` gives what is different from what was read, and `World.changed_by_transaction` the same for the transaction that ran last. `state.changes_of` turns the first into changes of the tries.

`apps/reads` shows that this comes to the same as a whole world. It runs official blocks in both ways, compares each transaction, and has readers that fail or keep something back at some point.

The idea that the EVM asks its caller, with codes apart from accounts and found by their hashes, is that of revm's `Database`. Keeping the value from the state beside the one that changes is like Geth's `stateObject`. Unlike there, an error stops the opcode at once: Geth goes on with a zero and looks at the error later. Blood's closures can fail with the caller's own error, so no type for errors is needed in between.

## Blocks with witnesses

`Chain.check_alone` checks a block with the header of its parent and the nodes and codes that somebody sends along, which are known by their hashes. It is the same code as with a store but for where the state comes from. If the witness lacks something, that is `NotInWitness`, with the hash.

`apps/replay` takes such blocks through the import and the database instead. Its store has only the parts of the state that the witnesses have (`Store.start_at`, `Store.fill`, `Witness.fill`). It keeps in mind that it isn't whole (`Store.is_whole`). So if an account or slot isn't in its flat tables, the nodes of the trie have to show that there is none, or the store fails with `Broken`.

## The trie

A trie in memory is a list of nodes that name each other by their places in the list. A node that isn't known has only its hash. `get`, `set` and `remove` fail with `Missing` when they come to one, before they have changed anything; the caller fetches the node, `reveal` checks its hash (`reveal_known` doesn't, for nodes that were found by it), and the call is made again. So the trie knows nothing of disks, and the same code will serve witnesses, where nodes are found by their hashes.

A leaf has its whole key and an extension a key that leads through it, not only their own part of the way. So neither changes when nodes above them come and go. `seal` computes the hashes of what has changed, and lists the nodes that the database has to write or delete.

## The database

`kv` of Blood's own packages, an LSM tree. The tables are at the top of `pkg/store/keys.blood`. The accounts and slots are there twice: flat, so that reading one takes one lookup, and as nodes of the tries, by their places, so that a changed node takes the old one's room.

A block is one batch: accounts, slots, codes, nodes, the block, what it changed, and which block the state now belongs to. `kv` writes a batch with a checksum and syncs it, so either all of it is there afterwards or nothing. The root is compared before anything is written.

`kv` refuses to open if a sector of its log is missing and a later one is there, since it takes that for damage. A power cut can do this to the batch that was being written. `pkg/store/repair.blood` then keeps all whole batches and puts the rest into a file `lost-N`. If a whole batch comes after the bad place, it is real damage, and the store doesn't open.

`store.settings()` are the settings for a client: a large table in memory, and a sync that keeps the order of the writes but doesn't wait for the disk's own cache. So a power cut may cost the last blocks, which the consensus client then sends again, but never leaves a state between two blocks. `Store.rest` writes the table in memory out when it is a quarter full. A client calls it between blocks; without it a block has to wait for that now and then.

All files of the database are mapped into memory: the old ones when it opens, and new ones right after they were written (`Database.join` in `pkg/store/disk.blood`). Without that, `kv` searches the index of a file with a system call for each step, which took three times as long for a slot, and keeps each file open: a state of 14 GB has 968 of them, and most systems allow 1,024. It costs three things.

- If the disk can't read a page of a mapped file, the system ends the client (SIGBUS) instead of giving it an error to report. No wrong answer comes of it. A file that is shorter than it should be is found when the store opens, which a test shows, and a file never changes afterwards.
- A read copies what it wants while it holds the database's lock, and only who holds the lock removes files. So nobody can read in a file that is gone, also not for an old state.
- The index of all files is in memory, 16 bytes for each block of a table. After each step `kv` makes it anew for all files. The last two grow with the state.

A node from the database isn't compared with its hash when a block is written, since a wrong one leads to a wrong root anyway. Only if the root is wrong, everything is done once more with all nodes compared. If the database is at fault, the error is `Broken` and not an invalid block. For a block that is being built nobody knows the right root, so there the nodes are always compared.

To go back, the changes of a block are turned around and go through the same code as a new block's. The root has to come out as that of the parent, so a fault in the record of a block's changes can't go unseen.
