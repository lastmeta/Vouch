"""Vouch.sol read and published (vouch/chain.py): the root of what each address is owed,
OpenZeppelin's StandardMerkleTree byte for byte, and the ledger on the chain proved against the
contract on a private anvil: deployed by its script, deposits credited from its logs, the ledger's
totals and root published by Vouch's key, and withdrawals claimed with their proofs."""
import os
import re
import socket
import subprocess
import time
from pathlib import Path

import pytest
from eth_account import Account
from eth_utils import keccak

from vouch import chain, ledger
from vouch.ledger import AWARD, BOUNTY, DAY, UNIT, WITHDRAW
from conftest import VOUCH, Who

FOUNDRY = Path.home() / ".foundry/bin"
CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
T = 1_700_006_400  # a UTC midnight: the contract's first day
D0, D1 = T // DAY, T + DAY

# @openzeppelin/merkle-tree's own root and proofs, as Satori's central/tests/test_base_merkle.py
# pins them
FOUR = {"0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf": 5000000000000000000,
        "0x2B5AD5c4795c026514f8317c7a215E218DcCD6cF": 20000000000000000000000,
        "0x6813Eb9362372EEF6200f3b1dbC3f819671cBA69": 1,
        "0x1efF47bc3a10a45D4B230B5d10E37751FE6AA718": 123456789012345678901234}
FOUR_ROOT = "98d2173aa733988a0553016d39806321c461803361b17a56aeb5ad3cf79b747b"
FOUR_PROOFS = {
    "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf": [
        "a7b7a51512b19220baef589379f52e7ca36cd691606c0bc26b35be10628f9718",
        "ca436b232485f53cb9fc5450c473e3dd446fc7015b0ac49bb6074d54837ce2da"],
    "0x2B5AD5c4795c026514f8317c7a215E218DcCD6cF": [
        "689d19e0f0d42b2836fd0eca2f8c201fd5c3849d97998e1472c5303a38e087c4",
        "64c6310fdf2f9c6c7a08e110d9d0330344ebb0113dd288b8bd2d0fa7c272bc6a"],
    "0x6813Eb9362372EEF6200f3b1dbC3f819671cBA69": [
        "2718ad2101712fb9a5b7aa5ecfef52ebc2baf32db2d52017eb1c19037c2d4514",
        "64c6310fdf2f9c6c7a08e110d9d0330344ebb0113dd288b8bd2d0fa7c272bc6a"],
    "0x1efF47bc3a10a45D4B230B5d10E37751FE6AA718": [
        "b3b2db2f9afdb756bb6f384dfaa4d8980af3430f6fa538b0c9ce792e9464cda9",
        "ca436b232485f53cb9fc5450c473e3dd446fc7015b0ac49bb6074d54837ce2da"]}
ONE_ROOT = "dc82580c9b9bea9b50d79989697995335e3479a6348f0c416a7c3874bfee4e0a"


def test_the_root_is_openzeppelins_standard_merkle_tree_and_each_proof_folds_to_it():
    root, proofs = chain.tree(FOUR)
    assert root.hex() == FOUR_ROOT
    assert {a: [p.hex() for p in ps] for a, ps in proofs.items()} == FOUR_PROOFS
    one = "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf"
    assert chain.tree({one: 7 * 10**18}) == (bytes.fromhex(ONE_ROOT), {one: []})
    assert chain.tree({}) == (bytes(32), {}) and chain.tree({one: 0}) == (bytes(32), {})
    for n in range(1, 8):  # every shape of tree, as the contract's MerkleProof folds a proof
        owed = {"0x" + keccak(bytes([k]))[:20].hex(): k + 1 for k in range(n)}
        root, proofs = chain.tree(owed)
        for address, total in owed.items():
            node = chain.leaf(address, total)
            for sibling in proofs[address]:
                node = chain.pair(node, sibling)
            assert node == root


def key(who):
    return "0x" + who.secret


def address(who):
    return Account.from_key(key(who)).address


