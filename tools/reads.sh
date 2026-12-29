#!/bin/sh
# Runs blocks in all the ways in which the state can be read and transactions can run ahead, and compares them:
#
#   tools/reads.sh FIXTURES
#
# takes the official block tests for Osaka, BPO1, BPO2 and Amsterdam in the folder `fixtures` of a release of the execution-specs, and
# before them the hostile blocks in apps/reads/blocks. THREADS says how many run at once (16), TASKS how many cores each
# may use (6; with 1 nothing runs ahead), and OUT where the program and the results go (out/reads). LIBRARY_PATH has to
# name the native libraries, as in tools/check.sh.
set -eu
[ $# = 1 ] || { sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 2; }
fixtures=$1/blockchain_tests
cd "$(dirname "$0")/.."
root=$PWD
out=${OUT:-$root/out/reads}
threads=${THREADS:-16}
export LIBRARY_PATH="${LIBRARY_PATH:-$root/.native/ckzg:$root/.native/blst:$root/.native/secp256k1}"
mkdir -p "$out"
rm -f "$out"/part.*
[ -n "${READS:-}" ] || blood build apps/reads -o "$out/reads" --lto full > "$out/build.txt" 2>&1 || { tail -5 "$out/build.txt"; exit 1; }
export out program="${READS:-$out/reads}" BLOOD_THREADS="${TASKS:-6}"
{
    for part in 0 1 2 3 4; do echo "$root/apps/reads/blocks $part 5"; done
    for fork in bpo1 bpo2 bpo1tobpo2attime15k bpo2toamsterdamattime15k osaka amsterdam; do
        of=4
        case $fork in osaka | amsterdam) of=28 ;; esac
        part=0
        while [ $part -lt $of ]; do echo "$fixtures/for_$fork $part $of"; part=$((part + 1)); done
    done
} | xargs -P "$threads" -L 1 sh -c '"$program" "$0" "$1" "$2" > "$out/part.$(basename "$0").$1" 2>&1 || echo "EXIT $0 $1" >> "$out/part.$(basename "$0").$1"'
cat "$out"/part.* | awk '
    /^TOTAL/ { passed += $2; failed += $4; parts++ } /^EXIT/ { stopped++ } /^FAIL/ && shown++ < 20 { print }
    /^RAN/ { for (i = 2; i < NF; i += 2) { sum[$(i + 1)] += $i } }
    END {
        for (name in sum) printf "%s %d, ", name, sum[name]
        printf "\n%d passed, %d failed, %d parts, %d of them ended with an error\n", passed, failed, parts, stopped
        # By its own list, a block takes what has run ahead, and by a wrong one that is noticed now and then.
        exit failed > 0 || stopped > 0 || parts != 77 || !sum["taken_listed"] || !sum["found_out"]
    }'
