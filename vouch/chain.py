"""Vouch.sol on its chain (ECONOMICS.md, "VOUCH") over Ethereum's JSON-RPC: what the ledger reads of
it (its supply, first day and Deposited logs, and its Bought and Sold for prime's page, kept in
the store as read), the root of what each
address is owed in all, the ledger's totals and root published by Vouch's key each day, and the
ledger a root is of found again, for a claim's proof. eth-abi encodes and eth-account signs, as
Satori's publisher builds its calldata by hand, so no web3."""
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.request

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address

from vouch import db, ledger, nostr

DEPOSITED, BOUGHT, SOLD = ("0x" + keccak(text=e).hex() for e in (  # the logs a Reader keeps
    "Deposited(bytes32,address,uint256)",
    "Bought(address,bytes32,uint256,uint256,uint256,uint256)",
    "Sold(address,uint256,uint256,uint256,uint256)"))
PUBLISH = "publish(bytes32,uint256,uint256,uint256)"
WAIT_S = 60  # the most a transaction waits for its receipt
LOG_WINDOW = 2000  # blocks an eth_getLogs reads: coined's on PublicNode's Base RPC, which answered
# 10,000 (coined deploy/central/RUNBOOK.md, "Going to Base mainnet"), where mainnet.base.org refuses
# eth_getLogs
CONFIRMATIONS = 5  # blocks behind the head a read stops, so no deposit read is reorganized away:
# coined's on Base, where PublicNode's reth refuses a range past its head rather than answer it short
LOCAL = 31337  # anvil's chain id: Vouch's chain on this box (services.sh's vouch-chain), one node
# that mines each transaction at once and never reorganizes, so its deposits are read to its head
BASE = 8453  # Base's chain id: Vouch.sol's public chain, beside coined's USDC
FRESH_S = 2  # a read within it of the last reads no blocks: Base's blocks come each 0.2 s (12-15)
RPC = {LOCAL: "http://127.0.0.1:8547", BASE: "https://base-rpc.publicnode.com"}  # a chain's RPC,
# VOUCH_RPC's default for the CLI's transactions; Base's PublicNode's, as LOG_WINDOW's


def rpc(url, method, *params):
    """One JSON-RPC call's result; its error raised, with a revert's data."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)})
    with urllib.request.urlopen(urllib.request.Request(
            url, body.encode(), {"Content-Type": "application/json"}), timeout=30) as r:
        out = json.load(r)
    if err := out.get("error"):
        raise RuntimeError(f"{method}: {err.get('message')} {err.get('data') or ''}".strip())
    return out["result"]


def rpcs(env=None):
    """Each chain's RPC by its id, as a use report's transaction is proved on it (used.py):
    RPC's, overridden by the environment's VOUCH_RPC_<chain id>."""
    env = os.environ if env is None else env
    return {**RPC, **{int(k[len("VOUCH_RPC_"):]): v.strip() for k, v in env.items()
                      if k.startswith("VOUCH_RPC_") and k[len("VOUCH_RPC_"):].isdigit()
                      and v.strip()}}


def depth(chain_id):
    """The blocks behind the head a transaction is read: none on LOCAL, CONFIRMATIONS on any
    other chain (Reader)."""
    return 0 if chain_id == LOCAL else CONFIRMATIONS


def calldata(signature, *args):
    """A call's data: its selector, then its arguments ABI-encoded by the signature's types."""
    types = signature[signature.index("(") + 1:-1]
    return keccak(text=signature)[:4] + encode(types.split(",") if types else [], list(args))


def call(url, to, signature, *args, returns=("uint256",)):
    """A view's answer at the latest block, decoded."""
    out = rpc(url, "eth_call", {"to": to, "data": "0x" + calldata(signature, *args).hex()},
              "latest")
    return decode(list(returns), bytes.fromhex(out[2:]))


def send(url, key, to, data):
    """A transaction from key's address calling to with data, signed, sent and its receipt
    waited on, an RPC's refusal of it meanwhile taken as not mined yet; a revert raised (by
    eth_estimateGas, with its error)."""
    me, to = Account.from_key(key).address, to_checksum_address(to)  # eth-account's form
    tx = {"from": me, "to": to, "data": "0x" + data.hex()}
    gas = int(rpc(url, "eth_estimateGas", tx), 16)
    signed = Account.sign_transaction({
        "to": to, "data": data, "value": 0, "gas": gas * 6 // 5,
        "gasPrice": int(rpc(url, "eth_gasPrice"), 16),
        "nonce": int(rpc(url, "eth_getTransactionCount", me, "pending"), 16),
        "chainId": int(rpc(url, "eth_chainId"), 16)}, key)
    sent = rpc(url, "eth_sendRawTransaction", "0x" + bytes(signed.raw_transaction).hex())
    refused = None
    for _ in range(WAIT_S * 5):
        try:
            receipt = rpc(url, "eth_getTransactionReceipt", sent)
        except (OSError, RuntimeError) as e:  # PublicNode's Base RPC refuses a hash it does not
            receipt, refused = None, e  # hold yet, HTTP 403, where a node answers null
        if receipt:
            if int(receipt["status"], 16) != 1:
                raise RuntimeError(f"{sent} reverted")
            return sent
        time.sleep(0.2)
    raise TimeoutError(f"{sent} not mined in {WAIT_S} s" + (f": {refused}" if refused else ""))


