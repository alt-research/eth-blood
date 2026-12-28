#!/bin/sh
# KZG proofs come from our consensus client: vendor/kzg is a copy of the folder `pkg/kzg` of eth-cl-blood at the commit in
# vendor/kzg.commit, with the change in vendor/kzg.patch, which lets threads share a trusted setup. eth-cl-blood is a private
# repository, so this needs a clone of it.
#
#   tools/kzg.sh check CLONE            says whether vendor/kzg is just that
#   tools/kzg.sh update CLONE [COMMIT]  makes vendor/kzg anew, at another commit if one is given
set -eu
[ $# -ge 2 ] || { sed -n '2,8s/^# \{0,1\}//p' "$0"; exit 2; }
clone=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
commit=${3:-$(cat "$root/vendor/kzg.commit")}
commit=$(git -C "$clone" rev-parse --verify "$commit^{commit}")
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
git -C "$clone" archive "$commit" pkg/kzg LICENSE > "$new/kzg.tar"
tar -xf "$new/kzg.tar" -C "$new"
mv "$new/LICENSE" "$new/pkg/kzg/LICENSE"
patch -s -d "$new/pkg/kzg" -p1 < "$root/vendor/kzg.patch"
case $1 in
check)
    diff -r "$new/pkg/kzg" "$root/vendor/kzg" && echo "vendor/kzg is pkg/kzg of eth-cl-blood at $commit with the patch"
    ;;
update)
    rm -rf "$root/vendor/kzg"
    cp -R "$new/pkg/kzg" "$root/vendor/kzg"
    echo "$commit" > "$root/vendor/kzg.commit"
    echo "vendor/kzg is now pkg/kzg of eth-cl-blood at $commit with the patch"
    ;;
*)
    echo "unknown command: $1" >&2
    exit 2
    ;;
esac