@pytest.fixture
def anvil():
    """A private anvil on a free port from midnight T, stopped by its pid."""
    if not (FOUNDRY / "anvil").exists():
        pytest.skip("no anvil: Foundry is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([FOUNDRY / "anvil", "--port", str(port), "--timestamp", str(T), "-q"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                chain.rpc(url, "eth_chainId")
                break
            except OSError:
                time.sleep(0.1)
        yield url
    finally:
        p.terminate()
        p.wait()


def at(url, t):
    """The next block's time."""
    chain.rpc(url, "evm_setNextBlockTimestamp", t)


def deploy(url, by, **supply):
    """Vouch.sol deployed by contracts/script/Deploy.s.sol, its address."""
    env = {f"VOUCH_{k.upper()}": str(v) for k, v in supply.items()}
    out = subprocess.run(
        [FOUNDRY / "forge", "script", "script/Deploy.s.sol", "--rpc-url", url, "--broadcast",
         "--private-key", key(by)], cwd=CONTRACTS, capture_output=True, text=True, check=True,
        env={**os.environ, **env})
    return re.search(r"Vouch deployed at: (0x[0-9a-fA-F]{40})", out.stdout)[1]


def balance(url, contract, of):
    return chain.call(url, contract, "balanceOf(address)", of)[0]


def test_the_ledger_on_the_chain_credits_deposits_publishes_its_root_and_pays_claims(anvil, ann,
                                                                                    bob):
    url, depositor = anvil, Who("depositor")
    for who in (depositor, VOUCH):  # gas
        chain.rpc(url, "anvil_setBalance", address(who), hex(10**18))
    at(url, T + 1000)
    contract = deploy(url, depositor, emission=1000 * UNIT, cap=10**6 * UNIT,
                      reserve=1000 * UNIT, reserve_to=address(depositor),
                      publisher=address(VOUCH))
    for who, n, t in ((ann, 120, T + 2000), (bob, 5, T + 2001)):
        at(url, t)
        chain.send(url, key(depositor), contract, chain.calldata(
            "deposit(bytes32,uint256)", bytes.fromhex(who.pubkey), n * UNIT))
    params, on = chain.read(url, contract)
    assert (params.emission, params.cap, params.reserve) == (1000 * UNIT, 10**6 * UNIT, 1000 * UNIT)
    assert (on.id, on.first_day) == (31337, D0) and on.deposits == (
        ledger.Deposit(ann.pubkey, 120 * UNIT, T + 2000),
        ledger.Deposit(bob.pubkey, 5 * UNIT, T + 2001))

    v = bob.topic("fred", "US macro series", at=T + 3000)
    ask = ann.ask("which macro data?", T + 3010)
    b = ann.sign(BOUNTY, "", ledger.offering(ask, 100 * UNIT), T + 3020)
    events = [v, ask, b, ann.sign(AWARD, "", ledger.awarding(b, v, 100 * UNIT), T + 3030),
              bob.sign(WITHDRAW, "", ledger.withdrawing(on.id, address(bob), 100 * UNIT), D1 + 60),
              ann.sign(WITHDRAW, "", ledger.withdrawing(on.id, address(ann), 10 * UNIT), D1 + 70)]
    led = ledger.compute(events, [(ask["id"], v["id"])], VOUCH.pubkey, D1 + 3600, params, on)
    assert not led.refused and (led.minted, led.burned) == (5 * UNIT, 10 * UNIT)  # top-up, fee
    at(url, D1 + 7200)
    assert chain.publish(url, contract, key(VOUCH), led)
    assert chain.published(url, contract) == chain.totals(led)
    assert chain.publish(url, contract, key(VOUCH), led) is None  # nothing new

    _, proofs = chain.tree(led.owed)
    claim = "claim(address,uint256,bytes32[])"
    for who, n in ((bob, 100 * UNIT), (ann, 10 * UNIT)):  # anyone claims, paid to the address
        chain.send(url, key(depositor), contract,
                   chain.calldata(claim, address(who), n, proofs[address(who).lower()]))
        assert balance(url, contract, address(who)) == n
    assert balance(url, contract, contract) == 125 * UNIT + 5 * UNIT - 10 * UNIT - 110 * UNIT \
        == sum(led.balance.values())  # what the ledger holds, bob's 10, is in the bank
    with pytest.raises(RuntimeError, match=keccak(text="NothingToClaim()")[:4].hex()):
        chain.send(url, key(depositor), contract,
                   chain.calldata(claim, address(bob), 100 * UNIT, proofs[address(bob).lower()]))
