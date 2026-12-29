#!/bin/sh
# What everybody runs before a push, on Linux with the official tests at hand:
#
#   tools/check.sh FIXTURES [MAINNET]
#
# FIXTURES is the folder `fixtures` of a release of the execution-specs, and MAINNET one with blocks of the main network
# and their witnesses, as `ethtest` reads them. It checks and builds everything, and then runs the tests of states, of
# blocks, with payloads, and of transactions alone for all forks from Osaka to Amsterdam
#
#   - all of them on the EVM alone,
#   - all of them through the client's import, with the database's files in memory,
#   - a part of them with these files on the disk,
#   - those with choices of the head, and those with payloads for the rules of Osaka and of Amsterdam, through the Engine API,
#   - how much one value takes from the disk, on a state of a million slots that isn't in memory,
#   - chains with branches, given to the program in a random order, with kills and changed files on the way,
#   - the tests in all packages, unless TESTS=0,
#
# and a part of the mainnet blocks. Which part it is depends on the commit, so that over time all have their turn, and so
# does the order of the chains. PART=K/N chooses another part and SEED=N another order, THREADS says how many run at once
# (16), and OUT where programs and results go (out/check). With RATTLE=PROGRAM, eth-rattle's client, there are new chains too.
set -eu
[ $# -ge 1 ] || { sed -n '2,20s/^# \{0,1\}//p' "$0"; exit 2; }
fixtures=$1
mainnet=${2:-}
cd "$(dirname "$0")/.."
out=${OUT:-$PWD/out/check}
threads=${THREADS:-16}
mkdir -p "$out"
start=$(date +%s)

[ -f .native/blst/libblst.a ] || tools/get_blst.sh > /dev/null
[ -f .native/ckzg/libckzg.a ] || tools/get_ckzg.sh > /dev/null
[ ! -x tools/get_secp256k1.sh ] || [ -e .native/secp256k1 ] || tools/get_secp256k1.sh > /dev/null
export LIBRARY_PATH="$PWD/.native/ckzg:$PWD/.native/blst:$PWD/.native/secp256k1${LIBRARY_PATH:+:$LIBRARY_PATH}"

failed=
note() { printf '%4s s  %s\n' $(($(date +%s) - start)) "$*"; }
# run NAME COMMAND...: runs it, keeps what it says in a file, and shows the ends of that if it fails
run() {
    name=$1
    shift
    if "$@" > "$out/$name.txt" 2>&1; then
        note "$name: right. $(grep -E '^ +all |[0-9] passed' "$out/$name.txt" | tail -1 | tr -s ' ')"
        return 0
    fi
    note "$name: WRONG, see $out/$name.txt"
    head -c 3000 "$out/$name.txt"
    tail -5 "$out/$name.txt"
    return 1
}
step() { run "$@" || failed="$failed $1"; }

# This looks at the tests in the packages too, and goes on beside the rest.
run check blood check &
checking=$!

# So do the tests in the packages. Blood runs them almost one after the other, so they go in groups that take about as long as each other,
# each with a store of its own for the compiler: with the same one, a build would stop them. On a busy machine a few of them take more than
# the 30 seconds that are the rule.
packages() {
    # Only packages with tests of their own: for others, Blood takes the tests of those who use them.
    others=$(grep -rl '^test "' --include='*.blood' vendor pkg apps | cut -d / -f 1,2 | sort -u |
        grep -v -x -e pkg/store -e vendor/evm -e vendor/discv5 -e pkg/snap -e pkg/mpt -e pkg/net -e pkg/live -e vendor/kv)
    started=
    for group in "pkg/store" "vendor/evm vendor/discv5" "pkg/snap pkg/mpt" "pkg/net pkg/live vendor/kv" "$(echo $others)"; do
        first=$(echo "${group%% *}" | tr / -)
        BLOOD_TEST_TIMEOUT_MS=180000 blood --db "$out/compiler/$first" test $group > "$out/tests-$first.txt" 2>&1 &
        started="$started $!:$first"
    done
    passed=0
    bad=
    for one in $started; do
        file="$out/tests-${one#*:}.txt"
        wait "${one%%:*}" || true
        # The last line says ok only if nothing failed, and nothing was refused.
        count=$(sed -n '$s/^ok .* passed=\([0-9]*\) failed=0 .*refused=0.*/\1/p' "$file")
        if [ -n "$count" ] && [ "$count" != 0 ]; then passed=$((passed + count)); continue; fi
        bad="$bad $file"
        grep -E '^(refused|error)|^  (fail|timeout|trap|rerun)|listed=' "$file" || true
    done
    [ -z "$bad" ] || { echo "see$bad"; return 1; }
    # A package that is in no group would only make the number smaller, and nobody would see it.
    all=$(blood --db "$out/compiler/pkg-store" test --list 2>&1 | sed -n '$s/^ok listed=\([0-9]*\) .*/\1/p')
    [ "$passed" = "$all" ] || { echo "$passed tests passed, but there are $all"; return 1; }
    echo "$passed passed, 0 failed"
}
testing=
[ "${TESTS:-1}" = 0 ] || { run packages packages & testing=$!; }
for app in ethtest enginetest ethblood bigstate; do step "build-$app" blood build "apps/$app" -o "$out/$app"; done
[ -z "$failed" ] || { wait $checking $testing || true; exit 1; }

# A folder that is missing would only make the numbers smaller, and nobody would see it.
folders=
changes="osakatobpo1attime15k bpo1tobpo2attime15k bpo2toamsterdamattime15k amsterdamtobpoincreaseattime15k amsterdamtobpodecreaseattime15k"
for form in state_tests blockchain_tests blockchain_tests_engine blockchain_tests_sync transaction_tests; do
    forks="osaka amsterdam"
    case $form in blockchain_tests | blockchain_tests_engine) forks="$forks bpo1 bpo2 amsterdambpoincrease amsterdambpodecrease $changes" ;; esac
    for fork in $forks; do
        [ -d "$fixtures/$form/for_$fork" ] || { echo "no folder $fixtures/$form/for_$fork" >&2; exit 2; }
        folders="$folders $fixtures/$form/for_$fork"
    done
