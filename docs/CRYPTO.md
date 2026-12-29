# Precompiled contracts on curves

| Contracts | Code | Where it comes from |
|---|---|---|
| 1 to 5, 9 | `vendor/evm` | evm-blood, in Blood |
| 6, 7 and 8, sums, multiples and the pairing on bn254 | `pkg/bn254` | written here, in Blood |
| 10, KZG point evaluation | `pkg/bls12` | written here, on blst v0.3.17 |
| 11 to 17, BLS12-381 | `pkg/bls12` | the same |
| 0x100, signatures on P-256 | `pkg/p256` | written here, in Blood |

`pkg/bn254`, `pkg/bls12` and `pkg/p256` take bytes, give an answer, and know nothing of the EVM or of gas, so that other programs can use them. The gas is in `vendor/evm/builtins.blood`. `pkg/inverse` has the inversion that both packages in Blood use.

## How the EVM gets to native code

`vendor/evm` has no C code and asks for none. It declares a service, `evm.Curves`, and calls it for the contracts 6, 7, 10 to 17 and 0x100 once their gas is paid. The program around it provides an answer:

- `precompiles.Native`, from `pkg/precompiles`, asks blst, and for 6, 7 and 0x100 our own packages. The client and `ethtest` provide it.
- `evm.NoCurves`, the default, says `Unknown`. For 6, 7 and 0x100 the EVM then goes its own, slower way. For the others `Machine.missing` has a bit for the contract, and the block is "not checked", never valid or invalid.

Input that breaks the rules is `Refused`, and the call fails.

Every function on the way from `main` to the EVM has `needs { evm.Curves }`. That is how Blood shows that a program can reach native code.

## The trusted setup

Only c-kzg-4844 needs it, which checks the blobs of the pool (`vendor/kzg` from eth-cl-blood, v2.1.8). A block needs just one point of it, which is a constant in `pkg/bls12/proof.blood` (see below). One setup serves the whole program: `kzg_setup.One`, from `pkg/kzg_setup`, gives shares of it. The first who asks loads it, and those who ask meanwhile wait. Later only taking a share needs a lock, and no proof is checked under it.

Loading takes 2.6 s of one core, and the client does it beside the rest of its start. No block waits for it. Before, there were two setups, loaded one after the other before anything else:

| On the same machine, a new folder | Before | Now |
|---|---|---|
| Until the ports answer | 5.4 s | 0.05 s |
| Until a call with a KZG proof has its answer | 5.4 s | at once |
| CPU time of the start | 5.3 s | 2.65 s |

At its start the client tries one right and one wrong proof, and loads the setup. If one of these answers is wrong, or the setup can't be loaded, it says so and ends, also when its ports are open by then. Without a setup a blob is "not checked", never valid or invalid.

Where the time goes, in c-kzg-4844 v2.1.8:

| Part | Time |
|---|---|
| A transform of the points of G1, for making the proofs of cells | 2,437 ms |
| 8,192 points of G1 from their bytes, with a check that they are on the curve | 146 ms |
| 65 points of G2, the check of the setup's form, the roots of unity | 5 ms |
| The table for faster proofs | none, as we ask for none |

So 93 % goes into something that this client never uses, since it only checks proofs. c-kzg-4844 has no way to leave it out. The library doesn't check that the points are in their group (0.5 s for all). The hash of the file in the code makes up for that.

Geth loads its setup once, in a goroutine beside the start, and ends if that fails. Reth loads it once, in a task in the background when it makes the pool, so that neither the first block nor the first blob has to wait. For the point evaluation alone, revm can do without c-kzg-4844: with blst it needs just one point of the setup. So does this client.

## The point evaluation

The specs ask whether e(C - y·G1, G2) = e(W, s·G2 - z·G2), for a commitment C and a proof W. c-kzg-4844, go-eth-kzg and revm compute it in this form, with z·G2 and the lines of both points of the second group made anew each time. `pkg/bls12/proof.blood` moves z to the other side, as eth-rattle does:

    e(W, s·G2) · e(C - y·G1 + z·W, -G2) = 1

Then both points of the second group are always the same. Their lines are computed once at the start, in half a millisecond, and both pairings go through one loop. The parts, with the functions of blst on a Xeon at 2.2 GHz, at best:

| Part | In c-kzg-4844 | Here |
|---|---:|---:|
| Two points from their bytes, with the check of the group | 159 µs | 159 µs |
| y·G1, and z·G2 there or z·W here | 356 µs | 209 µs |
| The lines and the loop | 754 µs | 415 µs |
| The last power | 511 µs | 511 µs |
| The whole contract, the mean of 11 proofs, the best of three rounds in turns | 1,830 µs | 1,310 µs |

