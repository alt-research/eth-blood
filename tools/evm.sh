#!/bin/sh
# The EVM is a copy of the folder `evm` of evm-blood at the commit in vendor/evm.commit, with these changes, one after the other:
#
#   vendor/evm.patch         what the client calls and evm-blood keeps to itself
#   vendor/evm-ahead.patch   lets transactions run by themselves ahead of their block, and lets `Curves` stop a run
#   vendor/evm-faults.patch  says why a message has failed, as Geth names it
#   vendor/evm-trace.patch   lets somebody watch a message
#   vendor/evm-messages.patch  runs a message that nobody has signed as a transaction, and names what a trace shows in Amsterdam
#   vendor/evm-codes.patch   reads a code 64 bytes at once, and lets the first code of a contract go when its creation ends
#   vendor/evm-deposits.patch  a network can name another deposit contract, and the client can ask for the contracts of the protocol
#   vendor/evm-lend.patch    a world borrows codes and gives them back, and accounts with the same code ask for it once
#   vendor/evm-maps.patch    keeps what a trace has seen in ordered maps, since a contract chooses the keys
#   vendor/evm-notes.patch   a transaction of Amsterdam that runs ahead brings its notes for the list of accesses
#   vendor/evm-sums.patch    MULMOD divides by a reciprocal, and EXP takes four bits of the exponent at a time
#   vendor/evm-targets.patch  the store keeps with a code where its jumps may go
#   vendor/evm-quick.patch   whoever watches a message without wanting each step gets most of it at the usual speed
#   vendor/evm-bogota.patch  adds the rules of Hegota devnet 1 and Orb devnet 1
#   vendor/evm-blob-fees.patch  separates simulated blob payments from the price read by BLOBBASEFEE
#
# evm-blood is a private repository, so this needs a clone of it.
#
#   tools/evm.sh check CLONE            says whether vendor/evm is just that
#   tools/evm.sh update CLONE [COMMIT]  makes vendor/evm anew, at another commit if one is given
set -eu
[ $# -ge 2 ] || { sed -n '2,24s/^# \{0,1\}//p' "$0"; exit 2; }
clone=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
commit=${3:-$(cat "$root/vendor/evm.commit")}
commit=$(git -C "$clone" rev-parse --verify "$commit^{commit}")
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
git -C "$clone" archive "$commit" evm LICENSE > "$new/evm.tar"
tar -xf "$new/evm.tar" -C "$new"
mv "$new/LICENSE" "$new/evm/LICENSE"
for part in evm evm-ahead evm-faults evm-trace evm-messages evm-codes evm-deposits evm-lend evm-maps evm-notes evm-sums evm-targets evm-quick evm-bogota evm-blob-fees; do patch -s -d "$new/evm" -p1 < "$root/vendor/$part.patch"; done
case $1 in
check)
    diff -r "$new/evm" "$root/vendor/evm" && echo "vendor/evm is evm-blood at $commit with its patches"
    ;;
update)
    rm -rf "$root/vendor/evm"
    cp -R "$new/evm" "$root/vendor/evm"
    echo "$commit" > "$root/vendor/evm.commit"
    echo "vendor/evm is now evm-blood at $commit with its patches"
    ;;
*)
    echo "unknown command: $1" >&2
    exit 2
    ;;
esac
