# Precompiled contracts on curves

| Contracts | Code | Where it comes from |
|---|---|---|
| 1 to 7, 9, 0x100 | `vendor/evm` | evm-blood, in Blood |
| 8, bn254 pairing | `pkg/bn254` | written here, in Blood |
| 10, KZG point evaluation | `vendor/kzg` | eth-cl-blood, on c-kzg-4844 v2.1.8 and blst |
| 11 to 17, BLS12-381 | `pkg/bls12` | written here, on blst v0.3.17 |

`pkg/bn254` and `pkg/bls12` take bytes, give an answer, and know nothing of the EVM or of gas, so that other programs can use them. The gas is in `vendor/evm/builtins.blood`.

## How the EVM gets to native code

`vendor/evm` has no C code and asks for none. It declares a service, `evm.Curves`, and calls it for the contracts 10 to 17 once their gas is paid. The program around it provides an answer:

- `precompiles.Native`, from `pkg/precompiles`, asks blst and c-kzg-4844. The client and `ethtest` provide it.
- `evm.NoCurves`, the default, says `Unknown`. Then `Machine.missing` has a bit for the contract, and the block is "not checked", never valid or invalid.

`Unknown` is also the answer if c-kzg-4844 reports a fault of its own, such as no memory. Input that breaks the rules is `Refused`, and the call fails.

Every function on the way from `main` to the EVM has `needs { evm.Curves }`. That is how Blood shows that a program can reach native code.

The trusted setup takes about two seconds to load. `Native` loads it for the first proof. The client calls `precompiles.are_ready` at its start, which loads it and tries one right and one wrong proof. If these don't get the right answers, the client doesn't start.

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

`tools/kzg.sh check CLONE` says whether `vendor/kzg` is just what eth-cl-blood has at the commit in `vendor/kzg.commit`. Its trusted setup has a hash in the code. All 8,257 points were compared with `presets/mainnet/trusted_setups/trusted_setup_4096.json` of consensus-specs v1.7.3 (SHA-256 `f8e44a31ebf0a6d0734dcb301b0716e2c77f3ae18ed0cab0870fbcc2ca55616f`), and they are the same.

## bn254

- Numbers modulo p are in Montgomery's form with four limbs. Sums of up to six products share one reduction, after Longa's paper; the comments say why nothing overflows.
- The tower is `Fp12` over `Triple` over `Pair`, with w⁶ = 9 + u.
- The loop is that of the optimal ate pairing with the formulas of Aranha and others in projective coordinates, so that it needs no inversion. All pairs share its squarings and the last power.
- A point of the twist needs a check of its order. The loop's own end gives it: it is -ψ³(q) for points of the right order and for no others. The comment at `miller_loop` has the argument, which comes from our other client eth-rattle, and a test has points of four kinds of wrong order. Points whose partner is at infinity go through the loop as well, only for this check.

Nothing in it takes constant time, as it never sees a secret.

## Speed

One thread of a Xeon at 2.2 GHz, both programs with link-time optimization (`--lto full` here), overflow checks and the same processor settings, in turns, the best of three rounds. eth-rattle, our other client, has code of its own for all of these, and here `cargo` built it.

| Contract | Case | Gas | Here | Mgas/s | eth-rattle |
|---|---|---|---|---|---|
| 8, bn254 pairing | 1 pair | 79,000 | 0.71 ms | 112 | 0.90 ms |
| | 10 pairs | 385,000 | 2.51 ms | 153 | 2.81 ms |
| | 400 pairs | 13,645,000 | 73.6 ms | 185 | 84.2 ms |
| 10, point evaluation | a proof | 50,000 | 1.85 ms | 27 | 1.78 ms |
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

The dearest block for its gas holds nothing but point evaluations. With 60 million gas it takes 2.2 s on one thread, a fifth of a slot, and nearly all of that is in c-kzg-4844. No other contract gets above 1.4 s.

Without `--lto full` the bn254 pairing takes 1.6 to 1.9 times as long.

`contracts speed NUMBER FILE...` measures this.

## Tests

- `blood test` checks laws: that pairings are bilinear and not always 1, the order of the groups, sums of 1 to 140 points against additions one by one, and each kind of bad input at each place.
- 42 faults were put into the code on purpose, one at a time: 19 into `pkg/bn254/pairing.blood` and 23 into `pkg/bls12/contracts.blood`. The tests of the packages notice 38. The other four can't change an answer. In `pkg/bls12`, a pair whose first point is at infinity gives 1 even if it isn't left out. At the end of the bn254 loop, each of the three comparisons can go, as the others are enough.
- `contracts check NUMBER FILE...` runs official vector files with exact gas.
- `ethtest` runs the official tests of states and blocks.
- `contracts answer NUMBER FILE...` says what a contract makes of any inputs. 180,000 of them went to eth-rattle's contracts as well: sums and pairings of random multiples of the generators, half of the pairings with the product 1, points outside the groups, factors around the order, and inputs with changed bits, numbers around p, exchanged or missing parts. All answers were the same. An earlier form of `tools/curve-inputs.py` made them. It makes the same kinds of inputs, and says how to use them.

[STATUS.md](STATUS.md) has the numbers.