A table for y·G1 would save another 50 µs. The last power can't go, since each proof needs an answer of its own.

This is a check that blocks depend on, so c-kzg-4844 stays as the one to compare with:

- All 122 cases of `verify_kzg_proof` from the consensus specs v1.6.1 are right, with exact gas.
- 200,000 inputs have the same answer as with c-kzg-4844: 54,014 right proofs, and 145,986 that are refused. Among those are changed bits, another sign, exchanged parts, z and y from the order upwards, points outside the group, points with one of order 3 added, points at infinity, and x of p and more.
- 269,182 more inputs came from a generator that knows neither blst nor c-kzg nor any client: it makes polynomials whose proof follows from how they were made, so it knows each answer beforehand. They went through `eth_call` to ethblood and to eth-rattle, and no answer was wrong. `tools/curve-inputs.py 10` makes such inputs too, with their answers.
- The tests of the package compare 100 right proofs and 24 changes of each with c-kzg-4844, also whether it calls the input wrong or only the proof. One of them shows that the constant is s·G2 of the setup: both say that G1 proves the value of X at 0.
- 20 faults were put into the new code, one at a time. The tests notice 18. The other two compute lines for a point at infinity, which changes no answer, since the last power takes away what they bring.

## Why blst for BLS12-381, and Blood for bn254

- **Speed.** blst has its products of numbers in assembly. For bn254 there is no library with the same standing, and Blood's own code is fast enough: see the table below.
- **Safety.** blst has had audits and parts of it are formally verified, and most consensus clients trust their signatures to it. Seven contracts of new curve code of our own would have had neither. A fault in blst would be one that other clients have too.
- **What Blood allows.** Blood 0.0.25 calls C through an `extern service` with typed slices and structs. No raw pointer is needed on the Blood side, except for one function: blst takes the points and factors of a sum as lists of pointers. `pkg/bls12/sums.c` makes these two lists, and nothing else.
- **The price.** Native code can do anything to the program that it is part of. So the surface is small: 24 functions, visible in one file, and no pointer leaves the package.

What the Blood side of `pkg/bls12` does before blst sees anything:

- It checks the length of the whole input, so that every slice is as long as blst expects.
- It checks that each number is below p, with its first 16 bytes zero. blst would take larger ones.
- It asks blst whether each point is on its curve, and for sums and pairings whether it is in its group. EIP-2537 wants no check of the group for additions.
- It leaves out points at infinity and factors that are zero modulo the order, after their checks.

Predicates of blst return a C `int`, and any value but 0 is yes. Functions that can't fail return nothing.

`tools/get_blst.sh` fetches blst at a fixed commit, and compiles `sums.c` against its header, so that a change of a type or a size shows up there. `tools/get_ckzg.sh` does the same for c-kzg-4844. Both scripts come from eth-cl-blood.

`tools/kzg.sh check CLONE` says whether `vendor/kzg` is just what eth-cl-blood has at the commit in `vendor/kzg.commit`, with `vendor/kzg.patch`. This patch takes one word away: `Setup` isn't `linear` any more, since Blood lets no threads share a linear struct. It still can't be copied or freed twice, but the compiler no longer notices if it is never freed. Its trusted setup has a hash in the code. All 8,257 points were compared with `presets/mainnet/trusted_setups/trusted_setup_4096.json` of consensus-specs v1.7.3 (SHA-256 `f8e44a31ebf0a6d0734dcb301b0716e2c77f3ae18ed0cab0870fbcc2ca55616f`), and they are the same.

## bn254

- Numbers modulo p are in Montgomery's form with four limbs. In the pairing, sums of up to six products share one reduction, after Longa's paper; the comments say why nothing overflows.
- The tower is `Fp12` over `Triple` over `Pair`, with w⁶ = 9 + u.
- The loop is that of the optimal ate pairing with the formulas of Aranha and others in projective coordinates, so that it needs no inversion. All pairs share its squarings and the last power.
- A point of the twist needs a check of its order. The loop's own end gives it: it is -ψ³(q) for points of the right order and for no others. The comment at `miller_loop` has the argument, which comes from our other client eth-rattle, and a test has points of four kinds of wrong order. Points whose partner is at infinity go through the loop as well, only for this check.

