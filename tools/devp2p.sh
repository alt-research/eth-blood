#!/bin/bash
# go-ethereum's own tests of devp2p, against ethblood, eth-rattle or Geth. Everything runs in containers, and the clients and the tests in
# ones without a network.
#
#   tools/devp2p.sh FOLDER chain HIVE [FORK]        builds hivechain from hive's sources, and a chain of 600 blocks that begins with Osaka,
#                                                   or with another fork, such as amsterdam
#   tools/devp2p.sh FOLDER ethblood PROGRAM TEST [PATTERN]
#   tools/devp2p.sh FOLDER eth-rattle PROGRAM TEST [PATTERN]
#   tools/devp2p.sh FOLDER geth IMAGE TEST [PATTERN]
#
# TEST is discv4, discv5, eth, snap or snap2. The test program comes from hive's image for its simulator devp2p, or from the image in DEVP2P_IMAGE.
#
# The test program calls a test passed that it skips, because the client doesn't speak a version of a protocol, and only its log says so.
# This prints such a test as SKIPPED, and counts it apart. It ends with 1 if a test fails.
#
# Two tests of snap compare with fixed values of go-ethereum's own chain, which begins with older forks. They fail with every client on this
# one. What counts there is that the answers are the same as Geth's.
set -euo pipefail
[ $# -ge 3 ] || { sed -n '2,19p' "$0"; exit 2; }
work=$(mkdir -p "$1" && cd "$1" && pwd); kind=$2; from=$3
me="$(id -u):$(id -g)"; base=ubuntu:24.04; tests=${DEVP2P_IMAGE:-hive/simulators/devp2p:latest}

if [ "$kind" = chain ]; then
    mkdir -p "$work/bin" "$work/go"; rm -rf "$work/chain"; mkdir "$work/chain"
    docker run --rm --cpus "${CPUS:-8}" --name eb-net-hivechain -u "$me" -e HOME=/work/go -e GOCACHE=/work/go/cache -e GOPATH=/work/go/path \
        -e GOFLAGS=-modcacherw -e CGO_ENABLED=0 -v "$(cd "$from" && pwd):/source:ro" -v "$work:/work" -w /source golang:1.26 \
        go build -o /work/bin/hivechain ./cmd/hivechain
    rm -rf "$work/go"
    docker run --rm --network none -u "$me" -v "$work:/work" $base /work/bin/hivechain generate --pos --fork-interval 0 --tx-interval 1 \
        --length 600 --lastfork "${4:-osaka}" --outdir /work/chain --outputs accounts,genesis,chain,headstate,txinfo,headblock,headfcu,newpayload,forkenv
    exit
fi

test=$4; pattern=${5:-}; name=eb-net-$kind-$test; run=/work/run-$kind-$test; own=$work/run-$kind-$test
rm -rf "$own"; mkdir -p "$own/data"; printf '0x%s' "$(printf '5e%.0s' $(seq 32))" > "$own/jwt"
trap 'docker logs $name > "$own/client.log" 2>&1 || true; docker rm -f $name > /dev/null 2>&1 || true' EXIT
start() { docker run -d --name "$name" --network none --cpus "${CPUS:-4}" -u "$me" -v "$work:/work" "$@" > /dev/null; }
# Both kinds of discovery at one port, as in a real network
case $test in discv4 | discv5) finds=on ;; *) finds=off ;; esac
case $kind in
ethblood)
    cp "$from" "$own/client"
    start $base "$run/client" --genesis /work/chain/genesis.json --folder "$run/data/all" --jwt-secret "$run/jwt" --import /work/chain/chain.rlp \
        --engine-port 8551 --port 8545 --listen 127.0.0.1:30303 --discovery "$finds" ;;
eth-rattle)
    cp "$from" "$own/client"
    start $base "$run/client" --genesis /work/chain/genesis.json --data "$run/data" --jwt "$run/jwt" --import /work/chain/chain.rlp \
        --engine 127.0.0.1:8551 --rpc 127.0.0.1:8545 --listen 127.0.0.1:30303 ;;
geth)
    once() { docker run --rm --network none -u "$me" -v "$work:/work" "$from" --datadir "$run/data" "$@" >> "$own/start.log" 2>&1; }
    once init /work/chain/genesis.json
    once --gcmode archive --syncmode full import /work/chain/chain.rlp
    start "$from" --datadir "$run/data" --gcmode archive --syncmode full --nat extip:127.0.0.1 --port 30303 --bootnodes "" \
        "$([ $finds = off ] && echo --nodiscover || echo --discovery.v5)" --authrpc.jwtsecret "$run/jwt" ;;
*) sed -n '2,19p' "$0"; exit 2 ;;
esac
node=
for _ in $(seq 120); do
    node=$(docker logs "$name" 2>&1 | grep -o 'enode://[^ "]*' | head -1 || true)
    [ -n "$node" ] && break
    sleep 0.5
done
[ -n "$node" ] || { echo "the client hasn't said its name, see $own/client.log"; exit 1; }
sleep 1
devp2p() {
    { docker run --rm --network "container:$name" -v "$work/chain:/chain:ro" --entrypoint ./devp2p "$tests" "$@" ${pattern:+--run "$pattern"} 2>&1 || true; } |
        tee "$own/tests.log" | awk '
            /^-- RUN / { skipped = 0 }
            /skipping: / { skipped = 1 }
            /^-- OK / && skipped { sub(/^-- OK/, "-- SKIPPED"); print; skip++; next }
            /^-- OK / { pass++ }
            /^-- FAIL / { fail++ }
            /^[0-9]+\/[0-9]+ tests passed/ { next }
            { print }
            END { printf "%d passed, %d failed, %d skipped\n", pass, fail, skip; exit (fail > 0 || pass + skip == 0) }'
}
if [ "$test" = discv4 ]; then
    devp2p discv4 test --remote "$node" --listen1 127.0.0.1 --listen2 127.0.0.2
elif [ "$test" = discv5 ]; then
    devp2p discv5 test --listen1 127.0.0.1 --listen2 127.0.0.2 "$node"
else
    devp2p rlpx "$test-test" --chain /chain --node "$node" --engineapi http://127.0.0.1:8551 --jwtsecret "$(cat "$own/jwt")"
fi