done
commit=$(git rev-parse HEAD 2> /dev/null || cat .commit 2> /dev/null || date +%j)
some=$(printf '%s' "$commit" | cksum | cut -d ' ' -f 1)
PART=${PART:-$((some % 48 + 1))/48}
SEED=${SEED:-$((some % 100000))}

step evm "$out/ethtest" --through evm --threads "$threads" $folders
step client "$out/ethtest" --through client --threads "$threads" $folders
part=$PART
step disk "$out/ethtest" --through disk --part "$PART" --threads "$threads" --dir "$out" $folders
step engine-heads "$out/enginetest" "$fixtures/blockchain_tests_engine_reorg/for_osaka" "$fixtures"/blockchain_tests_engine_reorg/for_*amsterdam*
step engine-payloads "$out/enginetest" "$fixtures/blockchain_tests_engine/for_osaka/osaka" "$fixtures/blockchain_tests_engine/for_amsterdam/amsterdam" \
    "$fixtures"/blockchain_tests_engine/for_*amsterdam*15k
step disk-reads python3 -I tools/disk-reads.py "$out/bigstate" --folder "$out"
chains() { rm -rf "$out/chains"; python3 -I tools/random-chains.py "$@" --kills 4 --damage 5 --at-once "$(((threads + 1) / 2))" --folder "$out/chains"; }
step chains chains play "$out/ethblood" "$SEED" tools/chains/*.json.xz
[ -z "${RATTLE:-}" ] || step new-chains chains run "$out/ethblood" "$RATTLE" "$SEED" 4 --beside "$RATTLE"
[ -z "${RATTLE:-}" ] || step new-chains-amsterdam chains run "$out/ethblood" "$RATTLE" "$SEED" 4 --amsterdam --beside "$RATTLE"
if [ -n "$mainnet" ]; then
    # With fewer blocks than parts, some parts have none.
    [ "$(find "$mainnet" -name '*.json' | wc -l)" -ge "${PART#*/}" ] || PART=1/1
    step mainnet "$out/ethtest" --part "$PART" --threads "$threads" "$mainnet"
fi
wait $checking || failed="$failed check"
[ -z "$testing" ] || wait $testing || failed="$failed packages"
[ -z "$failed" ] || { echo "wrong:$failed"; exit 1; }
note "all is right, with the part $part for the disk and the order $SEED of the chains"
