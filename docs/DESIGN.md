# Design

## Packages

| Package | What it does | Access to the host |
|---|---|---|
| `vendor/evm` | The EVM of evm-blood, with RLP, transactions, headers, signatures and the rules of blocks | none |
| `pkg/signer` | Who has signed a transaction: secp256k1, 50 µs each on a Xeon at 2.2 GHz | none |
| `pkg/senders` | A table of signers that were found out, so that nobody does it twice ([CRYPTO.md](CRYPTO.md#who-has-signed-what)) | none |
| `pkg/roots` | Roots of lists, on all cores | none |
| `pkg/bn254`, `pkg/p256`, `pkg/inverse` | Precompiled contracts on curves, faster than the EVM's plain way ([CRYPTO.md](CRYPTO.md)) | none |
| `pkg/precompiles`, `pkg/bls12` | Those that need native code, and the EVM's way to all of them | native code |
| `pkg/heap` | How much freed memory the C library may keep | native code |
| `pkg/kzg_setup`, `vendor/kzg` | The trusted setup for KZG proofs, one for the whole program, and c-kzg-4844 for the blobs of the pool | native code |
| `pkg/mpt` | Merkle Patricia tries that change a little at a time | none |
| `pkg/state` | Accounts and slots as the tries hold them, and what a block changes in them | none |
| `pkg/store` | State and blocks on disk | files |
| `pkg/chain` | Which blocks are valid; puts them onto the store and moves the head | files |
| `pkg/rpc`, `pkg/live`, `pkg/blob_proofs`, `pkg/rpc_server`, `pkg/apart` | Engine API and JSON-RPC on top of `pkg/chain`, with the public port in a process of its own ([RPC.md](RPC.md#what-a-fault-in-one-request-ends)) | files, network, clock, processes, native code |

## The interface

```
let s = store.Store.open(folder, kv.Config { })?      // linear: ends with s.close()? or s.close_quiet()
s.put_aside                                           // not 0 if a power cut left the log with a gap: say so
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

evm-blood is a private repository, and the machines that build this one have no keys for it. So `vendor/evm` is a copy of its folder `evm` at the commit in `vendor/evm.commit`, with patches on top. `tools/evm.sh check CLONE` says whether that is so, and `tools/evm.sh update CLONE COMMIT` makes it anew. Since 0828703 the library itself asks for the state piece by piece, lends large inputs to calls instead of copying them, takes signers from a table, asks the client for the contracts 1, 6, 7 and 0x100 before it uses its own code, ends a run that somebody has stopped, and has the rules of Amsterdam. What is left for the patches, one after the other:

- `evm.patch`: a few functions that the client calls and the library keeps to itself.
- `evm-ahead.patch`: what transactions need that run ahead, in a file of its own, `apart.blood`, with a few lines that notice when something looks at a balance. And `World.let_stop`, by which `Curves.is_stopped` can end a run as well.
- `evm-faults.patch`: why a message has failed, in Geth's words.
- `evm-trace.patch`: somebody can watch a message, opcode by opcode.
- `evm-messages.patch`: `Machine.run_on`, the part of `Machine.transact` after its checks, so that a call that nobody has signed runs by the same code, with prices and a gas limit of its own. And what a trace shows of creations and of the two kinds of gas in Amsterdam.
- `evm-deposits.patch`: the deposit contract is a setting of the network, and the addresses of the protocol's contracts are public.
- `evm-maps.patch`: what a trace has seen is in ordered maps, since a contract chooses the keys.
- `evm-quick.patch`: whoever watches a message without wanting each step gets most of it at the usual speed. Only opcodes that name an account or a slot, start other code or copy the code are run one by one.
- `evm-bogota.patch` adds the [Bogotá rules for Hegota devnet 1 and Orb devnet 1](BOGOTA.md). Frame transactions run in order because authorization, gas accounting and the payer depend on the preceding frames.
- `evm-targets.patch`: whoever keeps codes can keep with them where their jumps may go.
- `evm-codes.patch`: a code is read 64 bytes at once when it is loaded, to find where jumps may go. Vectors say where a PUSH or a JUMPDEST could be, and then it goes from one PUSH to the next. Before, it went byte by byte. A new code of 131,072 bytes takes 0.01 to 0.3 ms now, by what is in it, and took 0.02 to 0.6 ms. The same look finds out whether the code depends on the balance of its account. And the first code of a contract goes when its creation ends. A block of 60 million gas can start almost 3,000 creations with 131,072 bytes each, and all of these codes stayed until the block had ended.
- `evm-lend.patch`: a world gives back the codes that it was given, and accounts with the same code ask for it once ([below](#codes-are-lent)).

A stopped run ends with the error `Halted`, and nobody can take it for a result. When it asks whether it has to, stands under "What a hostile block can do".

## State that is asked for

A block starts with an empty world and gets each account, slot and code from the database when the EVM comes to it. `World.new` makes such a world. In one of `World.whole` everything is there from the start, and what isn't there is empty; tests and the first state of a network use that.

`World.find` and `World.find_slot` give `NOT_HERE` for what wasn't read, and note it as a `Want`: an account, a slot, or the code with a hash. The loop in `run.blood` then leaves with `Exit.Lacks`, before it has paid for the opcode or marked anything as warm. The machine lets the caller's `read` give just that one thing and runs the same opcode again. `Machine.go_on` also passes `read` to the Bogotá ECRECOVER precompile, which can need the recovered account's code. What a caller has to know:

- **Nothing is taken for empty.** If `read` fails, that error comes out. If it gives nothing, or there is nobody to read, the error is `NotGiven`. `World.undo_transaction` then undoes what the transaction has done so far. `pkg/chain` makes `NotChecked.State` out of `NotGiven`, so such a block is neither valid nor invalid.
- **Nothing is paid or marked twice.** A call to an account with a delegation (EIP-7702) needs two accounts and two codes. It asks for all of them before it pays for the first one.
- **Nothing is asked for that the gas isn't enough to read.** The opcode would fail there anyway, and a witness has only what was really read. So a witness that lacks something is an error, and there is nothing to guess.
- **Naming isn't reading.** The coinbase, the precompiled contracts, access lists and the caller of the protocol's own calls are marked as warm (`place`, `place_slot`) and read only if something needs what they hold.
- **An account with slots isn't free for a new contract** (EIP-7610), even if its nonce is 0 and it has no code. The root of its slots, which comes with the account, says so before any slot was read. An account without slots never asks for one.
- **What was read stays** when a frame or a transaction is undone. Only the warm marks go.

`World.changed` gives what is different from what was read, and `World.changed_by_transaction` the same for the transaction that ran last. `state.changes_of` turns the first into changes of the tries.

`apps/reads` shows that this comes to the same as a whole world. It runs official blocks in both ways, compares each transaction, and has readers that fail or keep something back at some point.

The idea that the EVM asks its caller, with codes apart from accounts and found by their hashes, is that of revm's `Database`. Keeping the value from the state beside the one that changes is like Geth's `stateObject`. Unlike there, an error stops the opcode at once: Geth goes on with a zero and looks at the error later. Blood's closures can fail with the caller's own error, so no type for errors is needed in between.

### Codes are lent

The store keeps the codes that were in use lately, ready to run: with their last bytes filled up, and with a list of the places where a jump may go. The database has that list too, right behind each code (`pkg/store/codes.blood`), since finding the places takes longer than reading the code. `--examine on` compares the list with the code.

The list makes a code an eighth longer on the disk, and that has a price. A block that calls 22,500 accounts with a code of 24 KB each took 1.4 s without it and takes 0.9 s, if the system has the files in memory. A block that calls 800 contracts with 64 KB each took 144 ms and takes 172 ms if nothing is in memory, since the disk of that machine is the limit then. With the files in memory these two are the same.

All blocks and all runs ahead want the same ones. In Rust they would share them by counting references. Blood has no value that is shared in this way, so for a long time each world got a copy. That is little for a usual block. But a block can call 22,500 accounts with a code of 24,576 bytes each for 60 million gas, and copied 550 MB then.

Now a code moves. Whoever needs one takes it out of the store's memory, the world runs it where it is, and gives it back when it ends (`World.give_back`), or when the run ahead ends that asked for it. The rules for this:

- **If a code is out, the next one who asks reads it from the database**, and then there are two of it. The memory keeps both, since the next block will need two as well. Both count for its limit.
- **A code that never comes back is no fault**, only a loss of time. So a run that ends with an error needs no care. The database has each code, and nothing takes one out there.
- **Accounts with the same code ask for it once.** The world finds the one that it already has by the hash.
- **When the memory is half full, it becomes the old half**, and what was the old half before goes. A code that is used again comes over to the new one. The bytes are freed after the lock is open again.

### Reading ahead by the list of accesses

Since Amsterdam, a payload brings the list of all accounts and slots that its block looks at, with what the block writes there (EIP-7928). While the block runs, up to all helpers read these from the disk, each with the code of its account, and then make the tries of the slots that change (`pkg/chain/listed.blood`). Its transactions run ahead by the same list, see [below](#by-the-list-of-accesses). On a disk of a cloud, where 16 readers get three times as much as one, that halves the time of a block that nothing is in memory for ([TESTS.md](TESTS.md#lists-that-are-made-to-cost-time)).

**The list is a hint and never decides anything.** The values come from the state itself, and the block makes a list of its own, which has to have the hash of the header in the end. A trie that was made ahead is only taken for the very same changes (`state.Draft`). So a wrong list costs reads that nobody needs, and nothing else.

**A list that is made to cost time.** Its sender can name whatever he likes, since the block turns out to be invalid only at its end. So:

- Nobody reads ahead by a list that has more than a byte for each 20 gas of the block's limit. The longest right one has far less.
- `access_list.decode` refuses more than one account or slot for each 2,000 gas, as the rule of the block itself does.
- The readers stop when the block is over, whether it was valid or not.
- They also stop once the block has asked for more than 64 things that the list doesn't name (`Helpers.notice`). A right list names all that the block asks for, except what the client reads for itself, or for an instruction that then can't pay.
- They load at most half a byte of codes for each gas of the block's limit, and beyond that as many bytes as the block itself has asked for so far (`Helpers.has_enough`). The list doesn't say which codes the block needs: asking for a balance costs as much as a call. So a list can have them load 30 MB for nothing, and as much again as the block really runs, but never more. The codes for which there was no room wait in the order of the list, and whoever has nothing else to do goes on with them.
- One task helps for each 4 KB of the list, so a small block doesn't wake all of them.

## Transactions that run ahead

While a block runs, other tasks run its transactions ahead, each in a world of its own (`Machine.run_apart`). The block goes through its transactions in order as before. It takes what a transaction has left if everything that it depended on is still the same (`World.agrees`), and else runs it again. So whatever runs ahead only has to be fast. It never has to be right, and the order of the tasks can't change what comes out. If two results could be told apart, the block has compared too little.

A task tells the others what its transaction has written (`pkg/chain/guesses.blood`). Those after it start with the last such value, as a guess, and run again if it changes, up to 8 times. That way a transaction that depends on another one can still be ready when the block comes to it. If a guess was wrong, `World.agrees` finds that out like everything else, and what has only been guessed is never kept as if it were from the state: if the block doesn't have such an account or slot itself, it says no.

Most transactions change balances that others change too: the miner's, or that of a contract that many send to. So a balance only has to be the same if something has looked at it. If not, it has to be enough for all that was spent, and what was added or taken away is added to the balance that is there then.

| What a transaction can depend on | Where that is noticed | Test in `pkg/chain/ahead_tests.blood` |
|---|---|---|
| The nonce of its sender | It runs with the one that it names. `World.agrees` compares that with the block's, and says no if the block doesn't have the account | the nonce of the sender |
| Other nonces: the address of a new contract, and whether one is there already | `World.agrees` | a contract at the same place |
| A balance itself: BALANCE | `World.note`: whoever finds an account has looked at its balance, unless the next question is only whether it is empty or lacks its code | a balance that a contract asks for |
| The balance of the running account: SELFBALANCE, SELFDESTRUCT | Before a code runs, `World.look_at`, if the code has one of these opcodes anywhere (`looks_at_itself`), or if it is the code of a creation. The opcode itself needs no change | a balance that a contract asks for; a new contract that asks for its own balance; the end of a contract that somebody else empties |
| Whether a balance is enough, for the fee or for a value | `World.can_spend` keeps the least that the account needed at the start. If it wasn't enough, that counts as a look | whether the sender can pay; whether a contract has enough to send |
| Whether an account is empty: the gas for a new one, EXTCODEHASH, the heir of SELFDESTRUCT, the refund for a delegation (EIP-7702) | `World.is_empty` counts as a look, unless a nonce or a code already says no | whether an account is empty; whether somebody who signs a delegation has been there |
| A code, also through a delegation | `World.agrees` compares the hashes. If somebody before has given an account a new code, nobody guesses it, and the transaction runs in the block | a code |
| A slot, and its original value, which decides about the gas of SSTORE | `World.agrees`. At the start of a transaction both are the same | a slot |
| Storage that has to be empty for a creation (EIP-7610) | Only an account with a nonce or a code can get slots, and both are compared | - |
| An account that came or went earlier in the block | Its nonce and its code. One that ends is gone only if it is as young as its transaction, and then it was never there for others | a code |
| The miner | Nothing special: each fee is added like any other ether | all; and a balance that a contract asks for |
| The gas and the blobs that are left in the block | `Run.has_room` | the room that is left in the block |
| What the protocol's own calls have written before the first transaction | They are in the block's world, so these slots are compared like others | the official tests for EIP-2935 and EIP-4788 |
| The transaction's number, in the block's own list of accesses | A run ahead leaves its notes without it, and `World.take` puts it in. A balance that nobody has looked at may have been another one: what was added or taken is the same, so the notes move with it | all that a transaction leaves is taken |
| Withdrawals, and the calls of the two queues | They come after the last transaction, and nothing runs ahead of them | - |
| Transient storage, warm accounts and slots, refunds | They begin anew with each transaction | transactions that have nothing to do with each other |
| Number, time, prices, hashes of blocks | They are the same for the whole block | - |
| A precompiled contract that the EVM lacks | The run ahead gives nothing, and the block says that it isn't checked | - |

Each of these tests has two transactions. The second one runs ahead without a guess, with the right guess, and with a guess about a first one that isn't in the block at all or that is replaced by another one. The result has to be the same as with one after the other, and it has to be taken or not taken as it should.

What the state was before the block is read once for all tasks, and kept beside the guesses. For balances that are only added to, a guess is the sum of what all earlier transactions have added. These sums are kept, so that a long list isn't gone through each time.

The tasks read through the service `state.Source`, which has one layer for a store (`store.Now`) and one for a witness. A read never says "nothing" unless it is sure of that. If the disk fails, a value can't be read, or a store that isn't whole can't tell, the answer is "unknown", and the run gives nothing. Then the block comes to the same place, asks the store itself, and gets the error. So a fault in the database never looks like an empty account.

No task reads anymore when the block is over, whether it ended well or not, since the tasks are joined first (`pkg/chain/helped.blood`). Only then does the store write. So all of them see the state before the block without holding a snapshot, and a block that fails or that goes back to another branch leaves nothing of them behind. What stays from block to block is a memory of codes, each known by its hash. It has a lock of its own. A read takes the database's lock only to look into the tables in memory and to see which files there are, and reads the files without it, so that slow disks don't make the tasks wait for one another (`pkg/store/look.blood`).

### Which transactions run ahead, and who runs them

A run ahead has a price beside the transaction's own work: somebody writes down what it leaves, the others hear of it, and the block compares and takes it. On a server that was 8 µs for each plain transfer, and the block needs 1 to 3 µs to run one itself. In a block with 2,857 transfers of one sender, each one depends on the one before, so everybody ran after the same account. That block took 51 ms with 12 helpers and 27 without. So:

- **What only moves ether doesn't run ahead** (`is_simple`): a transaction to an account without code, with less than 500,000 gas and no input, access list, blobs or delegations. A helper reads the two accounts, 16 transactions at a time, so that the block doesn't wait for the disk. If it finds a code at the target, the transaction runs ahead like any other, and whoever is free takes it. Whoever sends something else in the same block and gets ether from such a transaction may not have been able to pay before, so the others are told of these gifts at the start (`show_gifts`).
- **One task runs the transactions of a sender, one after the other** (`run_line`). They almost always depend on each other, at least by the nonce. The second one may begin only when the first one has run, ahead or in the block. Those with 500,000 gas or more don't wait: they may take long, and often only their nonces depend on each other, which others guess at once. If a whole block has one sender and none with much gas, there is nothing to win, and nothing runs ahead
- **Small blocks get fewer helpers** (`worth`): one for each 2^20 of gas, but no more than there are senders, and one more for each 64 transactions that only move ether
- **Only news that may matter wakes somebody.** If nobody has begun a transaction that comes later, a changed guess makes nothing old (`Signals.furthest`)
- **What a lock guards is small.** Blood moves all of it out of its place and back at every look ([BLOOD.md](BLOOD.md)), and tasks without work look at all places. What a transaction has left takes some hundred bytes, so it lies in a list of one behind the lock.
- **Some begin with the largest.** A third of the helpers take the transactions with the highest gas limits first (`large_ones`), since the block waits longest for one of those that has only just begun when its turn comes. Another third looks at the simple ones first. The last helper begins with what every block reads after its transactions: the two queues, and the accounts that get withdrawals.


### By the list of accesses

Since Amsterdam a block comes with a list of all that its transactions look at and change, with each change and the number of the transaction that makes it (EIP-7928). So whoever has the list knows what each transaction will find, before any of them has run (`pkg/chain/told.blood`). With it nothing depends on anything: 48 transactions of one sender that all write the same slot run on 16 cores at once.

**The list is a guess like all others.** The header has only its hash, so whoever makes a block can write into it what he likes. The block takes a run only if `World.agrees`, as ever, and at the end it compares the list that it has made itself with the header's hash. If the list is right, all guesses are right. If it is wrong, the block is invalid, and it finds that out by what it does itself. Nothing is refused because of something that the list says or leaves out, but a list that can't be read or that is longer than the gas allows.

What is different from a run with the guesses of the others:

- It begins at once, also after others of the same sender, and tells nobody what it has written. It doesn't run again either: the list doesn't change.
- **With few helpers the block does a large first transaction itself** (`Signals.leave_first`), that is, if there are more large ones than helpers. Otherwise three helpers begin with the first three of four, the block waits for the first, and nobody begins the last one before that.
- The block also waits for a run that began while it was at the transaction before. By the guesses of others it doesn't, since such a run mostly began anew with what that transaction has left. Without this, four transactions of 15 million gas took 171 ms on a laptop with four threads instead of 99.
- **Once the block has come to a transaction, its run goes by what the block has** (`Asked.is_here`). It compares what it has read so far, and ends if something is wrong. What it reads from then on comes from the block and no longer from the list.
- **The first lie that shows ends it** (`Signals.was_misled`): when the block can't take a run that went by the list to its end, or when it has asked for more than 64 accounts or slots that the list doesn't name. From then on nobody reads ahead by the list, and everything runs by the guesses of the others, as in Osaka.
- Some lies show before a run even begins. An account without a nonce and without a code can't have slots, so if the list says otherwise, nobody runs with that. A code that the block itself sets isn't guessed, with a list or without one.

All limits [below](#what-a-hostile-block-can-do) hold for these runs too, since a list may be right and the block hostile nevertheless, or the list a lie.

`apps/reads` runs each valid block of Amsterdam once more with its own list and with up to four wrong ones (`apps/reads/wrong.blood`): with other values, nonces and balances, without an account or a slot, with changes that come sooner or later, and with codes and slots that nobody writes. The receipts, the block's own list and the root have to be the same each time.

### What a run ahead leaves

The block has to compare and take what others have made, and that is only worth it if it is cheaper than running the transaction itself, which takes 14 µs for a transfer of a token. All that others have written lies in the caches of their cores, so each piece that the block looks at costs it as much as many steps of a contract. So:

- **A run leaves two lists** (`evm.Left`), one of accounts and one of slots, each entry with the value before, the value after and what the transaction depends on. `World.agrees` goes through them once and notes where the block has each of them, and `World.take` goes through them once more with these notes. Before, a run left its whole world with its maps, and the block searched them.
- **It leaves its receipt almost done**: the bloom filter and the bytes of its logs (`Note`). Only the gas so far is missing.
- **The block frees nothing** (`Helpers.put_away`, `free`). It took as long to give back the many small pieces as to take over what is in them. Now a task does that beside the end of the block.
- **A helper keeps the memory of its world** for the next transaction. All its parts begin anew (`World.anew`), only the room for the lists and maps stays.
- **There are as many heaps as cores**, up to 16 (`pkg/heap`), since the helpers wait for each other at the locks of glibc's heaps.
- **The block waits for a run whose guesses hold** (`Asked.still_holds`). When the block comes to a transaction that is still running, the run compares its guesses with what the block has now. If they are right, the block waits until its end, however much time it has lost so far, since beginning again would take longer.

None of this decides what is right. That is still only `World.agrees`.

Milliseconds from `newPayload` to `VALID` for blocks that the client itself has built, when it knows their transactions, on 32 cores of a server where nothing else ran. The four programs took turns; each number is the middle one of three times five blocks. "Before" is the version that ran ahead without all of this.

| Block | Before | Now | Without helpers | eth-rattle |
|---|---:|---:|---:|---:|
| 2,857 transfers of one sender | 21.9 | 22.1 | 20.3 | 38.4 |
| 2,857 transfers of as many senders | 59.8 | 48.6 | 63.4 | 93.8 |
| 550 calls of a token by one sender | 15.1 | 13.9 | 12.9 | 42.4 |
| 550 calls of a token by as many senders | 30.1 | 20.5 | 21.5 | 26.8 |

One sender alone is no work for helpers. In this measurement they cost 1 to 2 ms there. In another one, with five rounds, it was 21.4 against 20.6 ms for the transfers and 13.4 against 13.4 for the token, which is less than the rounds of one program differ. Two changes against it (no helper at all for transfers between a few accounts, and one task for the trie of accounts if only a few have changed) made no difference, so they were left out.

Of blocks of the main network, 147 real ones took 36.2 ms on average with 16 cores, and 50.2 before. eth-rattle took 38.5 in the same five rounds. In each round half of the blocks took less than:

| Round | 1 | 2 | 3 | 4 | 5 |
|---|---:|---:|---:|---:|---:|
| Before | 50.0 | 49.0 | 48.7 | 51.9 | 47.4 |
| Now | 34.9 | 36.6 | 35.3 | 36.2 | 35.8 |
| eth-rattle | 39.0 | 37.7 | 37.3 | 39.2 | 37.2 |

### What a hostile block can do

A block could be made so that nothing that runs ahead is of any use. The worst ones have contracts that read a slot which the transaction before has changed: with the right value they end at once, and with a wrong guess they go on until all of their gas is burnt. Without the limits below such a block took 40 times as long as without runs ahead. So:

- **A run that nobody needs is stopped** (`World.must_stop`). It asks whether the block is over or has left it alone (`Curves.is_stopped`, by the layer `Until`): at least once for each 5,400 gas or so, and besides before each call and creation, before it gets a part of the state, between pieces of 32 KB of a long hash, and while many changes are undone. A precompiled contract can't be stopped, so one that costs more than a million gas doesn't run ahead at all.
- **The block may lose a quarter of its time so far, and a millisecond** (`Signals.room`). Lost is what it waits for in vain or longer than it would have needed itself, and the time to look at what is of no use. Once that is used up, it doesn't wait anymore. It then takes only what is ready.
- **All runs ahead together may burn three times the gas** of the block so far and of a full block (`MOST_BURNT`). Beyond that they end, and the block goes on alone. That limit needs no clock.
- **Runs ahead may load only so many bytes of codes**: one transaction 2 MB (`MOST_CODE`), which is 85 of the longest ones, and all together half a byte for each gas of a full block (`GAS_FOR_CODE`), which is 30 MB for 60 million gas. Two that need the same code at the same time can't share it, so the second one reads it from the database and checks it again. Of 147 blocks of the main network, half loaded less than 4 MB with 12 helpers, and none more than 15.7 MB. This limit needs no clock either.

The second limit looks at a clock, so it differs from run to run. It can only decide who runs a transaction, never what comes out: whatever is taken has to agree in any case, and whatever isn't is run by the block. `apps/reads` shows it: it runs each block with runs ahead that end at once, that end at some transaction, that end by their gas only, that never end, and with the limits of the client, and the receipts, access marks and roots have to be the same as without any.

**Nothing of a stopped run counts or stays.** It ends with the error `Halted`, whatever frames are open, and `Machine.run_apart` then gives nothing at all. The next transaction clears the machine as always. `apps/reads` stops each transaction of all official tests at its first question, at its last one and at one between them, on the machine that then runs it for good. The tests in `pkg/chain/ahead_tests.blood` do that with a trap, and `apps/reads/blocks` has blocks full of them.

These blocks were made to lose as much time as possible, by eth-rattle's tool for random blocks with a part for this (`tools/hostile-blocks.sh`). Each has as many transactions as fit into 60 million gas, or 300 for the first three, which need little gas if all goes well. The times are milliseconds from the witness to the root without helpers and with 12, on a server with 32 cores where nothing else ran, and how many times as long it took with 12 and with 5. Each is the middle one of three runs.

| What each transaction does | Alone | 12 helpers | times | 5 helpers, times |
|---|---:|---:|---:|---:|
| Loops with a hash if a slot isn't what the one before has left (`trap`) | 19.4 | 20.6 | 1.06 | 1.06 |
| The same with many hashes in a line, without any jump (`trapline`) | 18.9 | 20.1 | 1.06 | 0.99 |
| The same with a long call of a precompiled contract (`trapfine`) | 19.4 | 19.1 | 0.98 | 0.98 |
| Adds one to the same slot (`count`) | 73.8 | 74.6 | 1.01 | 1.01 |
| Adds one to the same slot, and hashes until its gas is gone (`slot`) | 74.7 | 76.1 | 1.02 | 1.02 |
| Reads a slot that the hash of a common one names (`path`) | 74.2 | 84.3 | 1.13 | 1.09 |
| Writes one slot very often, and then others (`writes`) | 7.2 | 8.1 | 1.12 | 1.17 |
| Reads and writes many slots, a million gas each (`slots`) | 7.1 | 8.3 | 1.17 | 1.19 |
| The same with 15 million each (`slots`) | 21.5 | 29.7 | 1.39 | 1.38 |
| Asks for the sizes of 600 long codes (`codes`) | 16.9 | 18.5 | 1.09 | 1.05 |
| Asks for the sizes of 84 other long codes than the one before (`window`) | 29.4 | 32.0 | 1.09 | - |
| The same with 300 long codes (`window`) | 17.2 | 19.6 | 1.15 | - |
| Asks for the balances of many accounts (`accounts`) | 31.6 | 34.1 | 1.08 | 0.92 |
| Reads slots in a line in the code of a creation (`newread`) | 9.9 | 11.9 | 1.20 | 1.18 |
| Hashes its own balance, which each one before has raised (`balance`) | 128.2 | 125.2 | 0.98 | 0.97 |
| Reads much, and at the end the slot that all write (`last`) | 79.8 | 51.8 | 0.65 | 0.46 |

Without the limits and the stops, the first three had taken 292, 488 and 889 ms. `reads --time` says it for all kinds. Those that aren't in the table take between 0.12 and 1.2 times as long with helpers as alone: where transactions have nothing to do with each other, helpers make a hostile block faster too, up to eight times.

**Blocks of Osaka whose transactions depend on each other are the slowest that we know of, apart from those that wait for a disk.** Each of four transactions changes a slot that the next one reads, so whatever runs ahead is for nothing, and all the work happens on one core. The time of `engine_newPayload` for 60 million gas in milliseconds, on the server from [AMSTERDAM.md](AMSTERDAM.md#what-a-hostile-block-costs), the middle one of five (`tools/heavy-blocks.py`):

| | Side by side, 16 cores | 4 | In a line, 16 cores | 4 |
|---|--:|--:|--:|--:|
| Proofs of blobs, always the same one | 5 | 4 | 6 | 5 |
| Proofs that are all different, by the number in the slot | | | **1,590** | 1,590 |
| Signatures, by contract 1, the same in each transaction | 278 | 277 | 287 | 285 |
| Signatures that are all different, by the number in the slot | | | 987 | 985 |
| Hashes of a megabyte | 246 | 247 | 858 | 855 |

A slot has 12 seconds, and the time grows with the gas of a block. In Amsterdam the block's list says what each transaction reads, so they run side by side.

**What a contract has given is kept for the rest of the block** (`pkg/chain/known.blood`), so a transaction that ran ahead for nothing doesn't ask the same again. That is for the contracts of `evm.Curves` that take 30 µs and more. The key is the whole input, and a hash of it with a secret of the folder says where it lies. 32 MB at most are kept, and then nothing more. Nobody can have bytes copied that he hasn't paid for: sums and pairings have a price for each point, and of the others only inputs of the right length are kept, or the bytes that the contract reads. eth-rattle does the same, and Geth, Reth, Nethermind and Besu keep results from one block to the next as well.

**It doesn't help if the inputs depend on the slot too.** Then a run ahead with the wrong slot has asked for other things. eth-rattle also goes on as if a proof were right, while other cores check it. We don't: a hostile transaction only has to begin with one wrong proof, and what comes after it depends on that answer. So the worst case stays the same. Keeping what nobody asks for again costs about 3 % there. The 147 real blocks take as long as before: 20.8 against 21.1 ms with the head on 16 cores, and the rounds overlap.

So blocks of 70 ms and more lose up to 13 %, and shorter ones up to 20 %. One kind goes beyond that: four transactions with 15 million gas each that read and write many slots lose 8 ms of 21.5. That is 2 ms more than the block may wait. Probably the block itself gets slower while four others fill as much memory beside it, but nobody has measured that. A block that takes much less than 6 ms can lose more than half, since a millisecond is always allowed. `tools/reads.sh` counts the gas that runs ahead burn in such blocks, without any clock.

Before all runs ahead together had a limit for codes, blocks with long codes were the worst: 12 tasks copied 170 MB for transactions that each ask for the sizes of 84 other codes, and that took up to 1.9 times as long as alone.

Without a jump there are fewer chances to stop, so more blocks have one step again and again in a line, as long as the code or the gas allows. On a laptop with 5 helpers these blocks take 12 ms alone. Before EXP and reads of the state asked, 300 transactions with EXP made it 32 ms, and with SLOAD of slots that nobody had read 27 ms. Now all of them, with EXP, SLOAD, CODECOPY, MCOPY, LOG0, MULMOD, additions and growing memory, take at most 13.3 ms. That holds for codes of 24,576 bytes. Amsterdam allows 65,536, and [has blocks of its own](AMSTERDAM.md#what-a-hostile-block-costs).

Code that runs in a creation may be twice as long. 21 transactions of 16 million gas, each with 49,152 bytes of EXP, SLOAD or long hashes in a line, take 10 to 10.5 ms alone and 1.15 to 1.2 times that with 12 helpers.

### Calls that hand over much for little gas

A call names a part of the caller's memory as its input. Whoever copies that for each call lets a contract pay once for 2 MB, and then have them copied thousands of times for 100 gas each. So a call with more than 1 KB of input gets the caller's memory itself until it ends, and nothing is copied. The contracts for hashes take their gas before they look at the input. One transaction with 16 million gas that hands over 2 MB again and again, in milliseconds without helpers (`tools/hostile-blocks.sh`; with 12 helpers it is at most 0.5 ms more):

| Who is called | Before | Now | eth-rattle |
|---|---|---|---|
| An account without code | 8,400 | 19.6 | 20.3 |
| Signature recovery, with 1 gas, which isn't enough | 7,700 | 13.2 | 18.3 |
| SHA-256, with 1 gas | minutes | 13.3 | 19.8 |
| The identity, with 1 gas | 7,800 | 13.3 | 18.8 |
| The other contracts, with 1 gas | up to 7,900 | 13.4 to 15.4 | 18.5 to 24.5 |
| Signature recovery, with all of the gas | 356 | 0.8 | 1.4 |
| SHA-256, with all of the gas | not measured | 58.0 | 113.9 |
| The identity, with all of the gas | 21.6 | 6.9 | 9.7 |
| Addition on bn254, with all of the gas | 3,700 | 13.5 | 22.7 |

The idea to let a transaction read what the last one before it has written, and to run it again if that changes, is Block-STM's. Reth takes results that ran ahead in the same way, with balances that are added, and so does eth-rattle. Unlike Block-STM, the block here has one task that goes through it in order, so nothing has to be marked for others to wait, and nobody has to find out when all is done. The gas for each helper is eth-rattle's number, and to run a sender's transactions one after the other is an idea of Nethermind's.

## Blocks with witnesses

`Chain.check_alone` checks a block with the header of its parent and the nodes and codes that somebody sends along, which are known by their hashes. It is the same code as with a store but for where the state comes from. If the witness lacks something, that is `NotInWitness`, with the hash.

`apps/replay` takes such blocks through the import and the database instead. Its store has only the parts of the state that the witnesses have (`Store.start_at`, `Store.fill`, `Witness.fill`). It keeps in mind that it isn't whole (`Store.is_whole`). So if an account or slot isn't in its flat tables, the nodes of the trie have to show that there is none, or the store fails with `Broken`.

## The trie

A trie in memory is a list of nodes that name each other by their places in the list. A node that isn't known has only its hash. `get`, `set` and `remove` fail with `Missing` when they come to one, before they have changed anything; the caller fetches the node, `reveal` checks its hash (`reveal_known` doesn't, for nodes that were found by it), and the call is made again. So the trie knows nothing of disks, and the same code will serve witnesses, where nodes are found by their hashes.

On several cores, each trie of slots is the work of one task, the largest first, and then each of the 16 parts of the trie of accounts (`Changes.apply_with_tasks`). The store keeps these parts in memory from block to block.

If 32 slots or more of one account change, each of the 16 parts of that trie is work of its own. For real blocks that makes no difference (25.4 against 25.8 ms with 16 cores, 42.8 against 41.5 with 4, and the rounds overlap). It is for a block that spends all of its gas on writes in one contract, where a single task had the whole trie: 55.8 ms instead of 101.9 with 16 cores and 64.7 instead of 102.2 with 4, the medians of seven turns (`tools/heavy-blocks.py writes`).

Helpers without work make the next tries of slots before the block is done (`pkg/chain/drafts.blood`), out of what most transactions will have written by their guesses. A draft counts only for the very same changes of the very same trie, which `Changes.apply_with_tasks` compares, so it is always right or of no use. If a transaction changes after that, somebody makes the draft anew, for at most 12 plans in a block.

A root that comes out this way only counts if it is the one in the header. If not, or if a node is missing, the changes go through the code for one task, which finds out whether the block or the database is at fault.

A leaf has its whole key and an extension a key that leads through it, not only their own part of the way. So neither changes when nodes above them come and go. `seal` computes the hashes of what has changed, and lists the nodes that the database has to write or delete.

## The database

`kv` of Blood's own packages, an LSM tree. `vendor/kv` is a copy of it, since a client needs a few things that it doesn't have: `vendor/kv*.patch` are the changes, and `tools/kv.sh` makes the copy anew. The tables are at the top of `pkg/store/keys.blood`. The accounts and slots are there twice: flat, so that reading one takes one lookup, and as nodes of the tries, by their places, so that a changed node takes the old one's room.

A block is one batch: accounts, slots, codes, nodes, its header, where the rest of it lies, and which block the state now belongs to. Its bytes, its receipts and what it changed lie in [files of their own](#old-blocks). `kv` writes a batch with a checksum, so either all of it counts afterwards or nothing. The root is compared before anything is written.

The file `FORMAT` beside the database has the number of the format. `pkg/store/format.blood` reads it before anything else, and writes it into a new folder before the database is there. A folder with a higher number, or one below the oldest that the program knows, doesn't open: the client says which version it needs, and changes nothing. A folder without the file is from before there was a number. Whoever makes a change that an older program can't read raises `FORMAT`, and also `OLDEST_FORMAT` if the new program can't go on with older folders.

**Format 7 goes on with a folder of format 6,** and with none that is older. The first start writes 7 into `FORMAT`, also one with `--examine on`, and from then on the older version refuses the folder: whoever may want to go back makes a copy before. The files stay as they are until a merge writes them anew, and only then their filters have a secret ([why](#keys-that-others-choose)). `bigstate renew FOLDER GENESIS` does that with all files at once while the client is stopped. It needs as much room again as the files have.

A folder from before format 6 is refused in words, also with `--examine on`, and every file stays as it is. So the older version still goes on with that folder. To use the new one, sync or import the chain into another folder. [TESTS.md](TESTS.md#how-long-a-new-folder-takes) says how long that takes.

### Keys that others choose

Anybody can make a contract and write slots with the numbers that he likes, or send names in a request. If a table finds a key by a hash that everybody knows, he may choose keys that all lie in one place, and then each lookup there goes through all of them. So each table whose keys others choose has a hash with a secret, SipHash-1-3, or an order instead of a hash. December 2026:

| Table | Who chooses the keys | How a key is found | At worst |
|---|---|---|---|
| Index of the fronts (`vendor/kv/front.blood`) | Anybody: slots, and with work the addresses of accounts and the hashes of codes | SipHash, with the folder's secret | Even |
| Filters of the files, since format 7 (`vendor/kv/sst/filter.blood`) | The same | SipHash. Each file has the secret of the folder that it was made in | A file is looked into for 1 of 100 keys that it doesn't have |
| Filters of files from before format 7 | The same | `wyhash` with a number that everybody knows | Each file whose range has the key is looked into: see below |
| Tables in memory of the database (`memtable.blood`) | The same | One of four parts by `wyhash`, and in there a list in order | All keys in one part: a few steps more |
| What a flush or a merge puts together by account (`groups.blood`) | Addresses, only with 2^64 tries for the trick of `wyhash` | `wyhash`, with another number after 128 steps for one key | Made anew once for each such number |
| Accounts and slots of a block (`vendor/evm/world.blood`), and all that is guessed or read ahead (`pkg/chain`) | Anybody | SipHash, a secret of the process | Even. For the 64 locks of the guesses a fixed product chooses, so many tasks can be led to one lock |
| Codes that are ready (`pkg/store/look.blood`), codes and nodes of a witness (`pkg/chain/witness.blood`) | Anybody | SipHash, the folder's secret, or one of the process | Even |
| What contracts have given in a block (`pkg/chain/known.blood`) | Anybody | SipHash, a secret of the process, and the whole input is compared | Even |
| Waiting transactions, senders, blobs (`pkg/live`, `pkg/senders`) | Anybody | SipHash, a secret of the process | Even |
| Nodes, calls, sessions, announced transactions (`pkg/net`, `pkg/peers`, `pkg/seek`, `vendor/discv5`) | Anybody | SipHash, a secret of the process | Even |
| Codes that a sync asks for (`pkg/snap/look.blood`) | Anybody, and the node that answers | SipHash, a secret of the process | Even |
| Answers that the public port keeps (`pkg/apart/memory.blood`) | Anybody | SipHash, a secret of the process | Even |
| Names in a JSON object (`pkg/rpc`) | Anybody | One after the other, in the order that they came | 10,000 accounts or slots in one request: 0.16 to 0.18 s on a Mac |
| Headers, hashes and tips of blocks (`pkg/live/notes.blood`, `pkg/rpc/desk.blood`) | Whoever makes blocks, by trying hashes | `std.Map`, without a secret | At most 12,288 and 50,000 blocks that are valid. Each hash costs a try, and each key a block |
| Numbers of blocks, files, places and questions (`pkg/peers/desk.blood`, `pkg/seek`, `pkg/snap/heal.blood`, `pkg/rpc_server`, `vendor/kv`, `vendor/evm`) | Nobody else: the client counts them | `std.Map`, without a secret | - |

`std.Map` and `std.Set` have no secret, and with chosen keys they are slow at once ([BLOOD.md](BLOOD.md)). The secret of the folder is in `state/secret`, 64 random bits from the first start. Those of the process are new with each start.

**Why not `wyhash` with a secret.** It mixes 8 bytes at a time by multiplying them, and if they equal a constant that everybody can read, the product is 0, and with it everything before is forgotten, whatever the secret is. The number of a slot is 32 bytes that anybody chooses. So one can write down as many slots of a contract with one hash as one likes, without a single try. In the index of the fronts, a slot that isn't there took 788 µs among 120,000 of those before that had a secret, and 0.67 µs since then (a Mac, one task). `vendor/kv/front_tests.blood` has the test.

**What the filters cost.** One such slot in each file is enough, and then its filter says of all others that they may be there. So for a slot that is in no file, one of each level is searched, and all of level 0. Measured on a database with 24 million rows in 25 files, 1.6 GB, half of whose rows somebody has chosen like that. One block's worth of lookups, 28,000 at random places, three turns each, on a server where other tests ran at the same time (December 2026). "Mixed" is the same database after two million more rows from format 7, when 9 of 25 files still had a filter without a key, and "new" is after `renew`, which took 19 s:

| 28,000 lookups | Tasks | Old files | Mixed | New files |
|---|--:|--:|--:|--:|
| Nothing in memory: chosen, and not there | 16 | 9.7 to 11.7 s | 0.94 to 1.16 s | 0.10 s |
| the same, chosen and there | 16 | 7.7 to 9.4 s | 5.2 to 6.2 s | 4.5 to 5.0 s |
| the same, ordinary, and not there | 16 | 0.09 to 0.10 s | 0.13 s | 0.10 to 0.11 s |
| the same, ordinary and there | 16 | 4.5 to 5.2 s | 4.6 to 4.9 s | 4.5 to 5.1 s |
| the same, chosen, and not there | 1 | 19.9 to 20.8 s | 3.8 to 4.1 s | 0.47 s |
| Everything in memory: chosen, and not there | 16 | 82 to 101 ms | 15 to 17 ms | 8 ms |
| the same, ordinary, and not there | 16 | 12 to 13 ms | 10 ms | 8 to 9 ms |
| the same, chosen, and not there | 1 | 560 to 604 ms | 82 to 86 ms | 28 ms |

- **With new files, chosen keys cost what others cost.** The 5 s for rows that are there are this disk's limit, about 6,000 reads a second.
- **A folder from format 6 is safe from this only once none of its old files is left.** While it still has some, the gain grows with each file that a merge writes anew. The last level gets that late: only where its rows change. Whoever doesn't want to wait stops the client and runs `bigstate renew FOLDER GENESIS`. `bigstate tables FOLDER GENESIS` says how many files are still old. A folder that was made with format 7 has none.

### What is on the disk when

A block has its answer once its bytes are in a file of `history` and a small batch that names it is in the log's file, before either is synced (`pkg/store/sync.blood`). The state after it [comes later](#the-state-after-a-block-comes-after-the-answer). From then on the block outlives the client, however that ends. A loss of power can still take it, until the client has synced the log, which it does right after the answer and beside everything else. Then the client starts with an older head, and gets the lost blocks from the consensus client again. These rules hold:

- **A kill at any moment loses nothing that had an answer**: no block that was `VALID`, and no choice of the head.
- **A loss of power takes only what no sync has covered**, at most 16 blocks. It never leaves a wrong state, and never a choice without its block. Geth has the same rule: its Pebble store writes without a sync, and a comment there says that recent data may be lost if the machine fails.
- **One log.** Blocks, moves of the state, the choice of the head and the index of transactions are batches in the same log. What comes later never counts without what came before.
- **At most 16 blocks or 64 MB wait for their sync.** Then the next batch waits for the sync that is under way, and begins one itself only if that wasn't enough. So if the disk is slower than the blocks, the blocks wait for it, and the client says so once. 16 blocks are three minutes of the main network, which a consensus client gives again in seconds, and 64 MB are about three of the largest: a block has up to 8 MB, its receipts can have as much again, and what it changes is a few MB.
- **Nothing old goes before the new is safe.** The old log is synced in full before the first batch goes into a new one, and a table counts only after that.
- **What the log names is on the disk before the log is.** A batch says where the block's bytes lie in the files of `history`. So the files with new bytes are synced first, with the name of a new one, and then the log. If that fails, the log isn't synced either, nothing gets written anymore, and closing the client doesn't save the table in memory, since its last rows may name bytes that are lost.
- **A start compares the bytes of the last blocks with their checksums**, those that no batch says were on the disk. The first batch that names bytes which aren't there counts like one that isn't whole: the log ends before it.
- **A write or a sync that fails ends all writes.** From then on the consensus client gets an error and never `VALID`, also for blocks that were valid before, and the client says once on stderr why, and that it has to start again. A second sync proves nothing: Linux tells of a failed write only once to each open file, and may have dropped the bytes. So nobody opens the log anew to sync it while another sync is under way, and the one who syncs beside the answers keeps it open from one sync to the next.
- **A start writes again what no sync has covered.** Before a new start believes what it reads from the log, it writes all of it once more that isn't noted as synced, into the same place, and syncs that (`write_again` in `pkg/store/repair.blood`). Otherwise it could read bytes from memory that the disk never got, since after a sync that failed Linux takes them for written, and a new sync would say that all is well. If that fails too, the client doesn't start.
- **Whoever has no such syncer syncs each batch**, as `apps/replay` and the tests do.

After a loss of power any sector that wasn't synced can be missing, also one of an earlier batch while a later batch is whole. `kv` refuses to open such a log, since it can't tell it from a damaged disk. So each batch says up to which entry the log was synced when it was written. `pkg/store/repair.blood` keeps all batches before the first gap and puts the rest into a file `lost-N`. But if a later batch says that the place of the gap had been synced, it wasn't the power, and the store doesn't open. Each batch also has a secret number of this store in it, since otherwise somebody could send a transaction whose bytes look like such a batch.

**A note says how far the log went.** A log that ends exactly between two batches looks whole. So does the older one of two if the newer one is missing. So after each batch the client writes 40 bytes to a file of its own, `last`: the log, its last entry, the last one that a sync covered, and the number of the block (`pkg/store/last.blood`). If the database has less than that at the next start, the client says which blocks are lost and in which log, and if a sync had covered some of it, that the disk may be damaged. The note only adds these words. It never decides what counts, nobody syncs it, and without it or with a damaged one all goes on as before. There are two places for it that take turns, so half a write leaves the one before. It costs 2.5 microseconds for each batch on a server.

What this can't see: if a loss of power takes the last batches and their notes too, the client has an older head without a word about it.

**SIGTERM ends the client without waiting for anything.** On a server, a client that had used up to 1 GB of memory was gone after 0.03 s in the middle and 0.21 s at most (37 times, while blocks came), and on a disk that others kept busy after 0.22 s in the middle and 0.69 s at most (38 times). A sync that has begun has to end first inside Linux, which is probably what takes longer there. Each time the next start went on from the last chosen block, and in the end all of the state was right. In a container, more time can pass around it: once `docker stop` came back after 4.7 s, though the process was gone 0.1 s after its last line. The rest was spent in Docker. A kill loses nothing that had an answer, so there is nothing to do before the end. A client that first closed its files would wait for the disk, and with a disk that doesn't answer it would never end. So the signal's handler (`pkg/ending`) writes the line `ethblood: SIGTERM, so the client ends` to stderr and leaves with 0. If nobody reads stderr, that line can't be written, and then the system's clock ends the client after one second. What no sync has covered is in the hands of the system then, as after a kill: it is lost only if the power goes too. `tools/bad-disk.py` ends clients this way on disks that fail and on disks whose syncs never end ([TESTS.md](TESTS.md#a-disk-that-fails)).

One thing no program can change. While Linux itself is inside a call to a disk that doesn't answer, it lets no process go, and that holds for SIGKILL as for SIGTERM. The process stays until the disk answers or its driver gives up. The files are safe then too, but the new start has to wait for that, since the old process still has the folder's lock. This is from what Linux says about itself: no test here has such a disk.

**One task says that there is a fault, and does nothing else** (`live.tell_fault`). Before, the task that syncs did that too, and while it waited for a sync, it couldn't say what others had found.

### The state after a block comes after the answer

To write what a block has changed took about a fifth of its time: in a block of the main network some 5,000 rows, most of them nodes of tries. But all of it follows from the block's own bytes in `history`, which have what it changed. So the client answers `VALID` as soon as these are written, with one small batch in the log: the header, where the block lies, its new codes, and a row that says "this block comes next" (`pkg/store/late.blood`). The state follows in a batch of its own, which also deletes that row.

- **Nobody sees that something is late.** What waits is done by the next one who takes the lock of the database, before he looks or writes. As a rule that is the task that syncs the log, right after the answer.
- **If the client ends before that**, the next start finds the row, takes the changes from the block's bytes and brings the state there. It compares the root like for any block. If the bytes aren't there, as after a loss of power, or don't fit, the row goes with the block's header and place, and the client starts one block earlier.
- **If the late write fails**, others have heard already that the block is valid. So from then on every read and write of the database fails, `VALID` never comes again, and the client says why. It doesn't say then that blocks may be lost, as it does after a sync that failed. After a new start the block's bytes are still there.
- **The choice of the head** comes right after the block, and used to be the first to wait for the state. It is a few bytes, so meanwhile it goes into a small file `choices` with a number and a checksum, and into the log after the state. A start takes from the file what the log doesn't have. Nobody syncs that file. Each choice names the newest block of its moment, and doesn't count if the log has lost that one. So a choice still is never there without the blocks before it.
- The headers of the last four blocks are in memory for the questions that come at once.

**What that costs if the power goes.** The sync after an answer now has the state to write first, so a block can be lost for longer. On a server with an SSD, 147 blocks of the main network came twice, each with a choice of the head right after it, and `strace` wrote down when each write and each sync began and ended, which makes all of it slower:

| From the answer until a sync has covered it, in ms | Before: middle, 95 of 100 | Now: middle, 95 of 100 | Blocks that could be lost at once |
|---|---:|---:|---|
| A block, with 200 ms between two | 9.4, 12.1 | 16.7, 21.9 | 1, as before |
| A block, without a pause | 9.8, 13.5 | 19.0, 25.1 | 1, as before |
| A choice of the head, with 200 ms between two | 6.9, 10.1 | 14.9, 19.9 | |
| A choice of the head, without a pause | 7.2, 11.1 | 12.3, 20.8 | |

So it is 5 to 9 ms longer for the one in the middle, and no more blocks than before. With 200 ms between two, 278 of 294 choices were answered while they were only in the file `choices`. Nobody named a final block there: to check one, the client looks into the database, and so the choice waits until the state is written. The limit of 16 blocks is the old one: a block counts from its first batch on, and the next one can't begin before the state of the last one is in the log. A slower disk makes the time longer, and not the number: with syncs that take up to 3 s, 5 to 14 blocks waited at most, before and now, in chains with the same four seeds (`tools/torn-store.py cuts`).

A client without somebody who syncs, such as `apps/replay`, writes all of it in one batch.

**What was tried beside it and left out**, since it wins less than a millisecond, and the rounds overlap (the same 147 blocks in turns, mean of the block in ms):

| | Without | With |
|---|---:|---:|
| The tries in memory get corrected and not made anew after a block, ten rounds | 27.6 | 26.5 |
| The root of a payload's transactions is made once and not twice: 16 cores, ten rounds | 26.0 | 26.1 |
| The same on 4 cores and on 1, five rounds each | 40.0, 85.1 | 39.4, 84.6 |
| The safe and the final block aren't looked for again if a choice only goes on from the last one, five rounds | 27.3 | 28.0 |
| 128 MB of answers of the files stay in memory from block to block, five rounds beside the reads without a lock | 25.4 | 25.8 |
| Two of three helpers begin with the largest transactions, not one of three: a laptop, three rounds | 13.5 | 13.6 |

Runs ahead could also begin while signers are still being found, which takes 1.6 ms of a block with 16 cores and 5.0 with 4. All cores are busy meanwhile, so that would only bring the longest transactions forward, by less than these 1.6 ms, and hardly anything on 4 cores. That wasn't built.

Outside the import, a block takes 1.9 ms on that laptop, from the first byte that is sent to the last one of the answer: that is the way through the socket, the JSON, the root of the transactions and the bytes of the block. The same block sent once more, which is only looked up, takes 1.0 ms. So there is less than a millisecond to win.

eth-rattle keeps the state of several blocks in memory and saves it now and then. Here it is only the last block's, so a start has one block to catch up with, and nobody has to look in two places.

### Old blocks

A block of the main network has 209 kB, its receipts 219 kB, and what it changed 136 kB, on average over 39 blocks: 4 GB a day. In an LSM tree all of it would be written at least twice, and deleting it would give nothing back until every file with large values has been read. So these three lie in the folder `history` beside the database, and the database has one row of about 150 bytes for a block that says where (`pkg/store/history.blood`, `old.blood`).
**A block of Amsterdam has a list of accesses** (EIP-7928), which lies there as a fourth part, with its own place, length and checksum: the bytes that the header's hash covers, not made anew. It gets packed and goes with its block, siblings too. Before Amsterdam it costs nothing. `store.Listed` tells a block that has none by its fork from one whose list isn't kept, since a block from before the state that others gave may have come without it. The sizes here are without lists, as the main network has none yet.

- **New blocks** go into a file `FIRST-ID.raw` as they are, one file for 2,048 numbers, also blocks that don't count in the end. Nothing is packed while a consensus client waits.
- **Old blocks** are copied into a file `FIRST-ID.old`, packed with zstd and without what they changed, once the first number after the file is final and the head is 256 blocks further. That leaves about 111 kB a block. Then the first file goes. Siblings that don't count go with it.
- **The oldest ones** go with their file and with the places of their transactions. Headers stay for ever, and so do the hashes of all numbers.

As long as nothing is final, nothing is packed or given up. So a network without finality costs 4 GB a day. When the disk has less than 20 GB left, the client says so on stderr, with the last final block, and again after each half of that (`pkg/disk_room`). If it is full all the same, the client takes no more blocks, answers no `VALID` and says that the disk is full. It doesn't look for room by itself: somebody has to make some and start it again, and then it goes on from the last block that it chose ([TESTS.md](TESTS.md#a-full-disk)).

How many blocks stay is a rule of the network, not of taste. A consensus client serves the blocks of the last `MIN_EPOCHS_FOR_BLOCK_REQUESTS` epochs, and some of them keep no payloads and ask the execution client for them (`engine_getPayloadBodiesByHash` and `ByRange`).

| Finalized block | Epochs | Blocks | Source |
|---|---:|---:|---|
| before Amsterdam | 33,024 | 1,056,768 | `MIN_EPOCHS_FOR_BLOCK_REQUESTS` in `metadata/config.yaml` of eth-clients/mainnet, sepolia and hoodi. Nethermind keeps as many (`IHistoryConfig.cs`) |
| of Amsterdam | 14,299 | 457,568 | consensus-specs [#5680](https://github.com/ethereum/consensus-specs/pull/5680) lowers it in Gloas, and EIP-7928 wants the lists of accesses for as long |

This is the default, and the least that `--history` takes. `--history all` keeps everything. By the numbers above the default is about 117 GB on the main network, which no client here has had yet.

**Two bounds.** No state can go back before the *floor* (`Store.oldest`), and no block may come after one below it. From the *lowest* block on, all blocks are here with their receipts (`Store.lowest`). Both are always at the beginning of a file, except after a sync that began with a state: then the floor is that block, and the lowest one is the block after it, since it has no receipts.

What happens in which order, and what a new start finds if the client ends there, be it a kill or a loss of power:

| Step | If it ends right after |
|---|---|
| 1. The new floor is written and synced, and the finalized block with it | Nothing else has happened. The file is packed later |
| 2. The old file is written under another name (`.tmp`) and synced | A start deletes it |
| 3. It gets its name, and the folder is synced | No row names it. The file is packed once more, and then this one goes |
| 4. The rows name it, 256 at a time | Some rows name one file and some the other, and both are there |
| 5. These rows get from the log into a table, with all others that were written until then | No row names the first file anymore. It is packed once more |
| 6. The first file is deleted | Done |

| Step | If it ends right after |
|---|---|
| 1. The new lowest block is written and synced | Nobody gets these blocks anymore, and they are all there |
| 2. The places of a block's transactions and the row of the block are deleted in one batch, a batch for each block | The file is still there, and the next start does the rest |
| 3. These rows get from the log into a table | The same |
| 4. The file is deleted | Done |

**Blocks from before the state that others gave** come from the newest to the oldest, a file at a time, while new blocks go on (`store.OldBlocks`). Several files can be written at once. But a file only counts if it ends right below the lowest block. So `earliest`, which other nodes hear, goes down a file at a time, and never names a block that isn't here. The order is the same: the file, its rows with the places of the transactions, a sync, and then the lowest block. If the client ends before, the rows lead to blocks that nobody asks for, until the same blocks come again.

**A log that is lost after its sync.** No loss of power does that, but a bad disk can. Then the rows from before that log count again, and they name the files that were there at that time. So a file stays until the rows that let go of it are in a table, although the log with them was synced long ago (`Archive.sweep`). The first version deleted it right after the sync, and 4 of 120 logs that were cut short left a client that had to refuse all blocks, since what its newest block had changed was in a file that was gone. Now it goes on from an older block and gets the later ones again.

`store.settings()` are the settings for a client: a large table in memory, and syncs that keep the order of the writes but don't wait for the disk's own cache. A file has up to 64 MB, so a state of 350 GB has about 5,500 of them.

**Nobody waits for the housekeeping.** Two tasks do it beside the blocks (`live.keep_house` and `live.keep_files`): one writes the table in memory to a file when it is full enough, the other merges files. Each has the lock of the database only for moments: to put the full table aside and begin a new log, and to change the list of files (`vendor/kv/beside.blood`). Everything else happens without it. If the housekeeping is far behind, batches wait a little longer each, up to 40 ms, and only at 40 files for a merge. A start writes something before the two tasks are there, and leaves merges to them (`Store.put_off_merges`).

- A new file is synced after every 4 MB. With one sync for all of it, the log's own sync had to wait until the disk had written the whole table: `newPayload` took up to 224, 203 and 195 ms with blocks full of new slots, and 77, 67 and 230 ms with parts, in three turns.
- While a table goes to its file, there are two logs. The newer one says in its first bytes which one it follows, and the older one was synced before the newer got anything. So opening knows if one is missing or cut short.
- A new list of files becomes valid with one rename, after everything it names is on the disk. Files that no list names go away when the database opens.
- Whole files can come from outside, with rows in order, and ranges of keys can go at once (`vendor/kv/bring.blood`). That is how a state from other nodes gets here: such a row is written once, not eight times.

**Reads don't have the lock either.** All files that belong together are one set that never changes, and a change makes a new set (`vendor/kv/look.blood`). A read takes the lock for a look into memory and for its share of the set. Then it looks into the files, however long the disk takes, while others do the same and blocks go on. A file is closed when the last set that has it is gone, and a kept state is the same with an older number. A range copies what memory has of it first, up to 1,024 rows, and gives the rest after them if there are more. That is the longest that a read has the lock: about a millisecond.

**Codes neither.** A value of 1 KB and more, which most codes are, lies in a file of its own kind, and its table has only the place. One read brings all of it, with its key and its checksum, and both are compared (`vendor/kv-blobs.patch`). Before that, a reader held a lock of the file while it read, since `kv` takes such values for rare. So all tasks that read a block's codes stood in a line. A block that calls 800 contracts with 64 KB of code each took 772 ms with nothing in the system's memory, and takes 376 ms now, which is about what the disk gives for 52 MB ([TESTS.md](TESTS.md#many-long-codes)).

**A block's helpers don't need the lock at all.** Many tasks read at the same time: those that run the transactions of a block ahead, and those that make the tries. A look into memory takes a microsecond or less, but the lock lets only one of them do it at a time, and with every core that asks it gets slower for all. So at the start of a block, and again for its tries, the store takes a front (`kv.Front`, `vendor/kv/front.blood`): the database at that moment. It has the set of files, and an index of its own of what isn't in the files yet, in 1,024 parts with a lock each. A lookup there takes the lock of one part, for a hash, a comparison and a copy. What is written meanwhile has a higher number and isn't seen. The index is made when the first front is asked for, and then every write goes into the table and the index, so what isn't in the files yet is in memory twice ([what that means](#what-grows-with-the-state)).

| In turns, on the same machine | With the lock | With fronts |
|---|---:|---:|
| A lookup of something in memory, one task alone | 2.0 µs | 1.3 µs |
| The same, each of 16 tasks at once | 58.5 µs | 2.3 µs |
| The 147 real blocks with 16 cores, five rounds, mean | 28.8 ms | 25.4 ms |
| The same with 4 cores, three rounds | 42.5 ms | 42.8 ms |
| A block that asks for the sizes of long codes, 16 cores, five rounds, median (`window 280000`) | 111.9 ms | 41.3 ms |
| The same with larger transactions (`window 1000000`) | 108.8 ms | 44.2 ms |
| Both on one core | 46.4 and 33.1 ms | 46.7 and 36.4 ms |

With one core or four the rounds overlap, so there is no difference there. The table of lookups is from a machine that had other work too, all others from one that had none.

Whoever reads a kept state, as most calls of JSON-RPC do, has a front too, the one of its snapshot. What still takes the lock are writes, ranges, and the few lookups of a block, a header or a code by its hash. Three things keep these from waiting for one another:

- A reader needs the lock for less than a microsecond, so it asks for it some hundred times before it goes to sleep. To sleep and be woken up takes much longer, and once one task sleeps, Blood's lock sends all that come after it to sleep too.
- A lock in Blood moves what it guards out of its place and back. The database has 1,400 bytes, and if they go from core to core with each lookup, that is most of the time in the lock. So it lies in a place of its own, and only 200 bytes move. In five turns, that took the import of 40 blocks of the main network with 12 tasks that read ahead from 91 to 73 ms a block on average, and `newPayload` for a block with 2,200 new slots from about 104 to 92 ms at the median, on a machine that had other work too (a load of 6 to 26 with 32 threads).
- Blood doesn't let tasks share a map, so each map has a lock. All lookups pass the few files of the first three levels, and these have eight maps each. The files of the next level have two, and the many of the last one have one.

**Long keys with the same beginning are a group.** The table in memory is ordered, and an entry has the first 16 bytes of its key with it. But all slots of an account agree in these, and so do the nodes of its trie. So each step of a search had to fetch a whole key from elsewhere in memory. Now all keys of more than 33 bytes with the same first 33 (the table and the account) have a number, and their entries have this number and the 8 bytes after that (`vendor/kv/groups.blood`). This also says at once if nothing of an account is in memory.

All files of the database are mapped into memory: the old ones when it opens, and new ones right after they were written. A lookup takes the filter and the index from there, which says in which block of the file the value must be, and reads that block with one system call (`vendor/kv-reads.patch`). `kv` itself has two ways: without a map it searches the index with a system call for each step, which took three times as long for a slot, and with one it reads the blocks through the map too. Then the system reads what is around a missing page as well, up to 128 kB, and the disk gave 9 times as much as with single reads as soon as the state was larger than the memory. `tools/disk-reads.py` counts these bytes, and fails if a value takes more than 16 kB. A block that is compressed has two checksums, and a lookup compares only that of the packed bytes, since it covers all that came from the disk. Merges compare both. This way costs three things.

- If the disk can't read a page of the index, the system ends the client (SIGBUS) instead of giving it an error to report. No wrong answer comes of it. A file that is shorter than it should be is found when the store opens, which a test shows, and a file never changes afterwards.
- Each file stays open and is mapped at least twice, once for lookups and once for ranges and merges. Most systems allow a program 1,024 open files unless it asks for more. So the client asks for as many as it may have, as programs in Go do, and if that isn't enough for its state it doesn't start and says how many it needs. Linux allows 65,530 maps by default, enough for a state of about 1.5 TB.
- With every change of the list of files, the list is written anew, about 200 bytes for each file. That takes longer with more files, but not with the lock.

### What grows with the state

A lookup, a block and a merge step grow with the logarithm of the state at most. These grow with the state itself:

- **The filters and the indexes**, about 3.2 % of the state: 563 MB of 17.7 GB, and by that 11 GB of 350 GB. They are mapped, so the system decides which pages of them stay in memory, and can drop and read them again. The client keeps none of it in memory of its own.
- **The time of a start**, but only by the last page of each table, which the client asks for all at once. On 17.7 GB in 293 tables that is 7 MB, and the client answers after 0.12 s with nothing in the system's memory. A state of 350 GB would have about 5,500 tables ([TESTS.md](TESTS.md#a-start-on-a-large-state)).
- **The list of files**, 200 bytes for each, written anew with each change, and two maps and an open file for each table.

**Each page of a filter and an index has a checksum of its own.** A table ends with a list of them, 8 bytes for each 4 KB of the file, and the footer has the checksum of the list. So a start compares only the footers and the lists, and a lookup compares the pages that it reads, if nobody has done so since the start (`vendor/kv/sst/pages.blood`, `LookTable.compare`). A page that isn't as it was written fails the lookup with `Corrupt`, before anybody believes a word of it: a filter with a wrong bit would say that an account isn't there. Scans, merges and `--examine on` compare what they read in the same way. Before that, the footer had one checksum over all of a table's filter and index, so a start had to read all of them, 3.5 s with 17.7 GB, and more than a minute with 350 GB.

What this doesn't see: a page is compared once in the life of a process. If the system drops it and reads it again, nobody compares it a second time. The blocks with the values are compared with each read from the file.

**The first keys are as short as they can be.** The index has only so many bytes of a block's first key that they come after the last key of the block before. For the slots of an account, which share the first 33 of their 65 bytes, that is about 36. On the state of 17.7 GB it made 167 MB of 232 MB. Nothing that reads a table could tell the difference, so the format stayed the same.

**The search in an index begins with a guess.** Nearly all keys begin with a hash, so where a key lies between the first and the last one of its table says within a page or two where its row is. From there the search goes away in longer and longer steps, and then in halves. So a lookup in a table that nobody has touched yet reads two or three pages of the index and not one for each halving, and nothing of an index has to be in the program's memory. For a state of 350 GB that would have been 1.4 GB. It saved no time that could be measured.

**Not taken: telling the system that these maps are read at random places** (`MADV_RANDOM`). Then it reads single pages instead of up to 128 kB around each. 20,000 lookups on the state of 17.7 GB, with nothing of it in memory, read 203 MB instead of 349 MB, and 252 MB instead of 2,486 MB with a limit of 100 MB, but no lookup became faster. And blocks became far slower as soon as memory was short: with a limit of 800 MB, 50 blocks weren't done after three minutes, where they take 20 s otherwise. The system had thrown away a million pages by then that it had to read again.

**What that means for 8 or 16 GB of memory.** Of its own the client needs no more for a larger state: 300 to 400 MB after 200 blocks, and 500 to 600 after 1,500, whatever the size. Of these, up to 256 MB are the two tables in memory, and about 175 the trie of accounts, which starts again from its root beyond 512 Ki nodes. These numbers are from before the fronts. With them the rows of the two tables are there twice, so it can be up to 256 MB more. In the race with the 147 real blocks nothing of that was to be seen: 712 MB at most with fronts, 728 without. On the large state it hasn't been measured. The rest of the machine's memory holds pages of its files, and there the size counts. With 350 GB, the filters and indexes have 11 GB. So they fit into 16 GB, but hardly anything beside them does, and in 8 GB they don't. A lookup whose pages aren't there needs up to four or five reads instead of one: the filter, one or two pages of the index's rows, the first keys if several rows begin with the same bytes, and the block. It stays right, only slower ([TESTS.md](TESTS.md#a-start-on-a-large-state)).

The nearest that was measured is the state of 17.7 GB with a limit of 800 MB, where 0.5 GB are left for the files, 2.8 % of the state. That is as much as a machine with about 11 GB has for one of 350 GB. Once the first 50 were done, blocks with 2,000 reads and 1,000 changes at random places took 360 to 550 ms at the median, and 210 to 290 ms without a limit. With 400 MB, which is what one with 3 GB would have, they took 570 to 840 ms ([TESTS.md](TESTS.md#a-start-on-a-large-state)). No block of the main network is like that: its transactions use the same accounts and contracts again and again, and a block there takes 12 seconds to come. So 16 GB should be enough also beside a consensus client, which needs some of them for itself, and 8 GB for this client alone. But that isn't measured, and it needs a sync of the main network to say more. If it isn't enough, the lowest level could go without a filter, since most of what is asked for is there, or have larger blocks and by that a smaller index. Of 563 MB for 17.7 GB, 265 are filters, 130 the rows of the index and 167 the first keys of all blocks. One more way is open for these: a row has the first eight bytes of a key, and those of all slots of one account are the same, so a search there has to look into the first keys. If a table's rows left out what all of its keys begin with, hardly anybody would read the first keys, but that needs a new format.

### Beside other clients' databases

These are the choices in their code, not a comparison of speed. Pebble is what Geth 1.17.0 uses (`ethdb/pebble/pebble.go`, Pebble 1.1.5), and MDBX what Reth used on 29 December 2026 (`crates/storage/db/src/implementation/mdbx/mod.rs`).

| | Here | Geth, Pebble | Reth, MDBX | eth-rattle |
|---|---|---|---|---|
| Kind | LSM tree, five levels | LSM tree, seven levels | B+ tree in one mapped file, pages are copied when they change | A file of nodes that only grows with a hash table beside it, and a hash table of values whose pages change in place |
| Reads for a value that isn't in memory | One, plus what the filters let through by mistake | One, but the last level has no filter, so a key that isn't there costs a read | One for each level of the tree that isn't in memory | One |
| When a write is on the disk | After the answer, 16 blocks or 64 MB later at most | Not asked for (`NoSync`). Geth writes its own journal and freezer beside it | With each transaction (`Durable`), or up to a minute later if somebody chooses `SafeNoSync` | At each saved state |
| Merges | One at a time, beside the blocks | As many as there are cores | None. Free pages are used again, and the file never gets smaller by itself | A copy without what nobody needs |
| Filters | All levels | 10 bits for each key, none in the last level | None | For keys that aren't there |
| A start reads | The last 16 KB of each table. Filters and indexes are read when a lookup first needs them | The size of each file. A table is opened when it is first needed | The first pages | The logs since the last base, about 256 MB at most |

What follows from it: a read costs as much as in the others or less, and a key that isn't there costs no read, which Pebble has to pay for in its last level. Merges are slower than Pebble's when much is written at once, as in a sync, since only one runs. A start is as fast as theirs, since it doesn't read what it doesn't need yet.

A node from the database isn't compared with its hash when a block is written, since a wrong one leads to a wrong root anyway. Only if the root is wrong, everything is done once more with all nodes compared. If the database is at fault, the error is `Broken` and not an invalid block. For a block that is being built nobody knows the right root, so there the nodes are always compared.

To go back, the changes of a block are turned around and go through the same code as a new block's. The root has to come out as that of the parent, so a fault in the record of a block's changes can't go unseen.

## Other nodes in a process of their own

What other nodes send is read in a second process of the same program (`--others`), as the public port is in a third ([RPC.md](RPC.md#what-a-fault-in-one-request-ends)). That has two aims. A trap that another node causes ends only that process. And the client doesn't trust it: also if somebody has taken it over, it can't make a wrong block `VALID` or a right one `INVALID`, or put anything wrong into the database. It can keep blocks from the client, and it can still end the client with bytes on which the client itself traps.

| The other process (`pkg/peers/outpost.blood`) | The client (`frontier.blood`, `keeper.blood`) |
|---|---|
| Sockets, discovery, RLPx, `eth` and `snap`: `net.Host`, `wire`, `seek`, with `node.key` and `nodes.txt`. No database, and no token for the engine port | What the consensus client wants, `snap.Sync`, `past.Past`, the pool, every import |
| Asks for headers, bodies, receipts, transactions and parts of states to serve them, and hands over blocks and transactions | Gives these answers, and limits their number and size itself |
| Has a copy of what its sockets need at once: the head, the forks, the last hashes, the hashes in the pool | Sends each change of that, and what to ask other nodes, under numbers of its own |

They talk over a Unix socket in the data folder that only this user can open, and that is closed once all connections are made.

**What the client checks again.** The other process reads an answer with `net.read_reply` and passes on the bytes as they came. The client reads them with the same function and its own copy of the question, which it uses once. So there is one set of checks, and bytes on which it traps have ended the other process before the client sees them.

- **Blocks:** the client takes only a wanted block, or one on the way to it. The way is made of headers, each with the hash that the one after it names. The body has to be the one of that header. After that the block is run as any other.
- **Transactions:** everything, as from any caller.
- **Parts of a state, headers, old bodies, receipts, lists of accesses, codes, nodes of tries:** everything, with the proofs, against hashes that the client has itself. After an answer that fails there, the process is ended. At the end of a sync the client also makes every trie anew and compares the root.
- **That a block is invalid:** only if headers lead from it to a block that the client has found invalid itself.
- **What a node is and has** (its name, version, range) steers whom to ask, and nothing more.

**Why not only some of the proofs.** An earlier form of this checked the proof of one answer in eight, since the root at the end shows any lie. No wrong state came of it in some hundred syncs in memory. But with lists of accesses, as after Amsterdam, nothing repairs a state on the way. There one lie that nobody had looked at cost the whole sync in 57 of 100 cases, and that takes 45 minutes on Hoodi.

**When it ends.** It starts again after 10 ms, and after twice as long each time if that happens again soon, 1 s at most. A process that says nothing for 15 s is ended too. The sync and the wanted head are in the client, so they go on where they were: open questions count as unanswered and all connections as gone. The nodes of `nodes.txt` are called again, first those that the user has named. Only if the very first process says itself that it can't start, for example since the port is taken, does the client end as well.

**How soon others are back.** After one end, about a second. If it ends again within 30 seconds, it can take half a minute or longer: Geth refuses a second call from one public address in that time, and so does this client. The tests below ran on one machine, where Geth makes an exception, so they don't show that.

**Whom to leave alone.** That process notes in a file whose bytes each of its tasks reads. If it ends by a fault, or the client has to end it, these nodes aren't called for a minute. They come back one after the other, so that the next end has one name. If somebody else stops it, with SIGKILL for example, nobody has to rest. A node that was the only one noted rests twice as long each time after that, one hour at most. If there were several, the time doesn't grow, since most of them have done nothing. After a day without another one it counts as the first time again. Two gaps remain:

- A packet of discovery that causes a fault has no connection, so nobody is left alone for it.
- Somebody who comes with a new key each time can end the process again and again. Each time all connections are gone for about half a second or longer. The client itself goes on with the blocks of its consensus client.

**What it costs.** Measured on 29 December 2026 with the program before and after, in turns on a server with 32 cores where nothing else ran. All nodes were on that machine, so there was no network delay in it.

| Median | One process | Two |
|---|---|---|
| Sync of a state with 5 million values, 9 runs each | 25.8 s, 77.8 s of processor time | 30.3 s, 86.6 s: 17 and 11 percent more. In the first 6 runs of each it was 20 percent, in the other 3 16 |
| `newPayload` for a block with 120 KB of transactions, 200 blocks each, twice | 5.11 and 4.74 ms | 5.01 and 4.79 ms |
| `engine_getBlobsV2` for six blobs, 160 calls each | 6.0 ms | 6.1 ms |
| Until six blobs from another node are here, 40 times each | 201 ms | 204 ms |

Most of the longer sync is the second check of each proof. With the proof of only one answer in eight it was 3 percent, on a busy machine. Four tasks for these checks instead of two weren't faster.

**How it was tried.** With Geth and eth-rattle as the other nodes, each time with the same answers as Geth to 701 questions afterwards, the whole state read again, and no right block called invalid:

| | |
|---|---|
| Syncs with a state, on two chains. The process is killed each 2 to 8 s, and in some runs the client once or twice | Connected again after 0.5 to 1.5 s in the median of each run, 1.7 s at most |
| Syncs that run all 7,222 blocks of a chain, about as many as a day has. The process is killed each 3 to 10 s, and in one run the client 3 times | All blocks came. Connected again after 1.2 and 1.5 s in the median, 1.6 s at most. 851 MB of memory at most |
| A process that lies (`tools/lying-outpost.py`): false slots, accounts, bytes, numbers, verdicts and bodies, too long messages, a flood, silence, and all but silence at once | No wrong state, and no right block called invalid. 656 MB of memory at most. The lies stop after 25 to 60 s, or else no sync could end |
| `newPayload` during the flood | 2.9 to 3.1 ms in the median, 3.0 without it |
| The blocks before such a state: 11,101 bodies from Geth and eth-rattle with 11 cuts, and 7,107 with 8 cuts and 2 kills of the client | All are here and as in Geth, with 400 of each looked at whole and with their receipts. Connected again after 0.8 and 0.6 s in the median, 1.5 s at most. A second client got all of it from the first |
| Random damage on what the client parses ([TESTS.md](TESTS.md#right-blocks-with-random-damage)), three seeds: answers of other nodes 2.1 million times, engine requests 1.2 million, access lists 3 million, messages of the other process 3 million, half of these being plain noise | No trap, no block with a wrong part `VALID` |

**What stays open.** A trap in the import of a block, in the last checks of a transaction, or in what the client reads for others still ends the client.
