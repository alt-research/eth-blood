# Design

## Packages

| Package | What it does | Access to the host |
|---|---|---|
| `vendor/evm` | The EVM of evm-blood, with RLP, transactions, headers, signatures and the rules of blocks | none |
| `pkg/signer` | Who has signed a transaction: secp256k1, about six times as fast as the EVM's plain way | none |
| `pkg/mpt` | Merkle Patricia tries that change a little at a time | none |
| `pkg/state` | The part of a state that a block needs, and what the block changes in it | none |
| `pkg/store` | State and blocks on disk | files |
| `pkg/chain` | Which blocks are valid; puts them onto the store and moves the head | files |
| `pkg/rpc`, `pkg/live`, `pkg/blob_proofs`, `pkg/rpc_server` | Engine API and JSON-RPC on top of `pkg/chain` ([RPC.md](RPC.md)) | files, network, clock, native code |

## The interface

```
let s = store.Store.open(folder, kv.Config { })?      // linear: ends with s.close()? or s.close_quiet()
s.put_aside                                           // not 0 if a power cut left a batch in pieces: say so in the log
s.is_new()  s.head()                                  // no state yet; {hash, number, root} of the block whose state is here
chain.begin(mut s, state.first_changes(world, codes)?, header)?       // the first state of a network, once

let c = chain.Chain.new(chain.Network { chain_id, blobs }, secret)    // secret: 32 random bytes
let header = c.put(mut s, block)?                     // a block's RLP: run it on the state after its parent, check it, keep it
let built = c.build(mut s, parent, attributes, transactions)?         // a new block, for engine_getPayload; it isn't kept
chain.go_to(mut s, hash)?                             // set the head to a block that is here

s.knows(hash)?  s.header(hash)?  s.header_of(hash)?  s.block(hash)?  s.receipts(hash)?  s.hash_at(number)?
s.account(address)?  s.slot(address, key)?  s.code(hash)?             // in the state after the head
s.account_at(block, address)?  s.slot_at(block, address, key)?        // after one of the last 1024 blocks before it

let part = state.Part.new(secret)                     // to run anything else on the head's state, such as a call
let (out, world) = chain.run_on(mut part, mut s, wants) { mut world, mut codes => ... }?
```

`Chain.put` fails with

- `Invalid { why }`: the block breaks a rule. `BadSignature`, `NotRlp` and `TooLong` mean that its bytes do.
- `NotChecked`: nobody may call this block valid or invalid. Its parent isn't here (`Parent`), its fork isn't one of this client's (`Fork`), it calls a precompiled contract that the EVM lacks (`Contracts`), or a witness lacks something that the EVM looked for (`Assumed`).
- `kv.Error`, `Broken`, `OtherRoot`: the database has a fault. After an error in writing it has to be opened again.

`put` moves the state to the block that it puts, even if that isn't the head of the chain that the consensus client has chosen. So the head for JSON-RPC has to be kept beside it for now.

## The EVM

evm-blood is a private repository, and the machines that build this one have no keys for it. So `vendor/evm` is a copy of its folder `evm` at the commit in `vendor/evm.commit`, with the changes in `vendor/evm.patch`. `tools/evm.sh check CLONE` says whether that is so, and `tools/evm.sh update CLONE COMMIT` makes it anew. The patch makes two fields public that `pkg/state` reads, adds the pairing of `pkg/bn254`, and lets `pkg/signer` find the signers.

## Unloaded state

The EVM wants all state in memory, and takes for empty what isn't there, without a word. It does put everything that it looks for into its `World`, behind what was there before. So `state.Part` gives it a world with what a block names, and looks after the run at what has been added. If the database has any of that, the run was wrong: it is loaded, and the run is done again. A result counts only if the last run has read nothing that wasn't loaded. `state.Steps` does this for each transaction by itself, so that those before it stay.

This is right, but a block can make it slow. If each read depends on the one before, each run finds only one more, so a block of 60 million gas could ask for thousands of runs. The EVM will ask for state while it runs instead. Until then this client isn't fit for a public network.

## Blocks with witnesses

`Chain.check_alone` checks a block with the header of its parent and the nodes and codes that somebody sends along, which are known by their hashes. It is the same code as with a store but for where the state comes from. The EVM marks accounts as used without reading them, such as the precompiled contracts, and those aren't in a witness. Until it says which accounts it has read, such a block fails with `NotChecked.Assumed`, and `agrees` says whether all else came out right.

`apps/replay` takes such blocks through the import and the database instead. Its store has only the parts of the state that the witnesses have (`Store.start_at`, `Store.fill`, `Witness.fill`). It keeps in mind that it isn't whole (`Store.is_whole`), and what it lacks counts as empty. That is fit for tests with real blocks, and for nothing else.

## The trie

A trie in memory is a list of nodes that name each other by their places in the list. A node that isn't known has only its hash. `get`, `set` and `remove` fail with `Missing` when they come to one, before they have changed anything; the caller fetches the node, `reveal` checks its hash (`reveal_known` doesn't, for nodes that were found by it), and the call is made again. So the trie knows nothing of disks, and the same code will serve witnesses, where nodes are found by their hashes.

A leaf has its whole key and an extension a key that leads through it, not only their own part of the way. So neither changes when nodes above them come and go. `seal` computes the hashes of what has changed, and lists the nodes that the database has to write or delete.

## The database

`kv` of Blood's own packages, an LSM tree. The tables are at the top of `pkg/store/keys.blood`. The accounts and slots are there twice: flat, so that reading one takes one lookup, and as nodes of the tries, by their places, so that a changed node takes the old one's room.

A block is one batch: accounts, slots, codes, nodes, the block, what it changed, and which block the state now belongs to. `kv` writes a batch with a checksum and syncs it, so either all of it is there afterwards or nothing. The root is compared before anything is written.

`kv` refuses to open if a sector of its log is missing and a later one is there, since it takes that for damage. A power cut can do this to the batch that was being written. `pkg/store/repair.blood` then keeps all whole batches and puts the rest into a file `lost-N`. If a whole batch comes after the bad place, it is real damage, and the store doesn't open.

`store.settings()` are the settings for a client: a large table in memory, and a sync that keeps the order of the writes but doesn't wait for the disk's own cache. So a power cut may cost the last blocks, which the consensus client then sends again, but never leaves a state between two blocks. `Store.rest` writes the table in memory out when it is a quarter full. A client calls it between blocks; without it a block has to wait for that now and then.

A node from the database isn't compared with its hash when a block is written, since a wrong one leads to a wrong root anyway. Only if the root is wrong, everything is done once more with all nodes compared. If the database is at fault, the error is `Broken` and not an invalid block. For a block that is being built nobody knows the right root, so there the nodes are always compared.

To go back, the changes of a block are turned around and go through the same code as a new block's. The root has to come out as that of the parent, so a fault in the record of a block's changes can't go unseen.