def words(log):
    """A log's arguments not indexed, each a uint256."""
    return [int(log["data"][i:i + 64], 16) for i in range(2, len(log["data"]), 64)]


def emitted(url, tx, topic):
    """Of each log of the event topic (BOUGHT, SOLD) in transaction tx's receipt, its arguments
    not indexed."""
    return [words(log) for log in rpc(url, "eth_getTransactionReceipt", tx)["logs"]
            if log["topics"][:1] == [topic]]


class Reader:
    """Vouch.sol as the ledger takes it, read as its chain grows: PARAMS, its chain's id and
    address, read once, and every deposit so far.
    Its Deposited logs, and its Bought and Sold, which prime's page lists, are read from start, the
    block it was deployed in, to CONFIRMATIONS behind the head (none on LOCAL), LOG_WINDOW blocks a
    call, each window kept in the store (deposits, trades, chain_read), so a read, a restart's
    too, takes new blocks only; a read within fresh_s of the last takes none. A read that fails leaves what was read: a deposit not read yet only refuses a
    spend till it is."""

    def __init__(self, url, contract, start=0, confirmations=None, window=LOG_WINDOW,
                 fresh_s=FRESH_S):
        self.url, self.contract, self.start = url, contract.lower(), start
        self.confirmations, self.window, self.fresh_s = confirmations, window, fresh_s
        self.id = None
        self.deposits, self.read_to = (), None
        self.read_at = float("-inf")
        self.lock = threading.Lock()

    def read(self, path):
        """(params, ledger.Chain) for the ledger, the deposits of the store at path brought up to
        date first."""
        with self.lock:
            if self.id is None:  # kept once the store is read, so a read that fails is again
                id = int(rpc(self.url, "eth_chainId"), 16)
                if self.confirmations is None:
                    self.confirmations = 0 if id == LOCAL else CONFIRMATIONS
                self.params = ledger.PARAMS
                self._kept(path)
                self.id = id
            if time.monotonic() - self.read_at >= self.fresh_s:
                try:
                    self._catch_up(path)
                    self.read_at = time.monotonic()
                except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:
                    # what was read stands
                    print(f"vouch.chain: reading {self.contract}'s deposits: {e}", file=sys.stderr,
                          flush=True)
            return self.params, ledger.Chain(self.id, self.contract, self.deposits)

    def _kept(self, path):
        """The block the store says is read to, then its deposits to that block alone: one
        another process's Reader keeps after it is read again, never skipped."""
        with db.connect(path) as c:
            row = c.execute("select block from chain_read where contract = ?",
                            (self.contract,)).fetchone()
            self.read_to = row["block"] if row else self.start - 1
            self.deposits = tuple(ledger.Deposit(r["identity"], r["amount"], r["at"])
                                  for r in c.execute(
                                      "select identity, amount, at from deposits where contract = ?"
                                      " and block <= ? order by block, log",
                                      (self.contract, self.read_to)))

    def _catch_up(self, path):
        """Each window's logs, in the chain's order, with their block's time, kept with the block
        read to: a deposit's identity (the indexed bytes32, a Nostr key) and amount; a trade's
        address, a buy's identity (None when to the wallet), and its USDC and VOUCH."""
        head = int(rpc(self.url, "eth_blockNumber"), 16) - self.confirmations
        while self.read_to < head:
            start, end = self.read_to + 1, min(self.read_to + self.window, head)
            logs = rpc(self.url, "eth_getLogs", {
                "address": self.contract, "topics": [[DEPOSITED, BOUGHT, SOLD]],
                "fromBlock": hex(start), "toBlock": hex(end)})
            at = {}
            for log in logs:
                if (b := log["blockNumber"]) not in at:
                    at[b] = int(rpc(self.url, "eth_getBlockByNumber", b, False)["timestamp"], 16)
            rows, trades = [], []
            for log in logs:
                (event, *keys), n = log["topics"], words(log)
                where = (self.contract, int(log["blockNumber"], 16), int(log["logIndex"], 16))
                if event == DEPOSITED:
                    rows.append((*where, keys[0][2:], n[0], at[log["blockNumber"]]))
                else:  # Bought's data opens with the USDC spent and the VOUCH gained, Sold's with
                    # the VOUCH sold and the USDC paid
                    bought = event == BOUGHT
                    trades.append((*where, bought, "0x" + keys[0][-40:],
                                   keys[1][2:] if bought and int(keys[1], 16) else None,
                                   *(n[:2] if bought else n[1::-1]), at[log["blockNumber"]]))
            with db.connect(path) as c:  # another process's Reader may have read it first
                c.executemany("insert into deposits values (?, ?, ?, ?, ?, ?) on conflict do"
                              " nothing", rows)
                c.executemany("insert into trades values (?, ?, ?, ?, ?, ?, ?, ?, ?) on conflict"
                              " do nothing", trades)
                c.execute("insert into chain_read values (?, ?) on conflict (contract) do update"
                          " set block = max(block, excluded.block)", (self.contract, end))
            self.deposits += tuple(ledger.Deposit(*r[3:]) for r in rows)
            self.read_to = end

    def reached(self):
        """The time of the block its deposits are read to: each deposit dated before it is read;
        -1 when none is read."""
        if self.read_to < max(self.start, 0):
            return -1
        return int(rpc(self.url, "eth_getBlockByNumber", hex(self.read_to), False)["timestamp"], 16)


