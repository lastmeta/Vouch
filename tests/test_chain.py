"""Vouch.sol read and published (vouch/chain.py): the root of what each address is owed,
OpenZeppelin's StandardMerkleTree byte for byte, and the ledger on the chain proved against the
contract on a private anvil: deployed by its script, deposits read from its logs in windows and
kept, the relay reading them, the ledger's totals and root published by Vouch's key, and
withdrawals claimed with their proofs."""
import json
import os
import re
import socket
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from eth_account import Account
from eth_utils import keccak

from vouch import admin, chain, cli, db, keys, ledger
from vouch import store as store_
from vouch.ledger import AWARD, BOUNTY, DAY, GRANT, UNIT, WITHDRAW
from conftest import VOUCH, Served, Who, stored

FOUNDRY = Path.home() / ".foundry/bin"
CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
T = 1_700_006_400  # a UTC midnight: the anvil's start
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


def deploy(url, by, **env):
    """Vouch.sol deployed by contracts/script/Deploy.s.sol, with a TestUSDC deployed first when
    no asset is named: its address."""
    env = {f"VOUCH_{k.upper()}": str(v) for k, v in env.items()}
    out = subprocess.run(
        [FOUNDRY / "forge", "script", "script/Deploy.s.sol", "--rpc-url", url, "--broadcast",
         "--private-key", key(by)], cwd=CONTRACTS, capture_output=True, text=True, check=True,
        env={**os.environ, **env})
    return re.search(r"Vouch deployed at: (0x[0-9a-fA-F]{40})", out.stdout)[1]


def buy(url, by, contract, usd=100, identity=bytes(32)):
    """by's wallet given usd of TestUSDC, which buys VOUCH for it (on a fresh contract $100 buys
    1,000 VOUCH), to the wallet, or into the bank for the identity."""
    asset = chain.call(url, contract, "asset()", returns=("address",))[0]
    chain.send(url, key(by), asset, chain.calldata("mint(address,uint256)", address(by),
                                                   usd * 10**6))
    chain.send(url, key(by), asset, chain.calldata("approve(address,uint256)", contract,
                                                   usd * 10**6))
    chain.send(url, key(by), contract, chain.calldata("buy(bytes32,uint256,uint256)", identity,
                                                      usd * 10**6, 0))


def balance(url, contract, of):
    return chain.call(url, contract, "balanceOf(address)", of)[0]


