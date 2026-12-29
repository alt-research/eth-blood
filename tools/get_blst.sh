#!/bin/sh
# Fetches blst v0.3.17 into .native/blst and builds it. Then build this repository with
#   export LIBRARY_PATH="$PWD/.native/ckzg:$PWD/.native/blst"
# where tools/get_ckzg.sh makes the first of the two.
set -eu
cd "$(dirname "$0")/.."
commit=54e6e55674722fc2797ebb4bbb71b26d881eb4b8
rm -rf .native/blst
mkdir -p .native
git clone -q --depth 1 --branch v0.3.17 https://github.com/supranational/blst .native/blst
cd .native/blst
if [ "$(git rev-parse HEAD)" != "$commit" ]; then
    echo "blst v0.3.17 isn't the commit that was tested: $(git rev-parse HEAD)" >&2
    exit 1
fi
# Without the second setting, the library only runs on processors with all that this one has (ADX).
# With it, it looks at its start.
./build.sh -O2 -D__BLST_PORTABLE__ > /dev/null
ls libblst.a

# What pkg/bls12 takes for granted. This doesn't compile if blst's header says something else.
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror -fsyntax-only -DCHECK_AGAINST_HEADER -Ibindings ../../pkg/bls12/sums.c
