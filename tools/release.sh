#!/bin/bash
# Builds the client and packs it for a release:
#
#     tools/release.sh FOLDER
#
# It writes eth-blood-vVERSION-x86_64-linux.tar.gz and SHA256SUMS to FOLDER, and stops if something
# here isn't committed. docs/RELEASES.md has the steps.
set -euo pipefail
mkdir -p "$1"
out=$(realpath "$1")
cd "$(dirname "$0")/.."

if [ -n "$(git status --porcelain)" ]; then
    echo "there are changes that aren't committed" >&2
    exit 1
fi
if [ "$(uname -sm)" != "Linux x86_64" ]; then
    echo "releases are for x86-64 Linux" >&2
    exit 1
fi
wanted=$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' workspace.blood)
if [[ "$(blood --version)" != "blood $wanted "* ]]; then
    echo "this needs Blood $wanted, and here is $(blood --version)" >&2
    exit 1
fi
version=$(sed -n 's/^pub const CLIENT: str = "eth-blood\/v\(.*\)"$/\1/p' pkg/rpc/eth.blood)
[ -n "$version" ]
name=eth-blood-v$version-x86_64-linux
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
licenses=$folder/$name/licenses
mkdir -p "$licenses" "$folder/$name/networks"

[ -f .native/blst/libblst.a ] || tools/get_blst.sh
[ -f .native/ckzg/libckzg.a ] || tools/get_ckzg.sh
[ -f .native/secp256k1/libsecp256k1.a ] || tools/get_secp256k1.sh
export LIBRARY_PATH="$PWD/.native/ckzg:$PWD/.native/blst:$PWD/.native/secp256k1"
blood build ethblood.main --lto full -o "$folder/$name/ethblood"
chmod 755 "$folder/$name/ethblood"

install -m 644 LICENSE THIRD_PARTY.md "$folder/$name"
sed "s/@VERSION@/$version/g; s/@COMMIT@/$(git rev-parse HEAD)/g" tools/release.md > "$folder/$name/README.md"
git archive HEAD networks | tar -x -C "$folder/$name"

# The licenses of what is compiled into the program.
install -m 644 vendor/kv/LICENSE "$licenses/blood-kv"
install -m 644 .native/blst/LICENSE "$licenses/blst"
install -m 644 .native/ckzg/LICENSE "$licenses/c-kzg-4844"
install -m 644 .native/secp256k1/COPYING "$licenses/libsecp256k1"
blood_home=$(dirname "$(readlink -f "$(command -v blood)")")
for file in LICENSE THIRD-PARTY-NOTICES.md UNICODE-LICENSE.txt; do
    install -m 644 "$blood_home/$file" "$licenses/blood-$file"
done

chmod -R u=rwX,go=rX "$folder/$name"
tar -C "$folder" --sort=name --owner=0 --group=0 --numeric-owner \
    --mtime="@$(git log -1 --format=%ct)" -cf - "$name" | gzip -9n > "$out/$name.tar.gz"
cd "$out"
sha256sum "$name.tar.gz" > SHA256SUMS
cat SHA256SUMS
echo "ethblood: $(sha256sum "$folder/$name/ethblood" | cut -d' ' -f1)"
echo "built with $("${CC:-cc}" --version | head -1), $(ldd --version | head -1)"
