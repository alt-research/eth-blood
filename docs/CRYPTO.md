# Precompiled contracts on curves

## bn254

`pkg/bn254` has the pairing of the contract at address 8 (EIP-197). It is written in Blood, takes bytes and gives an answer, and depends on nothing, so that other EVMs can use it. The gas (EIP-1108) is in `vendor/evm/builtins.blood`.

- Numbers modulo p are in Montgomery's form with four limbs. Sums of up to six products share one reduction, after Longa's paper; the comments say why nothing overflows.
- The tower is `Fp12` over `Triple` over `Pair`, with w⁶ = 9 + u.
- The loop is that of the optimal ate pairing with the formulas of Aranha and others in projective coordinates, so that it needs no inversion. All pairs share its squarings and the last power.
- A point of the twist needs a check of its order. The loop's own end gives it: it is -ψ³(q) for points of the right order and for no others. The comment at `miller_loop` has the argument, which comes from our other client eth-rattle, and a test has points of four kinds of wrong order. Points whose partner is at infinity go through the loop as well, only for this check.

Nothing in it takes constant time, as it never sees a secret.
