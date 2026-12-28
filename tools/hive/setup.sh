#!/bin/sh
# Adds eth-blood to a clone of https://github.com/ethereum/hive, with a program that is built already:
#
#   tools/hive/setup.sh HIVE ETHBLOOD
set -eu
[ $# -eq 2 ] || { sed -n '2,4s/^# \{0,1\}//p' "$0"; exit 2; }
here=$(dirname "$0")
folder=$1/clients/eth-blood
mkdir -p "$folder"
cp "$here/Dockerfile" "$here/hive.yaml" "$here/genesis.jq" "$here/start.sh" "$here/enode.sh" "$folder/"
cp "$2" "$folder/ethblood"
# Simulators that bring no first block of their own mean Geth's.
cp "$1/clients/go-ethereum/genesis.json" "$folder/genesis.json"
