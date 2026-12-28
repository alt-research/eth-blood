"""Runs the example chain of execution-apis with Ethereum's specification in Python, and writes what comes of each block.

usage: python example_states.py EXECUTION_APIS/tests OUT.json     (with `ethereum` of execution-specs on the path)

`enginetest --examples` reads the result: blocks, receipts, and the accounts after each block. Nobody has to trust it, since
the client compares all of it with the roots in the headers.
"""
import importlib, json, sys
from ethereum_rlp import rlp
from ethereum_types.numeric import U64, U256, Uint
from ethereum.fork_criteria import ByBlockNumber
from ethereum.state import Account
from ethereum.state_mpt import State, set_account, set_storage, state_root, store_code
from ethereum.state import Address
from ethereum_types.bytes import Bytes, Bytes32

folder, out = sys.argv[1], sys.argv[2]
env = json.load(open(folder + "/forkenv.json"))
genesis = json.load(open(folder + "/genesis.json"))

BY_NUMBER = [
    ("HOMESTEAD", "homestead"), ("TANGERINE", "tangerine_whistle"), ("SPURIOUS", "spurious_dragon"),
    ("BYZANTIUM", "byzantium"), ("CONSTANTINOPLE", "constantinople"), ("ISTANBUL", "istanbul"),
    ("MUIR_GLACIER", "muir_glacier"), ("BERLIN", "berlin"), ("LONDON", "london"),
    ("ARROW_GLACIER", "arrow_glacier"), ("GRAY_GLACIER", "gray_glacier"),
]
BY_TIME = ["shanghai", "cancun", "prague", "osaka", "bpo1", "bpo2", "amsterdam"]

def fork_of(number, time):
    name = "homestead"
    for key, fork in BY_NUMBER:
        if number >= int(env["HIVE_FORK_" + key]): name = fork
    if number >= int(env["HIVE_MERGE_BLOCK_ID"]): name = "paris"
    for fork in BY_TIME:
        if time >= int(env["HIVE_%s_TIMESTAMP" % fork.upper()]): name = fork
    return name

def number(s): return int(s, 0) if isinstance(s, str) else s
def data(s): return bytes.fromhex(s.removeprefix("0x"))

state = State()
for address, it in genesis["alloc"].items():
    address = data(address)
    code = Bytes(data(it.get("code", "0x")))
    set_account(state, Address(address), Account(nonce=Uint(number(it.get("nonce", 0))), balance=U256(number(it["balance"])), code_hash=store_code(state, code)))
    for key, value in it.get("storage", {}).items():
        set_storage(state, Address(address), Bytes32(data(key).rjust(32, b"\0")), U256(int(value, 16)))

def hexed(b): return "0x" + bytes(b).hex()
def show():
    all = {}
    for address, account in state._main_trie._data.items():
        if account is None: continue
        trie = state._storage_tries.get(address)
        all[hexed(address)] = {
            "nonce": hex(account.nonce), "balance": hex(account.balance), "code": hexed(state.get_code(account.code_hash)),
            "storage": {hexed(k): hex(v) for k, v in (trie._data if trie else {}).items() if v},
        }
    return all

raw = open(folder + "/chain.rlp", "rb").read()
items = []
at = 0
while at < len(raw):
    kind = raw[at]
    size = 1 + kind - 0xc0 if kind < 0xf8 else 1 + (kind - 0xf7) + int.from_bytes(raw[at + 1:at + 1 + kind - 0xf7], "big")
    items.append(raw[at:at + size]); at += size

def changed():
    """The accounts that aren't as they were before, with the slots that changed. One that is gone is said to be gone."""
    global shown
    now, out = show(), {}
    for address in sorted(set(now) | set(shown)):
        old, new = shown.get(address), now.get(address)
        if old == new: continue
        before, after = (it["storage"] if it else {} for it in (old, new))
        slots = {k: after.get(k, "0x0") for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)}
        out[address] = dict(new or {"gone": True}, storage=slots)
    shown = now
    return out

shown = {}
result = {"accounts": changed(), "root": hexed(state_root(state)), "blocks": []}
chain, last = None, None
for item in items:
    header = rlp.decode(item)[0]
    n, t = (int.from_bytes(header[i], "big") for i in (8, 11))
    if n == 0: continue
    name = fork_of(n, t)
    fork = importlib.import_module("ethereum.forks.%s.fork" % name)
    fork.validate_proof_of_work = lambda *_: None
    # The base fee begins with London's first block, which the specification knows only for mainnet.
    if name == "london": fork.FORK_CRITERIA = ByBlockNumber(int(env["HIVE_FORK_LONDON"]))
    if chain is None:
        blocks = importlib.import_module("ethereum.forks.homestead.blocks")
        first = [data("0x" + "00" * 32), data("1dcc4de8dec75d7aab85b567b6ccd41ad312451b948a7413f0a142fd40d49347"), data(genesis["coinbase"]), state_root(state),
                 data("56e81f171bcc55a6ff8345e692c0f86e5b48e01b996cadc001622fb5e363b421"), data("56e81f171bcc55a6ff8345e692c0f86e5b48e01b996cadc001622fb5e363b421"), b"\0" * 256,
                 number(genesis["difficulty"]), 0, number(genesis["gasLimit"]), 0, number(genesis["timestamp"]), data(genesis["extraData"]), data(genesis["mixHash"]), number(genesis["nonce"]).to_bytes(8, "big")]
        encoded = rlp.encode([Bytes(x) if isinstance(x, (bytes, bytearray)) else Uint(x) for x in first])
        chain = fork.BlockChain(blocks=[blocks.Block(header=rlp.decode_to(blocks.Header, encoded), transactions=(), ommers=())], state=state, chain_id=U64(int(env["HIVE_CHAIN_ID"])))
        result["first"] = hexed(rlp.encode([rlp.decode(encoded), [], []]))
    if name != last:
        chain = fork.apply_fork(chain) if last else chain
        last = name
    kept = []
    def wrapped(*args, run=fork.apply_body, **kw):
        kept.append(run(*args, **kw)); return kept[-1]
    before, fork.apply_body = fork.apply_body, wrapped
    try: fork.state_transition(chain, rlp.decode_to(fork.Block, item))
    except Exception as e:
        print("block", n, name, "fails:", type(e).__name__, e); break
    finally: fork.apply_body = before
    trie = kept[0].receipts_trie._data
    receipts = [trie[k] for k in sorted(trie, key=lambda k: int.from_bytes(rlp.decode(k), "big"))]
    result["blocks"].append({"number": n, "fork": name, "rlp": hexed(item), "accounts": changed(),
                             "receipts": [hexed(r if isinstance(r, bytes) else rlp.encode(r)) for r in receipts]})
print(len(result["blocks"]), "blocks, last fork", last)
json.dump(result, open(out, "w"))
