#!/bin/bash
# Gives hive's simulator ethereum/rpc-compat a chain that this client can run, with the answers of Geth to all of its questions:
#
#   tools/hive/rpc-tests.sh HIVE EXECUTION-APIS
#
# The simulator's own chain goes through all forks, and this client begins with Osaka. Here the first block has Osaka's rules already, and
# BPO1, BPO2 and Amsterdam come every 15 blocks. Everything else is as execution-apis does it: hive's `hivechain` makes the chain (changed
# in two places, in a copy), and `rpctestgen` asks the version of Geth that execution-apis names. HIVE is the clone that setup.sh got,
# EXECUTION-APIS one of https://github.com/ethereum/execution-apis. Tests about older forks can't be made and aren't there. They stand
# in HIVE/workspace/rpc/left-out.txt.
#
# It changes only the folder of this simulator in HIVE. It needs Docker, and a network only while it builds.
set -euo pipefail
[ $# -eq 2 ] || { sed -n '2,13s/^# \{0,1\}//p' "$0"; exit 2; }
hive=$(cd "$1" && pwd) apis=$(cd "$2" && pwd) work=$1/workspace/rpc me="$(id -u):$(id -g)"
mkdir -p "$work"; work=$(cd "$work" && pwd); rm -rf "$work/hive" "$work/apis" "$work/chain" "$work/tests" "$work/bin"; mkdir "$work/hive" "$work/apis" "$work/chain" "$work/bin"; mkdir -p "$work/go"
(cd "$hive" && tar cf - --exclude=workspace --exclude=clients .) | tar xf - -C "$work/hive"
(cd "$apis" && tar cf - tools) | tar xf - -C "$work/apis"
python3 -I - "$work" << 'END'
import sys

def change(name, old, new):
    path = sys.argv[1] + "/" + name
    text = open(path).read()
    assert text.count(old) == 1, name + " isn't as it was"
    open(path, "w").write(text.replace(old, new))

# Shanghai, Cancun, Prague and Osaka begin together.
change("hive/cmd/hivechain/genesis.go", "\t\tblock += cfg.forkInterval\n",
       '\t\tif fork != "shanghai" && fork != "cancun" && fork != "prague" {\n\t\t\tblock += cfg.forkInterval\n\t\t}\n')
# With a difficulty, Geth takes the first block for one before the merge, and answers calls on it by the rules of London.
change("hive/cmd/hivechain/genesis.go", "return new(big.Int).Set(params.MinimumDifficulty)", "return new(big.Int)")
# A test that looks for the block before the first one would end the whole generator.
change("apis/tools/cmd/rpctestgen/generate.go", "err = test.Run(ctx, testgen.NewT(&test, handler.rpc, chain))",
       'err = func() (err error) {\n\t\t\t\tdefer func() {\n\t\t\t\t\tif why := recover(); why != nil {\n\t\t\t\t\t\terr = fmt.Errorf("%v", why)\n\t\t\t\t\t}\n\t\t\t\t}()\n'
       '\t\t\t\treturn test.Run(ctx, testgen.NewT(&test, handler.rpc, chain))\n\t\t\t}()')
END
go() { docker run --rm --name eb-rpc-build --cpus "${CPUS:-8}" -u "$me" -e HOME=/go-home -e GOFLAGS="-modcacherw -buildvcs=false" -v "$work/go:/go-home" -e GOPATH=/go-home/path "$@"; }
go -v "$work:/work" -w /work/hive golang:1.26 go build -o /work/bin/hivechain ./cmd/hivechain
go -v "$work:/work" -w /work/apis/tools golang:1.26 sh -c 'go build -o /work/bin/rpctestgen ./cmd/rpctestgen && go build -o /work/bin/geth github.com/ethereum/go-ethereum/cmd/geth'
in_box() { docker run --rm --network none -u "$me" -e HOME=/tmp -v "$work:/work" golang:1.26 "$@"; }
in_box /work/bin/hivechain generate --pos --fork-interval 15 --tx-interval 1 --tx-count 4 --length 60 --lastfork amsterdam --outdir /work/chain \
    --outputs genesis,chain,forkenv,headstate,txinfo,accounts,headfcu,bal
# It ends with 1 if it can't make some of them.
in_box /work/bin/rpctestgen --bin /work/bin/geth --chain /work/chain --out /work/tests > "$work/log.txt" 2>&1 || true
python3 -I - "$work" << 'END'
import json, os, re, sys
work = sys.argv[1]
out, count = [], 0
for line in open(work + "/log.txt"):
    if it := re.match(r"(?:generating \S+)?.*failed to fill (\S+): (.*)", line):
        out.append((it[1], it[2]))
for folder, _, names in os.walk(work + "/tests"):
    for name in names:
        if name.endswith(".io"):
            count += 1
            key = os.path.relpath(folder, work + "/tests") + "/" + name[:-3]
            # "One block before the first" is no number.
            asked = [json.loads(line[3:]) for line in open(folder + "/" + name) if line.startswith(">> ")]
            if any("0xffffffffffffffff" in it.get("params", []) for it in asked) and key not in {k for k, _ in out}:
                out.append((key, "asks for a block before the first one"))
for key, _ in out:
    os.remove("%s/tests/%s.io" % (work, key))
with open(work + "/left-out.txt", "w") as text:
    text.writelines("%s: %s\n" % it for it in sorted(out))
print("%d tests, and %d left out" % (count - len(out), len(out)))
END
sim=$hive/simulators/ethereum/rpc-compat
rm -rf "$sim/tests"; cp -r "$work/tests" "$sim/tests"
commit=$(git -C "$apis" rev-parse HEAD)
sed -i "s#^ARG branch=.*#ARG branch=$commit#" "$sim/Dockerfile"
grep -q '^COPY tests' "$sim/Dockerfile" || sed -i 's#^ENTRYPOINT#RUN rm -rf ./tests\nCOPY tests ./tests\nENTRYPOINT#' "$sim/Dockerfile"