- A sum of two points (contract 6) is the school's formula with one inversion.
- A multiple (contract 7) halves the number of doublings with the curve's endomorphism, after Gallant, Lambert and Vanstone: λ·(x, y) is (β·x, y), and each factor is a + b·λ with halves of 127 bits. The halves are written with odd digits between -15 and 15, at least five places apart, so there are about 43 additions to 127 doublings. The table of the first eight odd multiples is made with Meloni's sums of points that share a z, and used as if this z were 1, on another curve of the same form. So there is one inversion in all, at the end.
- In these multiples the numbers are only kept below 2·p, or 4·p between two steps. That is possible since p is less than a fifth of 2²⁵⁶. `loose.blood` says for each operation what it takes and gives.

gnark-crypto and arkworks take the same endomorphism, with two bits of both halves at a time and a table of 15 points, which makes 64 steps with about 60 additions, none of them with a z of 1. eth-rattle has the same digits as here. Its table takes an inversion of its own.

Nothing in it takes constant time, as it never sees a secret.

## P-256

`pkg/p256` checks a signature by the rules of EIP-7951. They count, not those of a library: a sum at infinity is no signature, r and s are in 1 to n - 1, coordinates are below p, and the x of the sum is compared modulo n, so it may be r + n.

- The prime is 2²⁵⁶ - 2²²⁴ + 2¹⁹² + 2⁹⁶ - 1. In Montgomery's form its inverse modulo 2⁶⁴ is -1, so a reduction takes four products of limbs in place of 20. Numbers may be p or more, as long as they are below 2²⁵⁶.
- u·G + v·Q goes in one pass with 256 doublings. The digits for Q are those of bn254. For G they go to 127, with a table of 64 points in the source, which a test works out again.
- The comparison with r multiplies r by z², so there is no inversion at the end.
- There is no endomorphism on this curve. The way of Antipa and others to halve the doublings needs the point itself and not only its x. With both signs to try, it wouldn't be faster.

No C library is needed. OpenSSL and AWS-LC have assembly for this curve and might be faster still, though not by much more than their products of numbers are. At 59 µs for 6,900 gas this contract is cheaper for its gas than most.

## Inversion

`pkg/inverse` divides modulo an odd number with the division steps of Bernstein and Yang, 62 at a time. That takes 1.9 µs. The power p - 2, which was here before, took six times as long.

## Who has signed what

To find out who has signed a transaction takes about 50 µs, more than all else about a plain transfer. The same one comes by up to three times: when somebody sends it, in a block that is made here, and in a block that is checked. `pkg/senders` keeps the answers, so that it is found out once.

- **The key is all that the answer depends on**: the hash that was signed, and r, s and the parity. Two transactions with the same fields and different signatures have different entries, and so have authorizations (EIP-7702). The hash and all checks of the signature come before the table is asked, each time: the ranges of r and s, the lower half for s, the parity or v, and the chain.
- **What the pool has refused isn't kept.** Otherwise anybody could fill the table for nothing, and what the next block needs would be gone. A signer comes into the table when the pool takes the transaction, or with a block that is checked.
- **Nobody waits for the table.** It has 32,768 pairs of places, a new entry takes the older one of its two, and a secret decides which pair a key has. Who finds a place that is being written finds the signer out itself. So a missing entry costs time, and never gives another answer.
- **The precompiled contract 1 doesn't know of it.** Others choose its inputs.

The EVM's functions that read a transaction take a function for that, `recovering`. That is part of evm-blood since its commit 47a1c3c.

Others do it in different ways. In Geth a transaction remembers its sender, but a block from the consensus client has new ones, and threads find their senders in advance. Reth has a table like this one, by the hash of the transaction, since 2026. Nethermind recovers on threads while the block already runs. eth-rattle takes senders from its pool for the blocks that it makes, and finds those of a block that it checks anew, on all cores.

### Where the time of a block goes

A block of 2,857 transfers (60 million gas), sent in batches of 100, made with `engine_getPayloadV5`, checked with `engine_newPayloadV4` and chosen with `engine_forkchoiceUpdatedV3`. In milliseconds, the middle of 15 rounds, on a Xeon at 2.2 GHz with 32 threads that others used as well.

There were two measurements, an hour apart, and in each the programs took turns. The first one had "Before", without the table of signers. The second one had the last three:

- **Shared**: the table, and the roots of transactions and receipts and the hashes of the transactions on all cores (`pkg/roots`).
- **Now**: also a quicker `pkg/signer`, a pool that looks only at what comes after a new transaction, and a list of transactions that takes the hashes which are there. A block has its answer before it is synced, and its transactions run ahead on other cores.

| One sender | Before | Shared | Now | eth-rattle |
|---|---:|---:|---:|---:|
| Send | 358 | 381 | 247 | 271 |
| Make | 217 | 29.1 | 25.7 | 26.0 |
| Check | 55.2 | 32.5 | 55.8 | 21.3 |
| Choose | 13.1 | 11.6 | 7.2 | 3.3 |
| Check, by a client that has none of them in its pool | 62.5 | 55.5 | 72.0 | 26.9 |
| Choose, by that client | 12.3 | 11.1 | 5.3 | 0.5 |

