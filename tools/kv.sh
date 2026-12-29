#!/bin/sh
# The database is a copy of the package `kv` of Blood at the commit in vendor/kv.commit, with the changes in vendor/kv.patch (how the
# package is found), and then those of each further patch named below, in this order.
#
#   tools/kv.sh check CLONE            says whether vendor/kv is just that. CLONE is a clone of https://github.com/anomalyco/blood
#   tools/kv.sh update CLONE [COMMIT]  makes vendor/kv anew, at another commit if one is given
#   tools/kv.sh patch CLONE NAME       writes the last patch, vendor/NAME.patch, anew: what vendor/kv has besides all before it
set -eu
parts="kv kv-reads kv-merge kv-sync kv-many kv-files kv-pages kv-blobs kv-front kv-filter"
[ $# -ge 2 ] || { sed -n '2,7s/^# \{0,1\}//p' "$0"; exit 2; }
clone=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
commit=$(cat "$root/vendor/kv.commit")
[ "$1" = update ] && commit=${3:-$commit}
commit=$(git -C "$clone" rev-parse --verify "$commit^{commit}")
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
git -C "$clone" archive "$commit" pkg/kv LICENSE | tar -x -C "$new"
mv "$new/pkg/kv" "$new/kv"
mv "$new/LICENSE" "$new/kv/LICENSE"
for part in $parts; do
    [ "$1" = patch ] && [ "$part" = "$3" ] && break
    patch -s -d "$new/kv" -p1 < "$root/vendor/$part.patch"
done
case $1 in
check)
    diff -r "$new/kv" "$root/vendor/kv" && echo "vendor/kv is Blood's kv at $commit with its patches"
    ;;
update)
    rm -rf "$root/vendor/kv"
    cp -R "$new/kv" "$root/vendor/kv"
    echo "$commit" > "$root/vendor/kv.commit"
    echo "vendor/kv is now Blood's kv at $commit with its patches"
    ;;
patch)
    case " $parts " in *" $3 ") ;; *) echo "$3 isn't the last one of: $parts" >&2; exit 2 ;; esac
    mv "$new/kv" "$new/a"
    cp -R "$root/vendor/kv" "$new/b"
    (cd "$new" && diff -ruN a b || true) | grep -v '^diff -ruN' | sed -E 's/^(---|\+\+\+) ([^	]*)	.*/\1 \2/' > "$root/vendor/$3.patch"
    echo "vendor/$3.patch has $(grep -c '^@@' "$root/vendor/$3.patch") changes"
    ;;
*)
    echo "unknown command: $1" >&2
    exit 2
    ;;
esac
