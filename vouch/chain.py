"""Vouch.sol on its chain (ECONOMICS.md, "VOUCH") over Ethereum's JSON-RPC: what the ledger reads of
it (its supply, first day and Deposited logs), the root of what each address is owed in all, and
the ledger's totals and root published by Vouch's key. eth-abi encodes and eth-account signs, as
Satori's publisher builds its calldata by hand, so no web3."""
import json
import time
import urllib.request
from dataclasses import replace

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak

from vouch import ledger

DEPOSITED = "0x" + keccak(text="Deposited(bytes32,address,uint256)").hex()
PUBLISH = "publish(bytes32,uint256,uint256,uint256)"
WAIT_S = 60  # the most a transaction waits for its receipt


def rpc(url, method, *params):
    """One JSON-RPC call's result; its error raised, with a revert's data."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)})
    with urllib.request.urlopen(urllib.request.Request(
            url, body.encode(), {"Content-Type": "application/json"}), timeout=30) as r:
        out = json.load(r)
    if err := out.get("error"):
        raise RuntimeError(f"{method}: {err.get('message')} {err.get('data') or ''}".strip())
    return out["result"]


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
    waited on; a revert raised (by eth_estimateGas, with its error)."""
    me = Account.from_key(key).address
    tx = {"from": me, "to": to, "data": "0x" + data.hex()}
    gas = int(rpc(url, "eth_estimateGas", tx), 16)
    signed = Account.sign_transaction({
        "to": to, "data": data, "value": 0, "gas": gas * 6 // 5,
        "gasPrice": int(rpc(url, "eth_gasPrice"), 16),
        "nonce": int(rpc(url, "eth_getTransactionCount", me, "pending"), 16),
        "chainId": int(rpc(url, "eth_chainId"), 16)}, key)
    sent = rpc(url, "eth_sendRawTransaction", "0x" + bytes(signed.raw_transaction).hex())
    for _ in range(WAIT_S * 5):
        if receipt := rpc(url, "eth_getTransactionReceipt", sent):
            if int(receipt["status"], 16) != 1:
                raise RuntimeError(f"{sent} reverted")
            return sent
        time.sleep(0.2)
    raise TimeoutError(f"{sent} not mined in {WAIT_S} s")


def read(url, contract):
    """Vouch.sol as the ledger takes it: PARAMS with the contract's supply (emission, cap,
    reserve), and its chain's id, first day and every deposit so far."""
    emission, cap, reserve, first = (call(url, contract, f"{name}()")[0]
                                     for name in ("emission", "cap", "reserve", "firstDay"))
    params = replace(ledger.PARAMS, emission=emission, cap=cap, reserve=reserve)
    return params, ledger.Chain(int(rpc(url, "eth_chainId"), 16), first, deposits(url, contract))


def deposits(url, contract):
    """Each Deposited log of the contract, in the chain's order: its identity (the indexed
    bytes32, a Nostr key), amount and its block's time."""
    logs = rpc(url, "eth_getLogs", {"address": contract, "topics": [DEPOSITED],
                                    "fromBlock": "0x0", "toBlock": "latest"})
    at = {}
    for log in logs:
        if (b := log["blockNumber"]) not in at:
            at[b] = int(rpc(url, "eth_getBlockByNumber", b, False)["timestamp"], 16)
    return tuple(ledger.Deposit(log["topics"][1][2:], int(log["data"], 16), at[log["blockNumber"]])
                 for log in logs)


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
