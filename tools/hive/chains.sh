#!/bin/bash
# Gives hive's simulators devp2p and ethereum/sync chains that begin with Osaka, or with Amsterdam:
#
#   tools/hive/chains.sh HIVE [osaka|amsterdam]
#
# Theirs begin with older forks, and there this client says itself that it can't run them. HIVE is the clone that setup.sh got. This changes
# only its folders of these two simulators, and `git checkout simulators` in it brings back what was there. The chains are new each time.
# hivechain, which makes them, comes from hive's own sources. It runs in containers without a network, once it is built.
set -euo pipefail
[ $# -ge 1 ] || { sed -n '2,8s/^# \{0,1\}//p' "$0"; exit 2; }
here=$(cd "$(dirname "$0")" && pwd) hive=$(cd "$1" && pwd) fork=${2:-osaka}
work=$hive/workspace/chains-$fork
"$here/../devp2p.sh" "$work" chain "$hive" "$fork"

# devp2p: in the image, the chain lies where go-ethereum's was. Its two tests of discovery name forks by themselves.
sim=$hive/simulators/devp2p
rm -rf "$sim/chain"; cp -r "$work/chain" "$sim/chain"
grep -q '^COPY chain' "$sim/Dockerfile" || sed -i 's#^ENTRYPOINT#RUN rm -rf /testchain\nCOPY chain /testchain\nENTRYPOINT#' "$sim/Dockerfile"
python3 -I - "$sim" << 'END'
import json, re, sys
env = json.load(open(sys.argv[1] + "/chain/forkenv.json"))
path = sys.argv[1] + "/main.go"
text = open(path).read()
lines = "".join('"%s": "%s", ' % it for it in sorted(env.items()) if it[0] not in ("HIVE_NETWORK_ID", "HIVE_CHAIN_ID"))
text, count = re.subn(r'(\s*"HIVE_FORK_\w+":\s*"0",)+(\s*"HIVE_LOGLEVEL")', lambda m: "\n" + lines + m[2], text)
text, again = (text, 0) if count else re.subn(r'\n"HIVE_[^\n]*(\n\s*"HIVE_LOGLEVEL")', lambda m: "\n" + lines + m[1], text)
assert count + again == 2, "main.go of the simulator devp2p isn't as it was"
open(path, "w").write(text)
END

# sync: as its mkchain.sh does it
sim=$hive/simulators/ethereum/sync
rm -rf "$work/sync"; mkdir "$work/sync"
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$work:/work" ubuntu:24.04 /work/bin/hivechain generate --pos --length 3000 --tx-interval 5 \
    --fork-interval 0 --finalized-distance 50 --lastfork "$fork" --outdir /work/sync --outputs forkenv,genesis,chain,headblock,headfcu,headnewpayload
cp "$work/sync/"* "$sim/chain/"
