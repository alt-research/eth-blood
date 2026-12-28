#!/bin/sh
# Discovery v5 comes from our consensus client: vendor/discv5 is a copy of the folder `pkg/discv5` of eth-cl-blood at the commit in
# vendor/discv5.commit. Nothing is changed here. eth-cl-blood is a private repository, so this needs a clone of it.
#
#   tools/discv5.sh check CLONE            says whether vendor/discv5 is just that
#   tools/discv5.sh update CLONE [COMMIT]  makes vendor/discv5 anew, at another commit if one is given
set -eu
[ $# -ge 2 ] || { sed -n '2,7s/^# \{0,1\}//p' "$0"; exit 2; }
clone=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
commit=${3:-$(cat "$root/vendor/discv5.commit")}
commit=$(git -C "$clone" rev-parse --verify "$commit^{commit}")
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
git -C "$clone" archive "$commit" pkg/discv5 LICENSE > "$new/all.tar"
tar -xf "$new/all.tar" -C "$new"
mv "$new/LICENSE" "$new/pkg/discv5/LICENSE"
case $1 in
check)
    diff -r "$new/pkg/discv5" "$root/vendor/discv5" && echo "vendor/discv5 is pkg/discv5 of eth-cl-blood at $commit"
    ;;
update)
    rm -rf "$root/vendor/discv5"
    cp -R "$new/pkg/discv5" "$root/vendor/discv5"
    echo "$commit" > "$root/vendor/discv5.commit"
    echo "vendor/discv5 is now pkg/discv5 of eth-cl-blood at $commit"
    ;;
*)
    echo "unknown command: $1" >&2
    exit 2
    ;;
esac
