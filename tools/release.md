# eth-blood v@VERSION@ for x86-64 Linux

An Ethereum execution client. This is an experiment that nobody has audited, in a language whose makers call it pre-alpha. Never use it with a validator that has real money.

It needs glibc 2.38 or newer, as in Ubuntu 24.04 and Debian 13, and a processor of the level x86-64-v3, so from about 2013 on.

To run it beside a consensus client, on Hoodi for example:

```sh
./ethblood --genesis networks/hoodi/genesis.json --folder data --jwt-secret jwt.hex
```

The Engine API is on 127.0.0.1:8551, with the secret in `jwt.hex`, and JSON-RPC on 127.0.0.1:8545. Don't put either on a public address. Without more settings the client calls no other nodes: `--bootnodes`, `--listen` and `--public` are for that.

The source is https://github.com/alt-research/eth-blood/tree/@COMMIT@. In there, docs/RPC.md and docs/NET.md have all settings, docs/STATUS.md says what works and what doesn't, and docs/RELEASES.md how to build the same program. The license is in LICENSE. THIRD_PARTY.md and `licenses` have those of what else is in the program.