def store(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    return path


def put(url, by, contract, who, n):
    """VOUCH deposited by by for who's Nostr key."""
    chain.send(url, key(by), contract, chain.calldata(
        "deposit(bytes32,uint256)", bytes.fromhex(who.pubkey), n))


def head(url):
    return int(chain.rpc(url, "eth_blockNumber"), 16)


def test_a_send_waits_out_an_rpc_that_refuses_the_receipt_of_a_transaction_not_yet_mined(
        anvil, monkeypatch, ann, bob):
    """PublicNode's Base RPC answers a hash it does not hold, as a transaction still waiting for
    its block is, HTTP 403 "Archive requests require a personal token" where a node answers null
    (read 12-12): the send waits for its block all the same."""
    url, real, refused = anvil, chain.rpc, []
    chain.rpc(url, "anvil_setBalance", address(ann), hex(10**18))
    chain.rpc(url, "evm_setAutomine", False)
    chain.rpc(url, "evm_setIntervalMining", 1)  # a block each second, as Base's each 2

    def publicnode(at, method, *params):
        out = real(at, method, *params)
        if method == "eth_getTransactionReceipt" and out is None:
            refused.append(params[0])
            raise urllib.error.HTTPError(at, 403, "Forbidden", {}, None)
        return out
    monkeypatch.setattr(chain, "rpc", publicnode)
    sent = chain.send(url, key(ann), address(bob), b"")
    assert refused and set(refused) == {sent}
    assert int(real(url, "eth_getTransactionReceipt", sent)["status"], 16) == 1


def test_the_cli_reaches_base_by_publicnodes_rpc_unless_vouch_rpc_names_another(monkeypatch):
    """An agent off this box buys VOUCH on Base, claims and sells with no VOUCH_RPC: Base's is
    PublicNode's, which serves the Reader's eth_getLogs, where mainnet.base.org refuses it."""
    monkeypatch.delenv("VOUCH_RPC", raising=False)
    assert cli.rpc_of(8453) == "https://base-rpc.publicnode.com"
    with pytest.raises(cli.Error, match="name chain 10's RPC: VOUCH_RPC"):
        cli.rpc_of(10)
    monkeypatch.setenv("VOUCH_RPC", "http://127.0.0.1:8549")
    assert cli.rpc_of(8453) == "http://127.0.0.1:8549"


def test_deposits_are_read_from_the_start_block_in_windows_and_kept_so_a_read_takes_new_blocks(
        anvil, tmp_path, monkeypatch, ann, bob, carl):
    url, depositor, path = anvil, Who("depositor"), store(tmp_path)
    chain.rpc(url, "anvil_setBalance", address(depositor), hex(10**18))
    chain.rpc(url, "anvil_mine", hex(5))  # blocks before the deploy, never read
    contract = deploy(url, depositor, publisher=address(VOUCH))
    buy(url, depositor, contract)
    start = head(url)
    put(url, depositor, contract, ann, 1)
    chain.rpc(url, "anvil_mine", hex(4))
    put(url, depositor, contract, bob, 2)  # the head: within confirmations, not read yet
    ranges, rpc = [], chain.rpc

    def spy(at, method, *params):
        if method == "eth_getLogs":
            ranges.append((int(params[0]["fromBlock"], 16), int(params[0]["toBlock"], 16)))
        return rpc(at, method, *params)
    monkeypatch.setattr(chain, "rpc", spy)

    reader = chain.Reader(url, contract, start, confirmations=1, window=3, fresh_s=0)
    assert [d.identity for d in reader.read(path)[1].deposits] == [ann.pubkey]
    assert ranges == [(start, start + 2), (start + 3, start + 5)]
    rpc(url, "anvil_mine", hex(1))
    assert [d.identity for d in reader.read(path)[1].deposits] == [ann.pubkey, bob.pubkey]
    assert ranges[2:] == [(start + 6, start + 6)]

    restarted = chain.Reader(url, contract, start, confirmations=1, window=3, fresh_s=60)
    _, on = restarted.read(path)  # from the store: no block read twice
    assert ranges[3:] == [] and on == reader.read(path)[1]
    put(url, depositor, contract, carl, 3)
    rpc(url, "anvil_mine", hex(1))
    assert restarted.read(path)[1] == on and ranges[3:] == []  # within fresh_s: none read


def test_the_relay_reading_a_contract_refuses_a_grant_and_takes_a_withdraw_within_a_deposit(
        anvil, tmp_path, ann):
    url, depositor, now = anvil, Who("depositor"), int(time.time())
    chain.rpc(url, "anvil_setBalance", address(depositor), hex(10**18))
    at(url, now - 60)  # the relay's clock is this box's
    contract = deploy(url, depositor, publisher=address(VOUCH))
    buy(url, depositor, contract)
    start = head(url)
    at(url, now - 30)
    put(url, depositor, contract, ann, 50 * UNIT)
    vouch = Served(store(tmp_path), chain.Reader(url, contract, start, confirmations=0, fresh_s=0))
    try:
        ws = vouch.ws()
        assert ws.publish(ann.topic("fred", "US macro series", at=now))[2]
        said = ws.publish(VOUCH.sign(GRANT, "", ledger.granting(ann.pubkey, UNIT)))
        assert said[2] is False and "VOUCH comes in by deposit to Vouch.sol" in said[3]
        out = ann.sign(WITHDRAW, "", ledger.withdrawing(31337, address(ann), 20 * UNIT))
        assert ws.publish(out) == ["OK", out["id"], True, ""]
        said = ws.publish(ann.sign(WITHDRAW, "", ledger.withdrawing(31337, address(ann),
                                                                    31 * UNIT)))
        assert said[2] is False and "balance" in said[3]
        ws.close()

        def call(name, **args):
            with urllib.request.urlopen(urllib.request.Request(
                    f"{vouch.url}/api/{name}", json.dumps(args).encode(),
                    {"Content-Type": "application/json"})) as r:
                return json.load(r)
        assert call("balance", identity=ann.pubkey)["balance"] == 30
        for said in (call("balance", identity=ann.pubkey), call("day"), call("shares", topic="fred")):
            assert (said["test"], said["chain"], said["contract"]) == (False, 31337, contract.lower())
        with urllib.request.urlopen(urllib.request.Request(
                vouch.url + "/", headers={"accept": "application/nostr+json"})) as r:
            said = json.load(r)["description"]
        assert f"a public ledger of VOUCH, held by Vouch.sol at {contract.lower()}" in said
        assert "test VOUCH" not in said
    finally:
        vouch.stop()


def test_the_ledger_on_the_chain_credits_deposits_publishes_its_root_and_pays_claims(anvil, ann,
                                                                                    bob, tmp_path):
    url, depositor = anvil, Who("depositor")
    for who in (depositor, VOUCH):  # gas
        chain.rpc(url, "anvil_setBalance", address(who), hex(10**18))
    at(url, T + 1000)
    contract = deploy(url, depositor, publisher=address(VOUCH))
    buy(url, depositor, contract)
    for who, n, t in ((ann, 120, T + 2000), (bob, 5, T + 2001)):
        at(url, t)
        put(url, depositor, contract, who, n * UNIT)
    params, on = chain.Reader(url, contract, confirmations=0).read(store(tmp_path))
    assert params == ledger.PARAMS
    assert (on.id, on.contract) == (31337, contract.lower()) and on.deposits == (
        ledger.Deposit(ann.pubkey, 120 * UNIT, T + 2000),
        ledger.Deposit(bob.pubkey, 5 * UNIT, T + 2001))

    v = bob.topic("fred", "US macro series", at=T + 3000)
    ask = ann.ask("which macro data?", T + 3010)
    b = ann.sign(BOUNTY, "", ledger.offering(ask, 100 * UNIT), T + 3020)
    events = [v, ask, b, ann.sign(AWARD, "", ledger.awarding(b, v, 100 * UNIT), T + 3030),
              ann.sign(WITHDRAW, "", ledger.withdrawing(on.id, address(ann), 10 * UNIT), D1 + 70),
              bob.sign(WITHDRAW, "", ledger.withdrawing(on.id, address(bob), 100 * UNIT),
                       D1 + ledger.PAID_S)]  # bob's, of his pay: once he is paid
    led = ledger.state(stored(events, [(ask, v)]), VOUCH.pubkey, D1 + 3600, params, on)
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


def test_a_buy_with_an_identity_is_read_as_a_deposit_for_it(anvil, tmp_path, ann):
    url, buyer = anvil, Who("buyer")
    chain.rpc(url, "anvil_setBalance", address(buyer), hex(10**18))
    contract = deploy(url, buyer, publisher=address(VOUCH))
    start = head(url)
    buy(url, buyer, contract, 25, bytes.fromhex(ann.pubkey))  # $25 buys 500 VOUCH, to ann's bank
    _, on = chain.Reader(url, contract, start, confirmations=0).read(store(tmp_path))
    assert [(d.identity, d.n) for d in on.deposits] == [(ann.pubkey, 500 * UNIT)]
    assert balance(url, contract, address(buyer)) == 0
    assert balance(url, contract, contract) == 500 * UNIT


def test_buys_and_sales_are_read_in_the_deposits_windows_and_kept_a_store_before_reading_again(
        anvil, tmp_path, monkeypatch, ann):
    """Vouch.sol's Bought and Sold logs, which prime's page lists, read in the windows the deposits
    are read in, by no call of their own, and kept: a store that kept none reads each contract's
    logs again from its start, each deposit kept once."""
    url, buyer, path = anvil, Who("buyer"), store(tmp_path)
    chain.rpc(url, "anvil_setBalance", address(buyer), hex(10**18))
    contract = deploy(url, buyer, publisher=address(VOUCH))
    start = head(url)
    buy(url, buyer, contract, 25, bytes.fromhex(ann.pubkey))  # 500 VOUCH into ann's bank
    buy(url, buyer, contract, 75)  # the next 500, to the wallet
    chain.send(url, key(buyer), contract, chain.calldata("sell(uint256,uint256)", 500 * UNIT, 0))
    ranges, rpc = [], chain.rpc

    def spy(at, method, *params):
        if method == "eth_getLogs":
            ranges.append((int(params[0]["fromBlock"], 16), int(params[0]["toBlock"], 16)))
        return rpc(at, method, *params)
    monkeypatch.setattr(chain, "rpc", spy)

    def kept():
        with db.connect(path) as c:
            return [tuple(r) for r in c.execute(
                "select block, bought, address, identity, usdc, vouch, at from trades"
                " where contract = ? order by block, log", (contract.lower(),))]

    def made(block):
        return int(rpc(url, "eth_getBlockByNumber", hex(block), False)["timestamp"], 16)
    _, on = chain.Reader(url, contract, start, confirmations=0, window=3, fresh_s=0).read(path)
    assert ranges == [(start, start + 2), (start + 3, start + 5), (start + 6, start + 7)]
    who = address(buyer).lower()
    assert [row[1:6] for row in kept()] == [(1, who, ann.pubkey, 25 * 10**6, 500 * UNIT),
                                            (1, who, None, 75 * 10**6, 500 * UNIT),
                                            (0, who, None, 75 * 10**6, 500 * UNIT)]
    assert [row[6] for row in kept()] == [made(row[0]) for row in kept()]
    assert [(d.identity, d.n) for d in on.deposits] == [(ann.pubkey, 500 * UNIT)]

    trades = kept()
    with db.connect(path) as c:  # a store from before trades were kept
        c.execute("drop table trades")
    db.init(path)
    _, again = chain.Reader(url, contract, start, confirmations=0, window=3, fresh_s=0).read(path)
    assert ranges[3:] == ranges[:3] and kept() == trades and again == on
    with db.connect(path) as c:
        assert c.execute("select count(*) from deposits").fetchone()[0] == 1
    db.init(path)  # a store that keeps them is read on from where it is
    chain.Reader(url, contract, start, confirmations=0, window=3, fresh_s=0).read(path)
    assert ranges[6:] == []


def test_two_readers_of_one_store_each_read_every_deposit_once(anvil, tmp_path, ann, bob):
    """The relay's Reader and the publisher's, two processes on one store: what one read ahead
    the other reads again without a clash, and the store keeps each deposit once and the furthest
    block read."""
    url, depositor, path = anvil, Who("depositor"), store(tmp_path)
    chain.rpc(url, "anvil_setBalance", address(depositor), hex(10**18))
    contract = deploy(url, depositor, publisher=address(VOUCH))
    buy(url, depositor, contract)
    start = head(url)
    put(url, depositor, contract, ann, 1)
    relays = chain.Reader(url, contract, start, confirmations=0, fresh_s=0)
    assert [d.identity for d in relays.read(path)[1].deposits] == [ann.pubkey]
    put(url, depositor, contract, bob, 2)
    publishers = chain.Reader(url, contract, start, confirmations=0, fresh_s=0)
    assert [d.identity for d in publishers.read(path)[1].deposits] == [ann.pubkey, bob.pubkey]
    assert relays.read(path)[1] == publishers.read(path)[1]  # bob's block read again, no clash
    with db.connect(path) as c:
        assert c.execute("select count(*) from deposits").fetchone()[0] == 2
        assert c.execute("select block from chain_read").fetchone()[0] == head(url)


def test_a_reader_takes_the_deposits_kept_to_the_block_the_store_says_is_read(tmp_path, ann, bob):
    """Another process's window committed as a Reader starts: the Reader takes the block read to
    first and the deposits to it alone, so a deposit kept past it is read again, never skipped."""
    path, contract = store(tmp_path), "0x" + "11" * 20
    with db.connect(path) as c:  # read to 10 by the relay; 15's committed by the publisher next
        c.execute("insert into chain_read values (?, 10)", (contract,))
        c.executemany("insert into deposits values (?, ?, 0, ?, ?, ?)",
                      [(contract, 5, ann.pubkey, 7, 100), (contract, 15, bob.pubkey, 9, 200)])
    reader = chain.Reader("http://unused", contract)
    reader._kept(path)
    assert (reader.read_to, reader.deposits) == (10, (ledger.Deposit(ann.pubkey, 7, 100),))



def test_a_reader_whose_first_store_read_failed_reads_it_again_on_the_next(tmp_path, monkeypatch):
    """A Reader kept its chain's id before it read the block the store says is read to, so a
    store busy at its first read left it an id and no block: each read after compared None with
    the head, a TypeError no read catches, till the relay restarted. Its id is kept now once
    the store is read, so the next read reads it again."""
    path, contract = store(tmp_path), "0x" + "11" * 20
    monkeypatch.setattr(chain, "rpc", lambda url, method, *params: {
        "eth_chainId": hex(chain.LOCAL), "eth_blockNumber": hex(3), "eth_getLogs": []}[method])
    kept = chain.Reader._kept

    def busy(self, path):
        monkeypatch.setattr(chain.Reader, "_kept", kept)
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(chain.Reader, "_kept", busy)
    reader = chain.Reader("http://unused", contract, fresh_s=0)
    with pytest.raises(sqlite3.OperationalError):
        reader.read(path)
    assert reader.read(path)[1] == ledger.Chain(chain.LOCAL, contract, ())
    assert reader.read_to == 3

def reply(who, ask, text, t):
    return who.sign(1, text, [["e", ask["id"], "", "root", ask["pubkey"]], ["t", "vouch"]], t)


@pytest.fixture
def history(anvil, tmp_path, ann, bob):
    """The ledger a day's publish takes, kept in a store: Vouch.sol deployed the day before the
    last day that ended 15 minutes ago (E, ledger.day_end), ann's 120 VOUCH deposited, her bounty
    of 100 awarded that day to bob's reply (105 with its top-up, its fee of 10 burned), then on
    E's day bob withdraws 100 to his address, once he is paid, and ann 10 to hers; the chain read
    to the day before E's."""
    url, depositor, now = anvil, Who("depositor"), int(time.time())
    end = ledger.day_end(now)
    day = (ledger.day_of(end) - 1) * DAY
    for who in (depositor, VOUCH, ann, bob, Who("carl")):  # gas
        chain.rpc(url, "anvil_setBalance", address(who), hex(10**18))
    at(url, day + 100)
    contract = deploy(url, depositor, publisher=address(VOUCH))
    buy(url, depositor, contract)
    start = head(url)
    at(url, day + 200)
    put(url, depositor, contract, ann, 120 * UNIT)
    ask = ann.ask("which macro data?", day + 300)
    answer = reply(bob, ask, "FRED's", day + 310)
    b = ann.sign(BOUNTY, "", ledger.offering(ask, 100 * UNIT), day + 320)
    events = [ask, answer, b,
              ann.sign(AWARD, "", ledger.awarding(b, answer, 100 * UNIT), day + 330),
              bob.sign(WITHDRAW, "", ledger.withdrawing(31337, address(bob), 100 * UNIT),
                       day + DAY + ledger.PAID_S),
              ann.sign(WITHDRAW, "", ledger.withdrawing(31337, address(ann), 10 * UNIT),
                       day + DAY + 70)]
    path = store(tmp_path)
    with db.connect(path) as c:
        for e in events:
            assert store_.accept(c, e)[0]
    return url, contract, path, start, end, now


def test_a_days_publish_posts_the_ledger_at_the_end_of_the_last_day_15_minutes_gone(history, ann,
                                                                                    bob):
    url, contract, path, start, end, now = history
    reader = chain.Reader(url, contract, start, confirmations=0, fresh_s=0)
    with pytest.raises(RuntimeError, match="not published"):  # a deposit may not be read yet
        chain.publish_day(reader, path, key(VOUCH), now)
    at(url, end + 1)  # a block past E: every deposit up to E read
    chain.rpc(url, "anvil_mine", hex(1))
    assert chain.publish_day(reader, path, key(VOUCH), now)
    params, on = reader.read(path)
    with db.connect(path) as c:
        led = ledger.state(c, VOUCH.pubkey, end, params, on)
    assert not led.refused and dict(led.owed) == {address(bob).lower(): 100 * UNIT,
                                                  address(ann).lower(): 10 * UNIT}
    assert (led.minted, led.burned) == (5 * UNIT, 10 * UNIT)
    assert chain.published(url, contract) == chain.totals(led)
    assert chain.publish_day(reader, path, key(VOUCH), now) is None  # it holds it already
    with db.connect(path) as c:  # a day on, bob's withdraw after E not yet published
        assert store_.accept(c, bob.sign(WITHDRAW, "", ledger.withdrawing(
            31337, address(bob), 5 * UNIT), end + 100))[0]
        before, later = (ledger.state(c, VOUCH.pubkey, until, params, on)
                         for until in (end - DAY, end + DAY))
    assert later.owed != led.owed != before.owed
    for held in ((led, before), (later, led)):  # found from the root
        assert chain.as_published(url, contract, held) is led
    assert chain.as_published(url, contract, (later, before)) is None


def test_an_owed_call_answers_from_the_ledgers_the_relay_holds_and_computes_none(
        history, monkeypatch, ann, bob):
    """The relay holds the ledger at the last day fixed and the one at the day before's end
    (Relay.carried), which the root Vouch.sol holds is of, published each day at 00:16 UTC: an
    owed call answers from the one whose root and totals the contract holds as from the ledger
    of the first event, and computes none. A root of neither, the contract's own before its
    first publish here, is not published since."""
    url, contract, path, start, end, now = history
    at(url, end + 1)
    chain.rpc(url, "anvil_mine", hex(1))
    reader = chain.Reader(url, contract, start, confirmations=0, fresh_s=0)
    params, on = reader.read(path)
    with db.connect(path) as c:
        before, last = (ledger.state(c, VOUCH.pubkey, until, params, on)
                        for until in (end - DAY, end))
    vouch = Served(path, reader)
    computed, compute = [], ledger.compute
    monkeypatch.setattr(ledger, "compute", lambda *a, **k: computed.append(1) or compute(*a, **k))

    def owed(who):  # the relay's answer, no ledger computed for it
        del computed[:]
        try:
            said = cli.post(vouch.url, "owed", {"address": address(who)})
        except cli.Error as e:
            said = str(e)
        assert not computed
        return said

    def answer(led, who):
        a, root = address(who).lower(), chain.tree(led.owed)
        return {"address": a, "chain": 31337, "contract": contract.lower(),
                "as_of": ledger.date(ledger.day_of(led.until)),
                "owed": ledger.as_vouch(led.owed.get(a, 0)), "claimed": 0,
                "claim": {"account": a, "total": led.owed.get(a, 0),
                          "proof": ["0x" + p.hex() for p in root[1].get(a, [])]}}
    try:
        assert owed(bob) == ("the root Vouch.sol holds is the ledger at neither the last day's"
                             " end nor the day before's: not published since")
        assert chain.publish(url, contract, key(VOUCH), before)
        assert [owed(who) for who in (ann, bob)] == [answer(before, who) for who in (ann, bob)]
        assert chain.publish_day(reader, path, key(VOUCH), now)
        assert [owed(who) for who in (ann, bob)] == [answer(last, who) for who in (ann, bob)]
        assert owed(bob)["owed"] == 100
    finally:
        vouch.stop()


def test_the_publish_job_publishes_where_a_contract_is_named_and_says_what_it_did(
        history, keyfile, monkeypatch, capsys):
    """python -m vouch.admin publish, as services.sh's vouch-publish runs it each day."""
    url, contract, path, start, end, now = history
    monkeypatch.setenv("VOUCH_DB", str(path))
    for var in ("VOUCH_CONTRACT", "VOUCH_RPC", "VOUCH_START_BLOCK"):
        monkeypatch.delenv(var, raising=False)

    def publish():
        code = admin.main(["publish"])
        out, err = capsys.readouterr()
        return code, (out or err).strip()
    assert publish() == (1, "No contract named: VOUCH_CONTRACT, on VOUCH_RPC")
    monkeypatch.setenv("VOUCH_CONTRACT", contract)
    monkeypatch.setenv("VOUCH_RPC", url)
    monkeypatch.setenv("VOUCH_START_BLOCK", str(start))
    assert publish() == (1, keys.NO_VOUCH)
    keyfile.write_text(f"VOUCH_KEY_VOUCH=0x{VOUCH.secret}\n")
    code, said = publish()
    assert code == 1 and said.startswith("Not published: ") and "not past" in said
    at(url, end + 1)
    chain.rpc(url, "anvil_mine", hex(1))  # anvil is chain.LOCAL: read to its head
    day = ledger.date(ledger.day_of(end))
    code, said = publish()
    assert code == 0 and re.fullmatch(f"Published the ledger at {day}'s end: 0x[0-9a-f]{{64}}",
                                      said)
    assert publish() == (0, f"Vouch.sol holds the ledger at {day}'s end already")


def test_the_check_names_a_root_on_chain_that_is_not_the_last_days_ledger(history, monkeypatch):
    """admin check asks the relay's owed call, so it reads the contract the relay reads: a root of
    the day before the last day's end is a problem once the day's publish has had its time."""
    url, contract, path, start, end, now = history
    at(url, end + 1)
    chain.rpc(url, "anvil_mine", hex(1))
    reader = chain.Reader(url, contract, start, confirmations=0, fresh_s=0)
    params, on = reader.read(path)
    with db.connect(path) as c:  # the ledger at the end of the day before E's
        assert chain.publish(url, contract, key(VOUCH), ledger.state(c, VOUCH.pubkey, end - DAY,
                                                                     params, on))
    vouch = Served(path, reader)
    monkeypatch.setenv("VOUCH_PORT", str(vouch.port))
    try:
        day, before = ledger.date(ledger.day_of(end)), ledger.date(ledger.day_of(end) - 1)
        stale = f"Vouch.sol holds the ledger at {before}'s end, not {day}'s: not published since"
        assert admin.unpublished(end + 1 + 16 * 60) is None  # 00:16 UTC: its publish is running
        late = end + 1 + admin.PUBLISHED_S
        admin.backup(path, now=late)
        assert admin.check(path, now=late) == [stale]
        assert chain.publish_day(reader, path, key(VOUCH), now)
        assert admin.check(path, now=late) == []
    finally:
        vouch.stop()


@pytest.fixture
def cli_on(history, keyfile, monkeypatch, capsys, ann, bob):
    """Vouch served, reading the contract, its day published; the CLI at it, ann's, bob's and
    carl's keys in the key file, the chain's RPC named."""
    url, contract, path, start, end, now = history
    keyfile.write_text("".join(f"VOUCH_KEY_{w.name.upper()}=0x{w.secret}\n"
                               for w in (ann, bob, Who("carl"))))
    at(url, end + 1)
    chain.rpc(url, "anvil_mine", hex(1))
    reader = chain.Reader(url, contract, start, confirmations=0, fresh_s=0)
    assert chain.publish_day(reader, path, key(VOUCH), now)
    vouch = Served(path, reader)
    monkeypatch.setenv("VOUCH_URL", vouch.url)
    monkeypatch.setenv("VOUCH_RPC", url)

    def run(*argv):
        code = cli.main(list(argv))
        out, err = capsys.readouterr()
        return (code, json.loads(out)) if code == 0 else (code, err.strip())
    yield run, url, contract, vouch
    vouch.stop()


def test_anyone_claims_for_an_address_what_the_published_root_owes_it(cli_on, ann, bob):
    run, url, contract, vouch = cli_on
    code, owed = run("--as", "carl", "owed", address(bob))
    assert code == 0, owed
    assert owed["chain"] == 31337 and owed["contract"] == contract.lower()
    assert (owed["owed"], owed["claimed"]) == (100, 0)
    code, paid = run("--as", "carl", "claim", address(bob))  # carl pays the gas, bob is paid
    assert code == 0 and paid["paid"] == 100 and balance(url, contract, address(bob)) == 100 * UNIT
    assert run("--as", "carl", "claim", address(bob)) == (
        1, f"nothing to claim for {address(bob).lower()}: 100.0 VOUCH owed, all claimed")
    code, paid = run("--as", "ann", "claim")  # her own address
    assert code == 0 and paid["paid"] == 10 and balance(url, contract, address(ann)) == 10 * UNIT


def test_withdraw_and_deposit_move_vouch_between_the_ledger_and_an_address(cli_on, ann, bob):
    run, url, contract, vouch = cli_on
    code, out = run("--as", "bob", "withdraw", "5")  # all he has left, to his own address
    assert code == 0 and out["balance"]["balance"] == 0
    code, owed = run("owed", address(bob))
    assert owed["owed"] == 100  # the next day's root owes his 5
    assert run("--as", "bob", "withdraw", "1")[0] == 1

    assert run("--as", "ann", "claim")[0] == 0  # her 10 VOUCH, to her address
    code, put = run("--as", "ann", "deposit", "3")  # back into the ledger
    assert code == 0 and put["deposited"] == 3 and put["identity"] == ann.pubkey
    assert balance(url, contract, address(ann)) == 7 * UNIT
    chain.rpc(url, "anvil_mine", hex(1))
    code, held = run("balance", ann.pubkey)
    assert held["balance"] == 120 - 110 - 10 + 3 and held["chain"] == 31337
    assert held["test"] is False


def test_buy_vouch_deposits_what_usdc_buys_and_sell_vouch_sells_an_addresss_back(cli_on, ann):
    run, url, contract, vouch = cli_on
    asset = chain.call(url, contract, "asset()", returns=("address",))[0]
    usdc = lambda: chain.call(url, asset, "balanceOf(address)", address(ann))[0]  # noqa: E731
    chain.send(url, key(ann), asset, chain.calldata("mint(address,uint256)", address(ann),
                                                    50 * 10**6))
    held = run("balance", ann.pubkey)[1]["balance"]
    supply = chain.call(url, contract, "totalSupply()")[0]  # 995 VOUCH: 1,000 bought, 5 minted
    # and 10 burned by the day's publish; R $100
    code, bought = run("--as", "ann", "buy-vouch", "30")
    assert code == 0, bought
    assert bought["identity"] == ann.pubkey and bought["spent"] == 30
    assert bought["deposited"] == pytest.approx(supply / UNIT * ((100 + 30) / 100) ** 0.5
                                                - supply / UNIT, abs=1e-5)  # S·√((R+spent)/R)
    assert usdc() == 20 * 10**6
    chain.rpc(url, "anvil_mine", hex(1))
    assert run("balance", ann.pubkey)[1]["balance"] == pytest.approx(held + bought["deposited"])

    assert run("--as", "ann", "claim")[0] == 0  # her 10 VOUCH, to her address
    quote = chain.call(url, contract, "quoteSell(uint256)", 4 * UNIT)[0]
    code, sold = run("--as", "ann", "sell-vouch", "4")
    assert code == 0, sold
    assert (sold["address"], sold["sold"], sold["paid"]) == (address(ann), 4, quote / 10**6)
    assert usdc() == 20 * 10**6 + quote and balance(url, contract, address(ann)) == 6 * UNIT

    assert run("--as", "ann", "sell-vouch", "7") == (
        1, f"{address(ann)} holds 6.0 VOUCH, not 7: withdraw and claim the ledger's first")
    assert run("--as", "ann", "buy-vouch", "21") == (
        1, f"{address(ann)} holds {(20 * 10**6 + quote) / 10**6} USDC, not 21")


def test_a_payment_on_a_private_anvil_proves_a_use_report_by_a_token_transfer_or_a_call(
        anvil, tmp_path, ann, bob, carl, dave):
    """A report's transaction proved against a real chain: VOUCH (an ERC-20) moved from the
    reporter's own key to the address the builder's version names, as the Transfer log in its
    receipt; a plain call to that address; and what does not prove: a transfer from another, to
    another, and a call that reverted. Then the relay reads it end to end: the report kept,
    proven, and counted in an answer."""
    import asyncio

    from vouch import kb, relay, used
    url = anvil  # ann: the topic's builder; bob, carl: users
    for who in (ann, bob, carl, dave):
        chain.rpc(url, "anvil_setBalance", address(who), hex(10**18))
    contract = deploy(url, dave, publisher=address(VOUCH))
    for who in (bob, carl):
        buy(url, who, contract)
    me = chain.rpc(url, "eth_chainId")
    token = contract.lower()  # VOUCH, an ERC-20, is the token the builder's address names
    paid = {address(ann).lower(): (ann.pubkey, {token})}
    coin, vouch = used.asset(int(me, 16)), used.asset(int(me, 16), token)
    transfer = lambda by, to: chain.send(url, key(by), contract, chain.calldata(
        "transfer(address,uint256)", to, 5 * 10**6))
    proving = {
        "a transfer of the reporter's own": (transfer(bob, address(ann)), (ann.pubkey, (vouch, 5 * 10**6))),
        "a call": (chain.send(url, key(bob), address(ann), b""), (ann.pubkey, (None, 0))),
        "a transfer to another": (transfer(bob, address(dave)), None),
        "a transfer by another": (transfer(carl, address(ann)), None)}
    for name, (hash, builder_) in proving.items():
        assert used.prove(url, int(me, 16), hash, bob.pubkey, paid) == builder_, name
    signed = Account.sign_transaction({  # a gas limit given, so it is sent and mined to revert
        "to": contract, "value": 0, "gas": 100_000, "gasPrice": int(chain.rpc(
            url, "eth_gasPrice"), 16), "nonce": int(chain.rpc(
                url, "eth_getTransactionCount", address(bob), "pending"), 16),
        "chainId": int(me, 16), "data": chain.calldata(
            "transfer(address,uint256)", address(ann), 10**30)}, key(bob))  # more than it holds
    reverted = chain.rpc(url, "eth_sendRawTransaction", "0x" + bytes(signed.raw_transaction).hex())
    assert used.prove(url, int(me, 16), reverted, bob.pubkey, paid) is None
    path = tmp_path / "events.db"
    served = relay.Relay(path, VOUCH.secret, check=lambda d, p: True,
                         rpcs=lambda: {int(me, 16): url})
    now = int(time.time())
    page = ann.topic("sec-edgar", "SEC EDGAR: https://www.sec.gov/edgar", title="SEC EDGAR",
                     summary="US filings", at=now - 20, more=[
                         ["i", f"ethereum:{int(me, 16)}:address:{address(ann).lower()}",
                         f"ethereum:{int(me, 16)}:address:{token}"]])
    name = ann.sign(0, json.dumps({"nip05": "_@sec.gov"}), [], now - 21)
    mine = bob.sign(1111, "searched filings by company", [
        ["A", f"30818:{ann.pubkey}:sec-edgar"], ["p", ann.pubkey], ["t", "used"],
        ["i", f"ethereum:{int(me, 16)}:tx:{proving['a transfer of the reporter\'s own'][0]}"]],
        now - 10)
    for e in (name, page, mine):
        assert asyncio.run(served.publish(e)) == (True, "")
    while served._check(now) == 0:
        pass
    assert served._prove(now) == 0
    ask = carl.ask("SEC EDGAR filings", now - 1)
    assert asyncio.run(served.publish(ask)) == (True, "")
    with db.connect(path) as c:
        got = kb.answer_of(c, ask["id"])
    assert ("\n1 identity reports using it, 1 with a payment proven, 0 of the paid proved use of"
            " another builder's product too\nnostr:") in got["answer"]["content"]
