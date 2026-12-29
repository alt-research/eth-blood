#!/bin/bash
# Runs tools/snap_sync.py beside Geth, both in containers without a network.
#
#   tools/snap_sync.sh FOLDER make [amsterdam|osaka]                builds the chain in FOLDER, which takes a few minutes and 3 GB
#   tools/snap_sync.sh FOLDER more COUNT                            puts so many blocks onto the chain
#   tools/snap_sync.sh FOLDER run ETHBLOOD FROM KILLS PACE [CLIENT]     syncs from geth, from other (eth-rattle's CLIENT) or from both
#   tools/snap_sync.sh FOLDER old ETHBLOOD FROM KILLS PACE [CLIENT] [LIAR]     the same with the blocks from before the state (old_blocks.py)
#   tools/snap_sync.sh FOLDER long COUNT [EMPTY]                    puts so many blocks as long as the main network's onto the chain, and then empty ones
set -euo pipefail
[ $# -ge 2 ] || { sed -n '2,8p' "$0"; exit 2; }
here=$(cd "$(dirname "$0")/.." && pwd); work=$(mkdir -p "$1" && cd "$1" && pwd); what=$2; shift 2
image=${GETH_IMAGE:-ethereum/client-go:v1.17.12}; me="$(id -u):$(id -g)"; tag=${TAG:-eb-net}; geth=$tag-geth; tool=snap_sync
trap 'docker stop -t 60 $geth > /dev/null 2>&1 || true; docker logs $geth > "$work/geth.log" 2>&1 || true; docker rm -f $geth $tag-snap > /dev/null 2>&1 || true' EXIT
python() { # OPTIONS-FOR-DOCKER -- ARGUMENTS
    local options=(); while [ "$1" != -- ]; do options+=("$1"); shift; done; shift
    docker run --rm --name $tag-snap --cpus "${CPUS:-6}" -e SCALE -e LINE -e SYNC -e CUTS -e LIAR_HOW -e LIAR_SECONDS -e LIAR_LOG -u "$me" "${options[@]}" -v /usr:/usr:ro -v "$here:/repo:ro" -v "$work:/work" -w /work \
        ubuntu:24.04 python3 -B "/repo/tools/$tool.py" "$@"
}
if [ "$what" = make ]; then
    rm -rf "$work/geth" "$work/blocks.jsonl" "$work/other"; printf '5e%.0s' $(seq 32) > "$work/jwt.hex"
    python --network none -- genesis /work "$@"
    docker run --rm --network none -u "$me" -v "$work:/work" "$image" --datadir /work/geth init /work/genesis.json > "$work/init.log" 2>&1
fi
docker run -d --name $geth --network none --cpus "${GETH_CPUS:-3}" -u "$me" -v "$work:/work" "$image" --datadir /work/geth --syncmode full \
    --cache 2048 --nat extip:127.0.0.1 --port 30303 --nodiscover --http --http.api admin,eth,net,debug --rpc.txfeecap 0 --rpc.gascap 0 \
    --miner.gaslimit 1000000000 --authrpc.jwtsecret /work/jwt.hex > /dev/null
if [ "$what" = make ]; then python --network "container:$geth" -- make /work; exit; fi
if [ "$what" = more ]; then python --network "container:$geth" -- more /work "$1"; exit; fi
if [ "$what" = long ]; then tool=old_blocks; python --network "container:$geth" -- /work long "$@"; exit; fi
mkdir -p "$work/bin"; cp "$1" "$work/bin/ethblood"; from=$2 kills=$3 pace=$4
more=()
if [ $# -gt 4 ]; then cp "$5" "$work/bin/other"; more+=(/work/bin/other); fi
if [ $# -gt 5 ]; then cp "$6" "$work/bin/liar"; more+=(/work/bin/liar); fi
if [ "$what" = old ]; then tool=old_blocks; set -- /work; else set -- run /work; fi
python --network "container:$geth" -- "$@" /work/bin/ethblood "$from" "$kills" "$pace" "${more[@]}"
