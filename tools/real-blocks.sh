#!/bin/sh
# Makes blocks of the main network once more, on a first state that is whole, for clients that can't work with a part of a state:
#
#   tools/real-blocks.sh CLONE FOLDER FILE...
#
# CLONE is a clone of eth-rattle, whose tool random_blocks does it, with the changes in tools/real-blocks.patch. This works on a
# copy in FOLDER/source, and needs Rust's cargo. The files are blocks with their witnesses that follow each other, as `replay`
# takes them. FOLDER then has `genesis.json`, with all accounts and slots that the blocks need, and `blocks.jsonl` for
# tools/race.py. With ACCOUNTS=N and SLOTS=M there are so many others, which no block needs. With FROM_ZERO=1 the chain begins with
# block 0, for clients that can't begin with another one. Then contracts see other numbers of blocks. With FROM_ZERO=1 use
# NO_GENESIS_BLOBS=1 for Nethermind. The genesis uses no blob gas and all clients in the race must start from that genesis.
#
# The blocks have the same transactions in the same order, but for those that ask for the hash of a block from before the first
# one. What depends on these comes out in another way, and so do other roots. The tool says how much is different.
set -eu
[ $# -ge 3 ] || { sed -n '2,15s/^# \{0,1\}//p' "$0"; exit 2; }
commit=f151b07ba7cad96633096a6272134e9a09cf4913
clone=$1
mkdir -p "$2"
out=$(cd "$2" && pwd)
changes=$(cd "$(dirname "$0")" && pwd)/real-blocks.patch
shift 2
if [ ! -d "$out/source" ]; then
    git -C "$clone" archive "$commit" > "$out/source.tar"
    mkdir "$out/source"
    tar -xf "$out/source.tar" -C "$out/source"
    rm "$out/source.tar"
    patch -s -d "$out/source" -p1 < "$changes"
fi
(cd "$out/source/tools/random_blocks" && cargo build --release --target-dir "$out/target")
"$out/target/release/random_blocks" --again "$out" "$@"
