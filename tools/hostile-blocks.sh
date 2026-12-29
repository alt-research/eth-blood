#!/bin/sh
# Makes blocks that are as bad as possible for transactions that run ahead (docs/DESIGN.md, "What a hostile block can do"):
#
#   tools/hostile-blocks.sh CLONE FOLDER [KIND GAS]...
#
# CLONE is a clone of eth-rattle. Its tool random_blocks builds and judges the blocks, with the changes in
# tools/hostile-blocks.patch. This works on a copy in FOLDER/source, and needs Rust's cargo. Each block goes to
# FOLDER/KIND-GAS.json, where GAS is the limit of each transaction. COUNT=N makes traps with N transactions (300). `reads FOLDER/KIND-GAS.json` runs it in all ways, and
# `reads --time HELPERS FILE...` times it without and with runs ahead. Without a KIND this makes all of them.
#
# The traps do a step again and again unless a slot is as the transaction before has left it: trap (hashes in a loop) and
# trapfine (a long precompiled contract), and without any jump trapline (long hashes), trapexp, trapcode, trapmove, traplog,
# trapadd, trapmod, trapgrow (memory) and trapread (slots). Those without a jump fill a code of 24,576 bytes, or of SIZE.
# With new in place of trap, as in newexp, each transaction creates a contract, and the steps are in the code that does it,
# with 49,152 bytes or SIZE. The others are slot, balance, path, free, ether, sender, writes, slots, reads, last, accounts,
# codes, window, count, makes and memory. The patch says what each does. The blocks in apps/reads/blocks are the traps with COUNT=30.
#
# Others are slow in themselves if the EVM does something before it is paid for. They have one transaction, or COUNT. callNN calls
# the account whose address ends in NN again and again, with 2 MB of memory (or SIZE) that were paid for once: call99 one without
# code, call02 the contract SHA-256. poorNN does the same with 1 gas, which is enough for no contract. An EVM that copies or hashes
# the input anyway needs minutes for some of them, so begin with SIZE=32760. return wants 32 bytes from a contract that returns 2 MB
# (or SIZE).
set -eu
[ $# -ge 2 ] || { sed -n '2,23s/^# \{0,1\}//p' "$0"; exit 2; }
commit=f151b07ba7cad96633096a6272134e9a09cf4913
clone=$1
mkdir -p "$2"
out=$(cd "$2" && pwd)
changes=$(cd "$(dirname "$0")" && pwd)/hostile-blocks.patch
shift 2
if [ ! -d "$out/source" ]; then
    git -C "$clone" archive "$commit" > "$out/source.tar"
    mkdir "$out/source"
    tar -xf "$out/source.tar" -C "$out/source"
    rm "$out/source.tar"
    patch -s -d "$out/source" -p1 < "$changes"
fi
(cd "$out/source/tools/random_blocks" && cargo build --release --target-dir "$out/target")
if [ $# = 0 ]; then
    for step in '' fine line exp code move log add mod grow read; do set -- "$@" "trap$step" 16000000; done
    for step in line exp code move log add mod grow read; do set -- "$@" "new$step" 16000000; done
    for kind in call99 return call01 call02 call03 call04 call05 call06 call08 call09 call0a poor01 poor02 poor03 poor04 poor05 poor06 poor08 poor09 poor0a; do set -- "$@" "$kind" 16000000; done
    set -- "$@" slot 50000 count 50000 writes 1000000 slots 1000000 slots 15000000 codes 1700000 window 280000 path 1000000 \
        balance 30000 sender 30000 last 1000000 reads 1000000 accounts 1000000 makes 1000000 memory 1000000 free 100000 \
        ether 21000
fi
while [ $# -ge 2 ]; do
    "$out/target/release/random_blocks" --clash "$1" "$2" "$out/$1-$2.json"
    shift 2
done
