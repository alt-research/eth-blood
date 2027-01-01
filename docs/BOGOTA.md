# Bogotá on Hegota devnet 1 and Orb devnet 1

These rules follow [the Hegota devnet 1 release of the execution specs](https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v1.0.0) at [370d8cb](https://github.com/ethereum/execution-specs/tree/370d8cba2b165287e5c99c9828ece9e869358d5a/src/ethereum/forks/bogota). The design of the transaction budget and the JSON representation of frames draws on [eth-rattle](https://github.com/alt-research/eth-rattle). This is a draft fork with rules specific to these networks.

| Genesis | Chain ID | First Bogotá block time | Beacon fork |
|---|---:|---:|---|
| [Orb devnet 1](https://config.orb-devnet-1.ethpandaops.io/el/genesis.json) | 708091751 | 0 | Izar from genesis |
| [Hegota devnet 1](https://config.hegota-devnet-1.ethpandaops.io/el/genesis.json) | 702633016 | 1798564140 | Heze at slot 640 |

`pkg/live/genesis.blood` selects the revision for these chain IDs or an explicit `hegotaDevnet` of 1. It requires `bogotaTime` and an Amsterdam schedule. Other revisions still stop at an unknown fork. The beacon node sends the execution payload through `engine_newPayloadV5` and sets the head through `engine_forkchoiceUpdatedV4`. The nodes use separate data directories and a shared local JWT file. No validator is needed.

## What changes

- EIP-8141 adds type 6. The decoder enforces the envelope and per-frame constraints. Execution verifies the proofs, sender and payer approvals, nonce, fee budget, atomic batches, gas and logs. The EVM can verify secp256k1 and leanSPHINCS:160-v1 claims or run a proof contract. A transaction with frames takes the serial path through the block. Other transactions can still run ahead.
- The signing digest uses SHAKE256 and commits to the length of each proof. Its first 32 bytes identify the transaction for RPC and the index. The transaction trie commits to all its bytes. A frame receipt starts with cumulative gas, then the payer and a list of frame results. The builder records what execution actually credited to the fee recipient.
- The state journal records which frame paid for a fresh slot. Clearing it can refund an earlier frame. Reverting the clear restores both the charge and its owner. The frame receipts therefore agree even when the transaction as a whole would have consumed the same gas either way.
- A type 6 receipt includes `blobGasUsed` and `blobGasPrice` only when the transaction carries blobs. This applies to both individual and block receipt queries.
- The EVM handles SENDALL (EIP-4758), SETSELFDELEGATE (EIP-7851), the ECRECOVER changes (EIP-8151) and VOUCH (EIP-8565). EIP-8483 adds validator and builder registration requests and the associated block access list allowance.
- Only transactions in accepted blocks use the new RPC reader. The ordinary transaction pool still requires the existing signature format. This change covers block validation. Submission and gossip of type 6 transactions through the pool are outside that scope.

## Reproduce the checks

Use the pinned Blood toolchain and native libraries described in [TESTS.md](TESTS.md). Set `FIXTURES` to the extracted `fixtures` directory of the release above. The vendored EVM can be checked with `tools/evm.sh check PATH_TO_EVM_BLOOD`.

```sh
blood check
blood test
blood build apps/ethtest --release -o ./ethtest
blood build apps/enginetest --release -o ./enginetest
blood build ethblood.main --release --lto full -o ./ethblood
for mode in evm client
do
    ./ethtest --through "$mode" --threads 5 \
        "$FIXTURES/state_tests/for_bogota/bogota" \
        "$FIXTURES/transaction_tests/for_bogota/bogota" \
        "$FIXTURES/blockchain_tests/for_bogota/bogota" \
        "$FIXTURES/blockchain_tests/for_amsterdamtobogotaattime15k/bogota" \
        "$FIXTURES/blockchain_tests_engine/for_bogota/bogota" \
        "$FIXTURES/blockchain_tests_engine/for_amsterdamtobogotaattime15k/bogota"
done
./enginetest --all "$FIXTURES/blockchain_tests_engine/for_bogota/bogota" \
    "$FIXTURES/blockchain_tests_engine/for_amsterdamtobogotaattime15k/bogota"
./enginetest --all "$FIXTURES/blockchain_tests_engine_reorg/for_bogota" \
    "$FIXTURES/blockchain_tests_engine_reorg/for_amsterdamtobogotaattime15k"
```

To include tests of earlier EIPs under Bogotá rules, use the full `for_bogota` folders of the five test families below and `for_amsterdamtobogotaattime15k` for both blockchain families. The counts here are from the release linked above, run on Linux x86-64 with Blood 0.0.25 on 30 December 2026.

| Fixture family | EVM passes | Client passes |
|---|---:|---:|
| `blockchain_tests` | 41,150 | 41,150 |
| `blockchain_tests_engine` | 41,199 | 41,199 |
| `blockchain_tests_sync` | 9 | 9 |
| `state_tests` | 31,383 | 31,383 |
| `transaction_tests` | 210 | 210 |
| Total | 113,951 | 113,951 |

Both modes finished without failures or skips. The separate `enginetest` runner passed the same 41,199 Engine payload cases through the API.

With the in-memory peer, a separate macOS arm64 run of the same release passed all 86 Bogotá reorganization cases, including the two that need a peer. The count includes the Amsterdam to Bogotá transition. For `servePeer`, two devp2p nodes exchange bytes in memory. The client fetches the missing headers and bodies over ETH, imports the blocks and follows the pending fork choice. A change of the served head leaves old branches available by hash. For `awaitHead`, the runner polls the latest block for up to 60 seconds of simulated time and repeats the announcement after 500 ms and every 3 seconds thereafter. No sockets or external nodes are needed.

By default any skip makes `enginetest` fail. The release also includes tests that require execution before Osaka. Those forks remain unsupported. Use `--all` to list skips and `--max-skips N` only to set an explicit allowance. Failures and runs with no passes still return a nonzero status.

On the devnets, start with empty stores and the networks' original genesis files. Check the local beacon head and finalized root against the public node at the same slots. Require zero sync distance, an online EL and a non-optimistic CL. For a signed bid with an envelope, compare its beacon block root, execution hash, parent hash, state root and receipts root with the local canonical block. Resubmitting the envelope must yield `VALID` with its own block hash as `latestValidHash`. On Orb include the first payload. On Hegota include the transition at slot 640, the frame transaction at 646 and the cross-frame refund at 4443. A missing envelope or an optimistic head alone cannot establish execution validity.
