#!/bin/bash
# Kills a program that writes to a store, at random moments, and looks each time whether the store is sound.
#
#   tools/crash.sh PROGRAM FOLDER SEED ROUNDS [fill]       PROGRAM is apps/crash, built
#
# It writes blocks. With `fill` it fills the store with whole files and takes out ranges, as the sync of a state does.
set -u
[ $# -eq 4 ] || [ "$#,${5:-}" = 5,fill ] || { sed -n '2,6s/^# \{0,1\}//p' "$0"; exit 2; }
program=$1 folder=$2 seed=$3 rounds=$4 write=write check=check
[ $# -eq 4 ] || { write=fill; check=filled; }
[ ! -e "$folder" ] || { echo "$folder is there already"; exit 2; }
mkdir -p "$folder"
RANDOM=$seed
for ((i = 1; i <= rounds; i++)); do
    "$program" $write "$folder/db" "$seed" > "$folder/written" 2> "$folder/errors" &
    pid=$!
    sleep "0.$(printf %03d $((RANDOM % 700 + 20)))"
    kill -9 $pid 2> /dev/null || { echo "round $i: it stopped by itself"; cat "$folder/errors"; exit 1; }
    wait $pid 2> /dev/null
    # The last line may be cut short.
    last=$(sed -n '$!p' "$folder/written" | tail -1)
    [ -n "$last" ] || last=${before:-0}
    said=$("$program" $check "$folder/db" "$seed" "$last" 2>&1) || { echo "round $i, block $last: $said"; exit 1; }
    before=$last
done
echo "$rounds kills, and the store was sound after each. At the end: $said"