def configured():
    """The Reader of the contract the environment names, VOUCH_CONTRACT on VOUCH_RPC from block
    VOUCH_START_BLOCK; None when it names none, so the ledger grants test VOUCH."""
    if not (contract := os.environ.get("VOUCH_CONTRACT", "").strip()):
        return None
    if not (url := os.environ.get("VOUCH_RPC", "").strip()):
        raise ValueError("VOUCH_CONTRACT names a contract: VOUCH_RPC names its chain's RPC")
    return Reader(url, contract, int(os.environ.get("VOUCH_START_BLOCK") or 0))


def leaf(address, total):
    """OpenZeppelin's StandardMerkleTree leaf of (address, uint256), as Vouch.sol's claim hashes
    it: keccak256(keccak256(abi.encode(address, total)))."""
    return keccak(keccak(encode(["address", "uint256"], [address, total])))


def pair(a, b):
    return keccak(a + b if a <= b else b + a)


def tree(owed):
    """The root of what each address is owed in all, and each address's proof: OpenZeppelin's
    StandardMerkleTree, as Satori's base_merkle.py builds it (its leaves sorted, placed at the
    tree's end in reverse, each node the hash of its children sorted). A zero root owes none."""
    leaves = sorted((leaf(a, n), a) for a, n in owed.items() if n)
    if not leaves:
        return bytes(32), {}
    nodes = [b""] * (len(leaves) - 1) + [h for h, _ in reversed(leaves)]
    for i in range(len(leaves) - 2, -1, -1):
        nodes[i] = pair(nodes[2 * i + 1], nodes[2 * i + 2])
    proofs = {}
    for k, (_, address) in enumerate(leaves):
        i, proofs[address] = len(nodes) - 1 - k, []
        while i > 0:
            proofs[address].append(nodes[i - 1 if i % 2 == 0 else i + 1])
            i = (i - 1) // 2
    return nodes[0], proofs


def totals(led):
    """What Vouch.sol's publish takes of a ledger: its root, then VOUCH owed out, minted and
    burned so far."""
    return tree(led.owed)[0], sum(led.owed.values()), led.minted, led.burned


def published(url, contract):
    """The root and totals Vouch.sol holds, in publish's order."""
    return (call(url, contract, "root()", returns=("bytes32",))[0],
            *(call(url, contract, f"{name}()")[0] for name in ("owed", "minted", "burned")))


def publish(url, contract, key, led):
    """The ledger's root and totals posted to Vouch.sol by key, the publisher's, when they differ
    from what it holds: the transaction's hash, None when they do not."""
    if (now := totals(led)) == published(url, contract):
        return None
    return send(url, key, contract, calldata(PUBLISH, *now))


def publish_day(reader, path, key, now=None):
    """The day's publish: the ledger of the store at path, at ledger.day_end(now), posted by key
    (Vouch's, the publisher) to the contract reader reads; the transaction's hash, None when it
    holds it already. Refused while the chain is read to before that end: a deposit not yet read
    would leave the ledger short, and a total the contract then holds might have to fall."""
    until = ledger.day_end(time.time() if now is None else now)
    params, on = reader.read(path)
    if (reached := reader.reached()) <= until:
        raise RuntimeError(f"{reader.contract}'s deposits are read to {reached}, not past the"
                           f" ledger's end {until}: not published")
    with db.connect(path) as c:
        led = ledger.state(c, nostr.pubkey(key), until, params, on)
    return publish(reader.url, reader.contract, key, led)


def as_published(url, contract, ledgers):
    """The first of the ledgers whose root and totals Vouch.sol holds; None when none is."""
    held = published(url, contract)
    return next((led for led in ledgers if totals(led) == held), None)
