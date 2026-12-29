# Other people's work

- `vendor/evm`: evm-blood, GPL-3.0, by the same author. See `vendor/evm/LICENSE`.
- `vendor/secp256k1` and `tools/get_secp256k1.sh`: from eth-cl-blood, GPL-3.0, by the same author. See `vendor/secp256k1/LICENSE`. `tools/secp256k1.sh check` compares them with its commit.
- [libsecp256k1](https://github.com/bitcoin-core/secp256k1) v0.8.0, MIT: `tools/get_secp256k1.sh` fetches and builds it. It isn't in this repository.
- `vendor/kv`: the package `kv` of [Blood](https://github.com/anomalyco/blood) v0.0.25, MIT, with the changes in `vendor/kv*.patch`. See `vendor/kv/LICENSE`. `tools/kv.sh check` compares it with its commit.
- `snappy` and `uint`: packages of Blood too, which the build fetches. They aren't in this repository.
- `vendor/kzg`: the KZG package of eth-cl-blood, GPL-3.0, by the same author. See `vendor/kzg/LICENSE`. The text in its `trusted_setup.blood` is `src/trusted_setup.txt` of c-kzg-4844, under the Apache License 2.0.
- [blst](https://github.com/supranational/blst) v0.3.17 and [c-kzg-4844](https://github.com/ethereum/c-kzg-4844) v2.1.8, both under the Apache License 2.0. `tools/get_blst.sh` and `tools/get_ckzg.sh` fetch and build them. They aren't in this repository, but every program that runs all precompiled contracts has them inside.
- `tools/hostile-blocks.patch` and `tools/real-blocks.patch`: changes for a tool of [eth-rattle](https://github.com/alt-research/eth-rattle), GPL-3.0, by the same author, with some lines of it around them. The tool itself isn't in this repository.
- `networks/hoodi`: `genesis.json` and the first nodes from [eth-clients/hoodi](https://github.com/eth-clients/hoodi), MIT, five more first nodes from go-ethereum, and the servers from [checkpoint-sync-endpoints](https://github.com/eth-clients/checkpoint-sync-endpoints). `network.json` names the commit and the files.
