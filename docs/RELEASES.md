# Releases

A release is a tag, `vVERSION`, with notes and one archive for x86-64 Linux:

| File | What it is |
|---|---|
| `eth-blood-vVERSION-x86_64-linux.tar.gz` | `ethblood`, the files of the networks in `networks`, and the licenses |
| `SHA256SUMS` | The archive's SHA-256 hash |

The program needs glibc 2.38 or newer, as in Ubuntu 24.04 and Debian 13, and a processor of the level x86-64-v3, so from about 2013 on. On other systems, [the README](../README.md#building) says how to build it.

All releases are experiments. Nobody has audited them.

## Checking a release

The hash finds a broken download:

```sh
sha256sum -c SHA256SUMS
```

It comes from the same page as the archive, so it says nothing about who built it, and the archives aren't signed. But anyone can build it from the same sources, in a clean checkout of the tag, with Blood 0.0.25:

```sh
git checkout vVERSION
tools/release.sh release
cat release/SHA256SUMS
```

The script fetches the three native libraries at fixed commits, builds everything and packs it. The notes of a release have the program's hash, and the versions of the C compiler and of the system that built it. With the same ones the program should be the same, byte for byte.

## Making one

1. Set the version in `pkg/rpc/eth.blood`.
2. Run `tools/check.sh` with the official tests, and those tests of [TESTS.md](TESTS.md) that the changes since the last release touch.
3. Merge that into `main`. In a fresh clone of that commit, run `tools/release.sh`, twice in two folders, and compare the hashes.
4. Unpack the archive somewhere else, run the official tests of the Engine API and the tests of the whole client with its program, and let it follow a network beside a consensus client.
5. Tag the commit: `git tag -a vVERSION -m "eth-blood vVERSION"`. Push only this tag.
6. Publish the tag with both files, and with notes that say what changed, what was tested, what wasn't, and whether folders of the version before still open.
