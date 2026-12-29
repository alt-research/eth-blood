# eth-blood

An Ethereum execution client written in [Blood](https://github.com/anomalyco/blood). It runs beside a consensus client, as Geth or Reth do: it checks blocks, builds them, keeps the state, answers users and talks to other nodes.

> [!WARNING]
> This is an experiment. Nobody has audited it, and Blood itself is an early version whose makers call it pre-alpha. Do not run a validator or keep money with it.

It learns from the established clients and from [eth-rattle](https://github.com/alt-research/eth-rattle). The code is written anew, and no code of other clients is in it.

## What works

| Part | State |
|---|---|
| Rules | Osaka with its changes of blobs, and Amsterdam, which mainnet gets on 26 January 2027. All official tests for them pass, through the EVM, the database and the Engine API |
| Blocks from before Osaka | Fetched, kept and served, but not checked |
| State | On disk, with a database that survives kills and power cuts |
| Consensus clients | Lighthouse, Teku and Lodestar have driven it on private networks, and Lighthouse on Hoodi |
| Other nodes | Finds them (discovery v4 and v5), gets a recent state from them (`snap/1` and `snap/2`), and serves its own |
| Users | JSON-RPC over HTTP and WebSocket, with traces, filters, subscriptions and a page for Prometheus |
| Public networks | Hoodi, since 29 December 2026: at the head [45 minutes after a start with nothing](docs/NET.md#hoodi) |
| Not there | An archive of old states, mainnet, and weeks of running |

[docs/STATUS.md](docs/STATUS.md) has the numbers of all tests, and says for each part what wasn't tested.

| Document | About |
|---|---|
| [DESIGN.md](docs/DESIGN.md) | How it is built, and why |
| [RPC.md](docs/RPC.md) | Starting it, its settings and all methods |
| [NET.md](docs/NET.md) | Other nodes, and joining a network |
| [LIMITS.md](docs/LIMITS.md) | What others can make it hold or do |
| [AMSTERDAM.md](docs/AMSTERDAM.md) | The next fork |
| [CRYPTO.md](docs/CRYPTO.md) | Curves, and the native libraries |
| [TESTS.md](docs/TESTS.md) | All tests, and how to run them |
| [BLOOD.md](docs/BLOOD.md) | What we learned about the language |
| [RELEASES.md](docs/RELEASES.md) | Finished programs, and how to check them |

## Building

It needs Blood 0.0.25, a C compiler and git. Three native libraries are fetched at fixed versions and built once:

```sh
tools/get_blst.sh
tools/get_ckzg.sh
tools/get_secp256k1.sh
export LIBRARY_PATH="$PWD/.native/ckzg:$PWD/.native/blst:$PWD/.native/secp256k1"
blood build ethblood.main --lto full -o ethblood
```

`--lto full` takes a minute or so more, and on Linux it needs `ld.lld`. Without it the program works too, but small functions of one package aren't put into the code of another, and the bn254 pairing takes up to 1.9 times as long.

`blood check` needs none of the libraries. [docs/CRYPTO.md](docs/CRYPTO.md) says what they are for. [docs/RPC.md](docs/RPC.md) says how to start the client and what a consensus client can do with it.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) says how. Please report security problems [in private](SECURITY.md).

## License

[GPL-3.0](LICENSE). [THIRD_PARTY.md](THIRD_PARTY.md) names what comes from others.