| 2,857 senders | Before | Shared | Now | eth-rattle |
|---|---:|---:|---:|---:|
| Send | 268 | 271 | 230 | 221 |
| Make | 274 | 83.2 | 82.4 | 86.6 |
| Check | 120 | 100 | 108 | 35.4 |
| Choose | 19.5 | 16.8 | 13.6 | 13.8 |
| Check, by a client that has none of them in its pool | 119 | 113 | 123 | 37.2 |
| Choose, by that client | 13.0 | 12.0 | 5.7 | 0.5 |

**The check is the step that is left.** Here is where its time goes, with a clock around the steps of later the same day (5160b86, middle of nine blocks each, in milliseconds). The machine was busy, so these are shares and not records:

| Step of the check | One sender | 2,857 senders |
|---|---:|---:|
| JSON, reading the block, hashes, signers | 13 | 13 |
| Running, with transactions that run ahead on 9 other cores | 22 | 48 |
| Roots of the lists, and comparing | 1.8 | 1.8 |
| What has changed | 0 | 5.5 |
| Encoding the receipts | 8 | 9 |
| The tries, on all cores | 0.2 | 4.2 |
| Encoding and writing the changes | 9 | 39 |
| All | 54 | 120 |

- **Transfers that run ahead made the check slower**, 51 to 60 ms instead of 27 to 29 for one sender, since a transfer runs in a few microseconds. Core has changed that since: what only moves ether doesn't run ahead any more, and both blocks are quicker than before, 27.6 and 74.0 ms ([DESIGN.md](DESIGN.md#which-transactions-run-ahead-and-who-runs-them)). The tables above are from before that change.
- **An address is hashed about six times** in a block with many senders: when the account is read, for what has changed, and for each row that is written. That is a sixth of the 313 million instructions of the thread that takes the block in.

In what is left of a choice, a third is the store that takes the rows of the list of transactions, and a quarter is the pool, which forgets what the block has.

## Speed

### Sums and multiples on bn254, and P-256

The inputs of all calls in 147 mainnet blocks (26687119 to 26687265), one after the other on one thread of a Xeon at 2.2 GHz. All programs have link-time optimization and ran in turns, and the best of three rounds counts. "Before" is the EVM's own plain code. The slowest is that among all inputs of the row.

| Contract | Inputs | Before | Here | eth-rattle | Slowest before | here | eth-rattle |
|---|---|---|---|---|---|---|---|
| 6, sum | 2,791 | 21.2 µs | 2.2 µs | 2.8 µs | 21.9 µs | 2.5 µs | 3.1 µs |
| 7, multiple | 2,776 | 187 µs | 33.8 µs | 45.4 µs | 221 µs | 37.7 µs | 50.3 µs |
| 0x100, signature | 9 | 499 µs | 59.0 µs | 114 µs | 510 µs | 59.4 µs | 116 µs |

The most work that an input can make:

| Contract | Gas | Worst input | Time | Mgas/s |
|---|---|---|---|---|
| 6 | 150 | the slowest of 20,000 random ones. All but the inversion is the same for all | 2.6 µs | 57 |
| 7 | 6,000 | both halves with a digit at every fifth place | 37 µs | 161 |
| 0x100 | 6,900 | digits at every fifth and every eighth place | 61 µs | 114 |

A block of 60 million gas with nothing but the slowest sums takes 1.1 s, and the calls themselves cost gas as well.

In whole blocks it shows where there are many such calls. Block 26687122 has 578 multiples, and its import took 312 ms before and 191 ms after, the best of three rounds in turns with 8 cores. The mean of all 147 blocks was 131 and 129 ms, which says nothing, as other programs ran on that machine and the same program differed by a third from round to round.

### The others

One thread of a Xeon at 2.2 GHz, both programs with link-time optimization (`--lto full` here), overflow checks and the same processor settings, in turns, the best of three rounds. eth-rattle, our other client, has code of its own for all of these, and here `cargo` built it.

