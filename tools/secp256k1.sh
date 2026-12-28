#!/bin/sh
# The binding of libsecp256k1 is a copy of the folder `pkg/secp256k1` of eth-cl-blood at the commit in
# vendor/secp256k1.commit, and tools/get_secp256k1.sh is one of its script. Neither is changed here. eth-cl-blood is a
# private repository, so this needs a clone of it.
#
#   tools/secp256k1.sh check CLONE            says whether both are just that
#   tools/secp256k1.sh update CLONE [COMMIT]  makes them anew, at another commit if one is given
set -eu
[ $# -ge 2 ] || { sed -n '2,8s/^# \{0,1\}//p' "$0"; exit 2; }
clone=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
commit=${3:-$(cat "$root/vendor/secp256k1.commit")}
commit=$(git -C "$clone" rev-parse --verify "$commit^{commit}")
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
git -C "$clone" archive "$commit" pkg/secp256k1 tools/get_secp256k1.sh LICENSE > "$new/all.tar"
tar -xf "$new/all.tar" -C "$new"
mv "$new/LICENSE" "$new/pkg/secp256k1/LICENSE"
case $1 in
check)
    diff -r "$new/pkg/secp256k1" "$root/vendor/secp256k1"
    diff "$new/tools/get_secp256k1.sh" "$root/tools/get_secp256k1.sh"
    echo "vendor/secp256k1 and tools/get_secp256k1.sh are those of eth-cl-blood at $commit"
    ;;
update)
    rm -rf "$root/vendor/secp256k1"
    cp -R "$new/pkg/secp256k1" "$root/vendor/secp256k1"
    cp "$new/tools/get_secp256k1.sh" "$root/tools/get_secp256k1.sh"
    echo "$commit" > "$root/vendor/secp256k1.commit"
    echo "vendor/secp256k1 and tools/get_secp256k1.sh are now those of eth-cl-blood at $commit"
    ;;
*)
    echo "unknown command: $1" >&2
    exit 2
    ;;
esac
