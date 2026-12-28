#!/bin/sh
# The EVM is a copy of the folder `evm` of evm-blood at the commit in vendor/evm.commit, with the changes in
# vendor/evm.patch, then those in vendor/evm-reads.patch, which let the EVM ask for state while it runs, in
# vendor/evm-trace.patch, which let somebody watch a message, in vendor/evm-ahead.patch, which let transactions run by
# themselves ahead of their block, in vendor/evm-price.patch, which take the gas for a hash before it is made, and in
# vendor/evm-senders.patch, which let somebody who has kept a signer say who it is, and in vendor/evm-lend.patch, with which a call
# reads a large input in the memory of its caller. evm-blood is a private repository, so this needs a clone of it.
#
#   tools/evm.sh check CLONE            says whether vendor/evm is just that
#   tools/evm.sh update CLONE [COMMIT]  makes vendor/evm anew, at another commit if one is given
set -eu
[ $# -ge 2 ] || { sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 2; }
clone=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
commit=${3:-$(cat "$root/vendor/evm.commit")}
commit=$(git -C "$clone" rev-parse --verify "$commit^{commit}")
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
git -C "$clone" archive "$commit" evm LICENSE > "$new/evm.tar"
tar -xf "$new/evm.tar" -C "$new"
mv "$new/LICENSE" "$new/evm/LICENSE"
for part in evm evm-reads evm-trace evm-ahead evm-price evm-senders evm-lend; do patch -s -d "$new/evm" -p1 < "$root/vendor/$part.patch"; done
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