| Contract | Case | Gas | Here | Mgas/s | eth-rattle |
|---|---|---|---|---|---|
| 8, bn254 pairing | 1 pair | 79,000 | 0.71 ms | 112 | 0.90 ms |
| | 10 pairs | 385,000 | 2.51 ms | 153 | 2.81 ms |
| | 400 pairs | 13,645,000 | 73.6 ms | 185 | 84.2 ms |
| 10, point evaluation | a proof | 50,000 | 1.31 ms | 38 | 1.78 ms |
| 11, G1 addition | | 375 | 5.4 µs | 69 | 4.7 µs |
| 12, G1 sum | 1 point | 12,000 | 0.23 ms | 53 | 0.20 ms |
| | 128 points | 797,184 | 11.9 ms | 67 | 14.7 ms |
| | 2,690 points | 16,753,320 | 212 ms | 79 | 238 ms |
| 13, G2 addition | | 600 | 8.4 µs | 72 | 9.6 µs |
| 14, G2 sum | 1 point | 22,500 | 0.49 ms | 46 | 0.49 ms |
| | 128 points | 1,509,120 | 21.8 ms | 69 | 31.4 ms |
| | 1,420 points | 16,741,800 | 190 ms | 88 | 288 ms |
| 15, pairing | 1 pair | 70,300 | 1.04 ms | 68 | 1.68 ms |
| | 10 pairs | 363,700 | 4.68 ms | 78 | 5.24 ms |
| | 400 pairs | 13,077,700 | 164 ms | 80 | 160 ms |
| 16, a number to G1 | | 5,500 | 58 µs | 95 | 75 µs |
| 17, two numbers to G2 | | 23,800 | 208 µs | 114 | 423 µs |

The dearest block for its gas holds nothing but point evaluations. With 60 million gas it takes 1.6 s on one thread, an eighth of a slot, and nearly all of that is in blst. No other contract gets above 1.4 s.

Without `--lto full` the bn254 pairing takes 1.6 to 1.9 times as long.

`contracts speed NUMBER FILE...` measures this.

## Tests

- `blood test` checks laws: that pairings are bilinear and not always 1, the order of the groups, sums of 1 to 140 points against additions one by one, and each kind of bad input at each place.
- 42 faults were put into the code on purpose, one at a time: 19 into `pkg/bn254/pairing.blood` and 23 into `pkg/bls12/contracts.blood`. The tests of the packages notice 38. The other four can't change an answer. In `pkg/bls12`, a pair whose first point is at infinity gives 1 even if it isn't left out. At the end of the bn254 loop, each of the three comparisons can go, as the others are enough.
- Another 106 faults went into `pkg/bn254`, `pkg/p256`, `pkg/inverse` and the EVM's hook. The tests of the packages noticed 92, and a comparison with 6,000 stored answers two more. Of the other 12, three were in `pkg/bn254`: a bound in the sum of points has a test now, and two faults can't change an answer. Nine were in `pkg/p256/verify.blood`. Geth's 782 cases, which hold those of Wycheproof, notice only one of these, and that case is a test of the package now. **Eight are open**: r is 0, s is 0, the ranges of x and of y, the key on the curve, the sum at infinity, and the two limits of r + n. Each of these checks is in the code, but if a change took one out, no test would say so.
- 22 faults went into the answer for contract 1 (`signer_of` in `pkg/precompiles/native.blood`, `pkg/senders/recover.blood`): how v is read, short and long inputs, r and s exchanged, what a wrong signature gives, and the form of the address. The tests of `pkg/precompiles` notice each one.
- `tools/ask-both.py ETHBLOOD RATTLE NUMBER FILE...` sends the same inputs to both clients with `eth_call`, and compares the answers.
- `contracts check NUMBER FILE...` runs official vector files with exact gas.
- `ethtest` runs the official tests of states and blocks.
- `contracts plain NUMBER FILE...` answers with the EVM's own code for 1, 6, 7 and 0x100. It has nothing in common with the fast code but the rules: one general field, doubling and adding.
- `contracts answer NUMBER FILE...` says what a contract makes of any inputs. For contract 1, 100,000 lines of `tools/curve-inputs.py` had the same answers from both, 74,631 with a signer and 25,369 without: with keys at infinity, factors near the limits of the halves, any s, hashes above the order, an r that is no point, and wrong values of v. eth-rattle gave the same for 300,000 more. For each of 6, 7 and 0x100, 100,000 lines of `tools/curve-inputs.py` had the same answers here, from the plain code and from eth-rattle. Among them are equal and opposite points, factors above the order and near the limits of the halves, signatures whose sum is at infinity or has an x of n or more, and a third with damage. For the nine other contracts, 180,000 inputs went to eth-rattle's contracts as well: sums and pairings of random multiples of the generators, half of the pairings with the product 1, points outside the groups, factors around the order, and inputs with changed bits, numbers around p, exchanged or missing parts. All answers were the same. An earlier form of the same script made them.

[STATUS.md](STATUS.md) has the numbers.
