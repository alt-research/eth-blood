#!/bin/sh
# Hive asks for the name of the node here.
set -eu
curl -sf -H 'Content-Type: application/json' \
    -d '{"jsonrpc":"2.0","id":1,"method":"admin_nodeInfo","params":[]}' http://127.0.0.1:8545 | jq -er .result.enode
