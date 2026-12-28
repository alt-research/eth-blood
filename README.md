# eth-blood

An Ethereum execution client written in [Blood](https://github.com/anomalyco/blood).

**This is an experiment at its beginning. Don't use it for anything that matters.** Nobody has audited it, and Blood itself is an early version whose makers call it pre-alpha.

[docs/STATUS.md](docs/STATUS.md) says what works, with the numbers of the official tests, and what doesn't. [docs/DESIGN.md](docs/DESIGN.md) says how it is built and why.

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

## License

[GPL-3.0](LICENSE)
