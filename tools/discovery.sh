#!/bin/bash
# Runs tools/discovery.py in a container without a network, with Geth from its image.
#
#   tools/discovery.sh FOLDER ETHBLOOD GENESIS GETH-IMAGE [v4|v5|on|v4-6|v5-6|on-6|name ..]
set -euo pipefail
[ $# -ge 4 ] || { sed -n '2,4p' "$0"; exit 2; }
work=$(mkdir -p "$1" && cd "$1" && pwd); tools=$(cd "$(dirname "$0")" && pwd); me="$(id -u):$(id -g)"
cp "$2" "$work/ethblood"; cp "$3" "$work/genesis.json"; cp "$tools/discovery.py" "$work/"
id=$(docker create "$4"); docker cp -q "$id:/usr/local/bin/geth" "$work/geth"; docker rm "$id" > /dev/null
shift 4
# The machine's own Python and libraries are only read.
docker run --rm --name eb-net-discovery --network none --cpus "${CPUS:-4}" -u "$me" -v /usr:/usr:ro -v "$work:/work" -w /work ubuntu:24.04 \
    python3 -B /work/discovery.py /work/ethblood /work/genesis.json /work/run --geth /work/geth "$@"
