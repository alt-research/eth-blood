#!/bin/sh
# Starts eth-blood in hive, which says in environment variables what it wants.
set -eu
jq -f /genesis.jq /genesis.json > /network.json
# Hive's own key, which its simulators know: "secret" five times, and "se"
printf '%s' 7365637265747365637265747365637265747365637265747365637265747365 > /jwt.hex
# The blocks that it should have at the start: a chain, and then single ones, whose files are numbered.
blocks=$([ ! -e /chain.rlp ] || printf ',/chain.rlp'; ls /blocks 2> /dev/null | sort -n | sed 's/^/,\/blocks\//' | tr -d '\n')
set -- --genesis /network.json --folder /data --jwt-secret /jwt.hex --address 0.0.0.0
set -- "$@" --listen 0.0.0.0:30303 --public "$(hostname -i | cut -d' ' -f1)" --discovery on --admin on
[ -z "$blocks" ] || set -- "$@" --import "${blocks#,}"
case ${HIVE_NODETYPE:-} in snap) set -- "$@" --sync snap ;; full) set -- "$@" --sync blocks ;; esac
[ -z "${HIVE_BOOTNODE:-}" ] || set -- "$@" --bootnodes "$HIVE_BOOTNODE"
[ -z "${HIVE_TARGET_GAS_LIMIT:-}" ] || set -- "$@" --gas-limit "$HIVE_TARGET_GAS_LIMIT"
exec ethblood "$@"
