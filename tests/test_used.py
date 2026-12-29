"""Use reports (vouch/used.py, OVERVIEW.md, "Use reports"): a comment tagged used, its payment
proved on its chain against the addresses the topic's builder names, off the write path, and the
counts an answer and a topic's read say. A chain is a stub JSON-RPC node of the test's own here;
tests/test_chain.py proves it against a private anvil."""
import asyncio
import http.server
import json
import threading
import time

import pytest
from eth_account import Account
from starlette.testclient import TestClient

from conftest import VOUCH, Who
from vouch import db, gather, kb, ledger, nostr, relay, server, store, used, weight

EDGAR = "SEC EDGAR's filings: <https://www.sec.gov/search-filings> and https://efts.sec.gov/x."
CHAIN = 31337
TRANSFER = used.TRANSFER
TOKEN = "0x" + "ee" * 20  # the token ann names as paying her
COIN = used.asset(CHAIN)
USDC = used.asset(CHAIN, TOKEN)


def eth(who):
    """The address of a scripted identity's key, as its payment is from."""
    return Account.from_key("0x" + who.secret).address.lower()


def pad(address):
    return "0x" + address[2:].rjust(64, "0")


class Node:
    """A JSON-RPC node, served on a free port of 127.0.0.1: the transactions and receipts it
    holds, what it answers when it fails (`fail` answers with HTTP 500, then goes on; `raw` a
    body in place of JSON; `wait` seconds before it answers), and each method asked."""
    def __init__(self, chain=CHAIN):
        self.chain, self.head, self.txs, self.asked = chain, 100, {}, []
        self.fail, self.raw, self.wait = 0, None, 0
        node = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                node.asked.append(call["method"])
                time.sleep(node.wait)
                status, body = 200, node.answer(call)
                if node.fail:
                    node.fail, status, body = node.fail - 1, 500, b"{}"
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def answer(self, call):
        if self.raw is not None:
            return self.raw
        method, params = call["method"], call["params"]
        held = self.txs.get(params[0] if params and isinstance(params[0], str) else None) or {}
        result = {"eth_chainId": lambda: hex(self.chain), "eth_blockNumber": lambda: hex(self.head),
                  "eth_getTransactionByHash": lambda: held.get("tx"),
                  "eth_getTransactionReceipt": lambda: held.get("receipt")}[method]()
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()

    def mine(self, hash, sender, to, status=1, block=90, logs=(), value=1):
        """A transaction from sender to `to` (an address, lowercase) of a value, in a block, its
        receipt's logs given."""
        self.txs[hash] = {
            "tx": {"hash": hash, "from": sender, "to": to, "value": hex(value)},
            "receipt": {"status": hex(status), "blockNumber": hex(block), "logs": list(logs)}}
        return hash

    def token(self, hash, sender, payer, payee, topics=3, token=TOKEN, amount=5):
        """A transaction by `sender` to a token whose Transfer log moves an amount from payer to
        payee."""
        return self.mine(hash, sender, token, value=0,
                         logs=[self.log(token, payer, payee, amount, topics)])

    def log(self, token, payer, payee, amount, topics=3):
        return {"address": token, "topics": [TRANSFER, pad(payer), pad(payee),
                                             *["0x" + "00" * 32] * (topics - 3)],
                "data": "0x" + f"{amount:x}".rjust(64, "0")}

    def stop(self):
        self.httpd.shutdown()


@pytest.fixture
def node():
    n = Node()
    yield n
    n.stop()


def tx(n):
    """A transaction's hash, the nth."""
    return "0x" + f"{n:x}".rjust(64, "0")


def profile(who, domain, at):
    return who.sign(0, json.dumps({"name": who.name, "nip05": f"_@{domain}"}), [["t", "vouch"]], at)


def report(who, version, text="searched filings by company, in under a second", hash=None,
           chain=CHAIN, at=None, more=()):
    """A use report on a version's topic: a NIP-22 comment, as the CLI's used signs one."""
    where, by, kind = nostr.address(version), version["pubkey"], "30818"
    tags = [["A", where], ["K", kind], ["P", by], ["a", where], ["e", version["id"], "", by],
            ["k", kind], ["p", by], ["t", "vouch"], ["t", "used"],
            *([["i", f"ethereum:{chain}:tx:{hash}"]] if hash else []), *more]
    return who.sign(1111, text, tags, at)


def pay(who, token=TOKEN):
    return ["i", f"ethereum:{CHAIN}:address:{eth(who)}", *([f"ethereum:{CHAIN}:address:{token}"]
                                                             if token else [])]


class World:
    """A relay on a stub chain: ann a builder of sec-edgar paid at her own address, its profile
    named and asked, every domain taken as proving its key."""
    def __init__(self, tmp_path, node, ann, now=None, rpcs=True, **how):
        self.now = now or int(time.time())
        self.node = node
        self.relay = relay.Relay(tmp_path / "events.db", VOUCH.secret, check=lambda d, p: True,
                                 rpcs=(lambda: {CHAIN: node.url}) if rpcs else None, **how)
        self.edgar = ann.topic("sec-edgar", EDGAR, title="SEC EDGAR", summary="US filings",
                               at=self.now - 20, more=[pay(ann)])
        self.put(profile(ann, "sec.gov", self.now - 21), self.edgar)
        while self.relay._check(self.now) == 0:
            pass

    def put(self, *events):
        for e in events:
            assert asyncio.run(self.relay.publish(e)) == (True, ""), e

    def prove(self, n=1):
        """n reports proved, one at a time."""
        for _ in range(n):
            assert self.relay._prove(self.now) == 0

    def rows(self, *columns):
        with db.connect(self.relay.path) as c:
            return [tuple(r) for r in c.execute(
                f"select {', '.join(columns)} from used order by rowid")]

    def counts(self, topic="sec-edgar"):
        with db.connect(self.relay.path) as c:
            return used.counts(c, topic)


def test_a_report_is_a_comment_tagged_used_and_names_a_transaction_by_nips_73_form(ann, bob):
    """Its i tag is NIP-73's Ethereum transaction: the chain's id and the hash, lowercase; the
    first that is so counts, and any other one is no transaction (a claim of use, still)."""
    edgar = ann.topic("sec-edgar", EDGAR)
    t = tx(0xabc7)
    assert used.parse(report(bob, edgar, hash=t)) == (CHAIN, t)
    assert used.parse(report(bob, edgar)) == (None, None)
    assert used.parse(report(bob, edgar, hash=t.upper().replace("0X", "0x"))) == (None, None)
    assert used.parse(report(bob, edgar, hash=t[:-1])) == (None, None)
    assert used.parse(report(bob, edgar, more=[["i", "https://sec.gov"],
                                                ["i", f"ethereum:1:tx:{t}"]])) == (1, t)
    assert used.parse(report(bob, edgar, hash=t, more=[["i", f"ethereum:1:tx:{tx(8)}"]])) \
        == (CHAIN, t)
    assert used.parse(report(bob, edgar, chain="9" * 40, hash=t)) == (None, None)
    plain = bob.sign(1111, "good", [["A", nostr.address(edgar)], ["t", "vouch"]])
    assert used.parse(plain) is None  # no used tag: a comment
    assert used.parse(bob.sign(1, "used", [["t", "used"]])) is None  # not a comment


def test_a_review_holds_a_rating_its_need_and_its_cost_each_well_formed_or_is_refused(c, ann, bob):
    """A review's fields beside its words (OVERVIEW.md, "A use report"): its rating, 0 to 1; the
    need it was used for, a NIP-32 label in Vouch's namespace, named as a topic is; its cost,
    NIP-99's price shape. Kept for good and summed as written, one malformed, or two of one, is
    refused; a comment that holds none is kept as before."""
    edgar = ann.topic("sec-edgar", EDGAR)
    assert store.accept(c, edgar)[0]
    need = ["l", "file-search", used.FOR]
    good = [["rating", "0.85"], ["L", used.FOR], need, ["cost", "0.03", "USD"]]
    assert store.accept(c, report(bob, edgar, more=good)) == (True, "", True)
    for fine in ([["rating", "1"]], [["rating", "0"], ["cost", "0", "sats", "month"]],
                 [["l", "File Search", "other.namespace"]], []):
        assert used.problem(report(bob, edgar, more=fine)) is None, fine
    for wrong, why in (([["rating", "1.1"]], "a rating is a decimal from 0 to 1"),
                       ([["rating", "4/5"]], "a rating"), ([["rating", ".5"]], "a rating"),
                       ([["rating"]], "a rating"),
                       ([["l", "File Search", used.FOR]], "a need is named as a topic is"),
                       ([["l", "", used.FOR]], "a need"),
                       ([["l", "x" * 256, used.FOR]], "a need"),
                       ([["cost", "0.03"]], "a cost is an amount and its currency"),
                       ([["cost", "-1", "USD"]], "a cost"), ([["cost", "$0.03", "USD"]], "a cost"),
                       ([["rating", "1"], ["rating", "0"]], "one rating, one need and one cost"),
                       ([need, need], "one rating")):
        e = report(bob, edgar, more=wrong)
        ok, said, kept = store.accept(c, e)
        assert not ok and said.startswith("invalid: ") and why in said and not kept, wrong
    assert used.problem(bob.sign(1, "good", [["rating", "5"]])) is None  # a note is no review


def review(who, root, rating, to=None, at=None, text="padded", need="pad"):
    """A review of a thing (I and K its root) or of a topic's version (A, K and P), as the CLI's
    used signs one: rated, for a need; replying to another review (to: e, k 1111 and p, NIP-22's
    parent) when it ran that one again."""
    if "pubkey" in root:
        where = nostr.address(root)
        tags = [["A", where], ["K", "30818"], ["P", root["pubkey"]]]
    else:
        tags = [["I", root["id"]], ["K", "pkg"]]
    tags += [["e", to["id"], "", to["pubkey"]], ["k", "1111"], ["p", to["pubkey"]]] if to else []
    more = [["rating", rating]] if rating is not None else []
    return who.sign(1111, text, [*tags, ["t", "used"], *more, ["L", used.FOR],
                                 ["l", need, used.FOR]], at)


def test_a_review_run_again_replies_to_it_and_holds_when_both_ratings_say_the_same_of_the_job(
        c, ann, bob, carl, dave, erin):
    """A review that ran another's again is its reply (NIP-22: e its id, k 1111, p its author) on
    the same root, rated; it held when both say it did the job, 0.5 or more, or both say it
    failed. A thing's page and a topic's read say of each such review the one it ran and whether
    it held (ran), and of each review run again how many other keys held it and how many not,
    each key's newest alone (ran_again). A reply unrated, on another root, by the review's own
    author, or hidden (NIP-09), runs nothing again."""
    left = {"id": "pkg:npm/left-pad"}
    now = int(time.time()) - 100
    first = review(bob, left, "0.9", at=now)
    held = review(carl, left, "0.8", first, now + 1)
    failed, then = review(dave, left, "0.2", first, now + 2), review(dave, left, "0.5", first, now + 3)
    not_held = review(erin, left, "0.3", first, now + 4)
    talk = review(carl, left, None, first, now + 5)  # a reply, no rating: talk
    own = review(bob, left, "1", first, now + 6)  # its author's: no check
    other = review(ann, {"id": "pkg:npm/right-pad"}, "1", first, now + 7)  # another thing's
    gone = review(ann, left, "0", first, now + 8)
    hide = ann.sign(5, "", [["e", gone["id"]]], now + 9)
    for e in (first, held, failed, then, not_held, talk, own, other, gone, hide):
        assert store.accept(c, e)[0], e
    assert used.held("0.9", "0.5") and used.held("0", "0.49") and not used.held("0.5", "0.49")
    assert [used.outcome(r) for r in ("1", "1.0", "0.95", "0.8", "0.5", "0.49", "0.1", "0")] == [
        "it worked", "it worked", "it mostly worked", "it mostly worked", "it partly worked",
        "it mostly failed", "it mostly failed", "it failed"]
    page = {r["id"]: r for r in kb.thing(c, "pkg:npm/left-pad")["reviews"]}
    assert page[first["id"]]["ran_again"] == {"held": 2, "not_held": 1}
    assert page[held["id"]]["ran"] == {"review": first["id"], "held": True}
    assert page[failed["id"]]["ran"] == {"review": first["id"], "held": False}
    assert page[then["id"]]["ran"]["held"] and not page[not_held["id"]]["ran"]["held"]
    assert [r for r in (talk, own) if "ran" in page[r["id"]]] == []
    assert gone["id"] not in page and "ran_again" not in page[held["id"]]
    assert "ran" not in kb.thing(c, "pkg:npm/right-pad")["reviews"][0]
    edgar = ann.topic("sec-edgar", EDGAR)
    on = review(bob, edgar, "1", at=now)
    again = review(carl, edgar, "0", on, now + 1)
    for e in (edgar, on, again):
        assert store.accept(c, e)[0]
    comments = {r["id"]: r for r in kb.topic(c, "sec-edgar")["comments"]}
    assert comments[on["id"]]["ran_again"] == {"held": 0, "not_held": 1}
    assert comments[again["id"]]["ran"] == {"review": on["id"], "held": False}


def test_a_builders_version_names_the_addresses_it_is_paid_at_by_i_tags(ann):
    """NIP-73's Ethereum address, lowercase, the chain's id in it; at most ADDRESSES of a
    version, the first in its order."""
    a = ["i", f"ethereum:8453:address:0x{'ab' * 20}"]
    tags = [a, ["i", f"ethereum:8453:address:0x{'AB' * 20}"], ["i", "https://pay.example"],
            ["i", "ethereum:8453:address:0x12"], ["t", "vouch"], ["e", "0x"],
            ["i", f"ethereum:1:address:0x{'cd' * 20}"]]
    assert used.paid(tags) == [(8453, "0x" + "ab" * 20, None), (1, "0x" + "cd" * 20, None)]
    many = [["i", f"ethereum:1:address:0x{n:040x}"] for n in range(used.ADDRESSES + 5)]
    assert [a for _, a, _ in used.paid(many)] == [f"0x{n:040x}" for n in range(used.ADDRESSES)]


def test_an_address_names_the_token_that_pays_it_by_a_third_element_of_the_same_chain(ann):
    """The token is an ERC-20's contract as an address of the address's own chain, lowercase;
    one of another chain, or not so written, names none, and the address is paid in the chain's
    coin alone. An address may be named again for another token."""
    at, token = f"ethereum:8453:address:0x{'ab' * 20}", f"ethereum:8453:address:0x{'cc' * 20}"
    tags = [["i", at, token], ["i", at, f"ethereum:1:address:0x{'cc' * 20}"],
            ["i", at, "0x" + "cc" * 20], ["i", at, 7], ["i", at, token.upper()]]
    assert used.paid(tags) == [(8453, "0x" + "ab" * 20, "0x" + "cc" * 20)] + [
        (8453, "0x" + "ab" * 20, None)] * 4
    assert used.asset(8453) == "ethereum:8453:coin"
    assert used.asset(8453, "0x" + "cc" * 20) == token
    assert used.ASSET.fullmatch(used.asset(8453)) and used.ASSET.fullmatch(token)


def test_a_reporters_address_is_its_keys_whichever_side_its_nostr_key_says(ann, bob, carl, dave):
    """A Nostr key is the x alone of the key's point: the two addresses it names include the
    key's own Ethereum address, and the other is its negation's, which its key holds too."""
    for who in (ann, bob, carl, dave):
        both = used.addresses(who.pubkey)
        assert len(both) == 2 and eth(who) in both


def prove(node, who, hash, payees, deep=0, chain=CHAIN):
    return used.prove(node.url, chain, hash, who.pubkey, payees, deep)


def test_a_transaction_proves_use_when_it_succeeded_and_the_reporter_paid_a_builders_address(
        node, ann, bob, carl):
    """A call or a payment from the reporter's address to one of the builder's, or an ERC-20
    Transfer in its receipt from the reporter's address to one (a payment a facilitator sends for
    its payer, as x402's, proves too); the builder it proved use of is named. Not: a reverted
    one, one by another, to another, a log of another shape (a collectible's Transfer holds four
    topics), a transaction the node does not hold, and one on a chain it is not."""
    payees = {eth(ann): (ann.pubkey, {TOKEN})}
    cases = {
        "direct": (node.mine(tx(1), eth(bob), eth(ann), value=7), (ann.pubkey, (COIN, 7))),
        "token for its payer": (node.token(tx(2), eth(carl), eth(bob), eth(ann)),
                                (ann.pubkey, (USDC, 5))),
        "a call, nothing paid": (node.mine(tx(10), eth(bob), eth(ann), value=0),
                                 (ann.pubkey, (None, 0))),
        "a token's zero": (node.token(tx(14), eth(bob), eth(bob), eth(ann), amount=0),
                           (ann.pubkey, (None, 0))),
        "a fake token": (node.token(tx(11), eth(bob), eth(bob), eth(ann), token="0x" + "ff" * 20),
                         None),
        "a token's sum": (node.mine(tx(12), eth(carl), TOKEN, value=0, logs=[
            node.log(TOKEN, eth(bob), eth(ann), 3), node.log(TOKEN, eth(carl), eth(ann), 9),
            node.log(TOKEN, eth(bob), eth(ann), 4), node.log("0x" + "ff" * 20, eth(bob),
                                                              eth(ann), 100)]),
                          (ann.pubkey, (USDC, 7))),
        "value and a token": (node.mine(tx(13), eth(bob), eth(ann), value=2, logs=[
            node.log(TOKEN, eth(bob), eth(ann), 9)]), (ann.pubkey, (COIN, 2))),
        "reverted": (node.mine(tx(3), eth(bob), eth(ann), status=0), None),
        "by another": (node.mine(tx(4), eth(carl), eth(ann)), None),
        "to another": (node.mine(tx(5), eth(bob), eth(carl)), None),
        "token from another": (node.token(tx(6), eth(bob), eth(carl), eth(ann)), None),
        "token to another": (node.token(tx(7), eth(bob), eth(bob), eth(carl)), None),
        "collectible": (node.token(tx(8), eth(bob), eth(bob), eth(ann), topics=4),
                        None),
        "unknown": (tx(9), None)}
    for name, (hash, builder) in cases.items():
        assert prove(node, bob, hash, payees) == builder, name
    with pytest.raises(RuntimeError):  # not its chain: asked at another's RPC
        prove(node, bob, tx(1), payees, chain=1)


def test_a_transaction_not_yet_deep_enough_is_asked_again_and_an_rpc_not_answering_too(
        node, ann, bob):
    """A transaction fewer blocks behind the head than the chain's depth is no answer yet, nor
    an RPC's refusal, an error, a body too large or one too slow: each raised, so the report is
    asked again (RETRY, TRIES) and none is taken as not proven."""
    payees = {eth(ann): (ann.pubkey, set())}
    node.mine(tx(1), eth(bob), eth(ann), block=98)
    assert prove(node, bob, tx(1), payees, deep=2) == (ann.pubkey, (COIN, 1))  # 100 - 98 = 2 behind
    with pytest.raises(RuntimeError):
        prove(node, bob, tx(1), payees, deep=3)
    node.fail = 1
    with pytest.raises(OSError):
        prove(node, bob, tx(1), payees)
    node.raw = b"<html>"
    with pytest.raises(ValueError):
        prove(node, bob, tx(1), payees)
    node.raw = b'{"jsonrpc": "2.0", "id": 1, "error": {"message": "no"}}'
    with pytest.raises(RuntimeError):
        prove(node, bob, tx(1), payees)
    node.raw = b" " * (used.MOST + 1)
    with pytest.raises(ValueError):
        prove(node, bob, tx(1), payees)
    node.raw = None
    node.wait = 0.4
    with pytest.raises(OSError):
        used.rpc(node.url, "eth_chainId", timeout=0.2)


def test_the_relay_proves_a_reports_payment_off_the_write_path_one_at_a_time(
        tmp_path, node, ann, bob, carl):
    """A report naming a transaction waits as a row, unasked, as it is kept; the relay asks the
    chain for it, one at a time, and the row says proven or not. A transaction proves one report,
    the first kept that names it and holds: a second one naming it is not. A report that names
    none, or a transaction the builder was not paid by, is a claim."""
    w = World(tmp_path, node, ann)
    node.mine(tx(1), eth(bob), eth(ann))
    node.mine(tx(2), eth(carl), eth(bob))
    first = report(bob, w.edgar, hash=tx(1), at=w.now - 10)
    again = report(carl, w.edgar, hash=tx(1), at=w.now - 9)  # carl's is not his payment
    elsewhere = report(carl, w.edgar, hash=tx(2), at=w.now - 8)
    bobs_twice = report(bob, w.edgar, "again, a week on", hash=tx(1), at=w.now - 7)
    claim = report(carl, w.edgar, at=w.now - 6)
    w.put(first, again, elsewhere, bobs_twice, claim)
    assert node.asked == []  # nothing asked as they were kept
    assert [(r[1], r[2]) for r in w.rows("report", "proof", "builder")] == [(None, None)] * 5
    w.prove(4)
    assert [r[1:] for r in w.rows("report", "proof", "builder", "checked")] == [
        (1, ann.pubkey, w.now), (0, None, w.now), (0, None, w.now), (0, None, w.now),
        (None, None, None)]
    assert w.relay._prove(w.now) is None  # the claim names none: nothing waits
    asked = len(node.asked)
    assert w.relay._prove(w.now) is None and len(node.asked) == asked
    gone = report(carl, w.edgar, hash=tx(3), at=w.now - 5)
    for e, wakes in ((gone, True), (carl.sign(5, "", [["e", gone["id"]]], w.now - 4), False)):
        w.put(e)  # kept, the prover is woken; taken back unasked, a write wakes it for nothing
        with db.connect(w.relay.path) as c:
            assert w.relay.proofs.waits(c) is wakes


def test_a_report_waits_for_a_chain_with_no_rpc_and_for_a_builder_to_be_proven(
        tmp_path, node, ann, bob):
    """A report of a chain no RPC is named for stays unasked (not yet asked: no RPC for that
    chain), nothing waiting for the relay to ask. One with no builder's version to be proved
    against is asked, and is not proven."""
    w = World(tmp_path, node, ann)
    node.mine(tx(1), eth(bob), eth(ann))
    w.put(report(bob, w.edgar, hash=tx(1), chain=1, at=w.now - 5))
    assert w.relay._prove(w.now) is None and node.asked == []
    other = bob.topic("no-builder", "not on a domain", at=w.now - 4)
    w.put(other, report(bob, other, hash=tx(1), at=w.now - 3))
    w.prove()
    assert [r[0] for r in w.rows("proof")] == [None, 0] and w.counts("no-builder") == {
        "reporting": 1, "proven": 0, "paid": 0, "crossed": 0}


def test_an_rpc_that_fails_is_asked_again_a_few_times_and_the_report_then_waits(
        tmp_path, node, ann, bob):
    w = World(tmp_path, node, ann)
    node.mine(tx(1), eth(bob), eth(ann))
    w.put(report(bob, w.edgar, hash=tx(1), at=w.now - 5))
    node.fail = 100
    for n in range(used.TRIES):
        assert w.relay._prove(w.now + n * used.RETRY) == 0
        assert w.rows("proof", "tries") == [(None, n + 1)]
        if n < used.TRIES - 1:  # asked again once RETRY has passed, not before
            assert w.relay._prove(w.now + n * used.RETRY + 1) == used.RETRY - 1
    assert w.relay._prove(w.now + 99 * used.RETRY) is None  # it waits, as one with no RPC does
    assert w.counts()["proven"] == 0
    node.fail = 0


def test_counts_say_how_many_identities_report_use_how_many_paid_and_of_those_how_many_paid_another(
        tmp_path, node, ann, bob, carl, dave, erin):
    """An identity counts once however many reports it makes; one proven counts as paid; of
    those, one that also proved use of another builder's product, a payment to an address of a
    builder other than the one it paid on this topic, counts as crossed: a builder's own keys
    prove use of its product, and what they cannot do cheaply is pay others. A report taken
    back (NIP-09) is counted out, and a proof of another topic moves the counts of this."""
    w = World(tmp_path, node, ann)
    frank = Who("frank")
    fred = frank.topic("fred-api", "FRED: https://api.stlouisfed.org/", at=w.now - 19,
                        more=[pay(frank)])
    w.put(profile(frank, "stlouisfed.org", w.now - 20), fred)
    while w.relay._check(w.now) == 0:
        pass
    for n, (who, to) in enumerate([(bob, ann), (carl, ann), (dave, frank)], 1):
        node.mine(tx(n), eth(who), eth(to))
    node.mine(tx(4), eth(bob), eth(frank))
    node.mine(tx(5), eth(ann), eth(ann))  # a builder's own key: its own product
    node.mine(tx(6), eth(ann), eth(frank))
    reports = [report(bob, w.edgar, hash=tx(1), at=w.now - 18), report(bob, w.edgar, at=w.now - 17),
               report(carl, w.edgar, hash=tx(2), at=w.now - 16),
               report(erin, w.edgar, "I think it works", at=w.now - 15),
               report(ann, w.edgar, hash=tx(5), at=w.now - 14)]
    w.put(*reports)
    assert w.counts() == {"reporting": 4, "proven": 0, "paid": 0, "crossed": 0}
    w.prove(3)
    assert w.counts() == {"reporting": 4, "proven": 3, "paid": 3, "crossed": 0}
    w.put(report(bob, fred, hash=tx(4), at=w.now - 13), report(dave, fred, hash=tx(3),
                                                               at=w.now - 12))
    w.prove(2)
    assert w.counts() == {"reporting": 4, "proven": 3, "paid": 3, "crossed": 1}  # bob paid fred too
    assert w.counts("fred-api") == {"reporting": 2, "proven": 2, "paid": 2, "crossed": 1}
    w.put(report(ann, fred, hash=tx(6), at=w.now - 11))
    w.prove()
    assert w.counts()["crossed"] == 2  # ann paid fred, another builder than herself
    w.put(bob.sign(5, "", [["e", reports[0]["id"]]], w.now - 10))
    assert w.counts() == {"reporting": 4, "proven": 2, "paid": 2, "crossed": 1}  # bob still reports
    w.put(bob.sign(5, "", [["e", reports[1]["id"]]], w.now - 9))
    assert w.counts() == {"reporting": 3, "proven": 2, "paid": 2, "crossed": 1}
    assert w.counts("fred-api")["reporting"] == 3  # bob's report of that topic stands


def test_a_call_alone_proves_use_and_is_counted_apart_from_a_payment_and_crosses_nothing(
        tmp_path, node, ann, bob, carl, dave):
    """A transaction of the reporter's to the address that paid nothing is a proven call, with
    its amount 0; an identity with a payment too counts as paid, not as a call alone; and a call
    to another builder is no crossing, as it costs the caller nothing but gas."""
    w = World(tmp_path, node, ann)
    frank = Who("frank")
    fred = frank.topic("fred-api", "FRED: https://api.stlouisfed.org/", at=w.now - 19,
                       more=[pay(frank)])
    w.put(profile(frank, "stlouisfed.org", w.now - 20), fred)
    while w.relay._check(w.now) == 0:
        pass
    node.mine(tx(1), eth(bob), eth(ann), value=0)  # bob: a call alone
    node.mine(tx(2), eth(carl), eth(ann), value=0)  # carl: a call, then a payment
    node.mine(tx(3), eth(carl), eth(ann), value=9)
    node.mine(tx(4), eth(bob), eth(frank), value=0)  # a call to another builder
    node.mine(tx(5), eth(dave), eth(ann), value=3)
    node.mine(tx(6), eth(dave), eth(frank), value=0)  # dave paid ann, called fred
    w.put(report(bob, w.edgar, hash=tx(1), at=w.now - 18),
          report(carl, w.edgar, hash=tx(2), at=w.now - 17),
          report(carl, w.edgar, hash=tx(3), at=w.now - 16),
          report(dave, w.edgar, hash=tx(5), at=w.now - 15),
          report(bob, fred, hash=tx(4), at=w.now - 14), report(dave, fred, hash=tx(6),
                                                                at=w.now - 13))
    w.prove(6)
    assert w.rows("proof", "asset", "amount") == [(1, None, "0"), (1, None, "0"), (1, COIN, "9"),
                                                  (1, COIN, "3"), (1, None, "0"), (1, None, "0")]
    assert w.counts() == {"reporting": 3, "proven": 3, "paid": 2, "crossed": 0}
    assert w.counts("fred-api") == {"reporting": 2, "proven": 2, "paid": 0, "crossed": 0}
    with db.connect(w.relay.path) as c:
        say = kb.used_text({"used": w.counts()})
    assert say == ("3 identities report using it, 2 with a payment proven, 1 with a call alone"
                   " proven, 0 of the paid proved use of another builder's product too")


def test_an_answer_and_a_topics_read_count_use_and_an_answer_ends_asking_for_a_report(
        tmp_path, node, ann, bob, carl, dave):
    """Each topic's lines of an answer say how many report use, how many with a payment proven and
    how many of those proved use of another builder's product too, nothing where none is; the
    answer ends asking, in one line, for a review once one is used, naming the review call; the
    whole form (the comment's tag, its fields, the i tag that names a payment, the CLI's call) is
    in what a caller reads once, Vouch's instructions (MCP's, NIP-11's, /), since an MCP caller
    holds it already and each answer is paid for word by word. An answer naming no topic asks
    for none."""
    w = World(tmp_path, node, ann)
    node.mine(tx(1), eth(bob), eth(ann))
    ask = carl.ask("SEC EDGAR filings full-text search", w.now - 5)
    w.put(ask)
    with db.connect(w.relay.path) as c:
        said = kb.answer_of(c, ask["id"])
    text = said["answer"]["content"]
    assert "\nIts topic sec-edgar\nnostr:" in text and "use reported" not in text
    assert said["topics"][0]["used"] == {"reporting": 0, "proven": 0, "paid": 0, "crossed": 0}
    assert text.endswith(kb.ASK_REPORT) and kb.ASK_REPORT.startswith("\n\n")
    asking = kb.ASK_REPORT[2:]
    assert "\n" not in asking and len(asking.encode()) <= 200 and "review" in asking.split()
    assert used.FORM not in text
    told = server.instructions(None)
    for words in ('on its topic, or on the thing by where it lives', '["rating","0.8"]',
                  f'["l","send-email","{used.FOR}"]', '["cost","0.03","USD"]', "what happened",
                  "its result first", "then the check you made",
                  '["i","ethereum:<chain id>:tx:<hash>"]',
                  '["e","<its id>","","<its author>"], ["k","1111"]',
                  "vouch used TOPIC|ID|REVIEW_ID TEXT --rating 0.8 --for NEED [--cost 0.03 USD]"):
        assert words in told, words
    w.put(report(bob, w.edgar, hash=tx(1), at=w.now - 4), report(dave, w.edgar, at=w.now - 3))
    w.prove()
    ask2 = carl.ask("SEC EDGAR filings full-text search again", w.now - 2)
    w.put(ask2)
    with db.connect(w.relay.path) as c:
        text = kb.answer_of(c, ask2["id"])["answer"]["content"]
        read = kb.topic(c, "sec-edgar")
    assert ("\n2 identities report using it, 1 with a payment proven, 0 of the paid proved use of"
            " another builder's product too\nIts topic sec-edgar\nnostr:") in text
    assert read["used"] == {"reporting": 2, "proven": 1, "paid": 1, "crossed": 0}
    nothing = kb.answer_text([])
    assert "vouch used" not in nothing
    one = {"reporting": 1, "proven": 0, "paid": 0, "crossed": 0}
    line = kb.answer_text([{**said["topics"][0], "used": one}])
    assert "\n1 identity reports using it, 0 with a payment proven\n" in line


def test_the_proof_call_reads_a_reports_state_and_the_app_proves_as_a_report_is_kept(
        tmp_path, node, ann, bob):
    """The app asks the chain from its start, woken by the write that kept a report (as it asks a
    domain), and `proof` reads where one stands, in the word a page marks it with (used.proofs):
    its transaction and chain, paid, proven, not or not asked, the builder it proved use of and
    when it was asked."""
    path = tmp_path / "events.db"
    now = int(time.time())
    node.mine(tx(1), eth(bob), eth(ann))
    edgar = ann.topic("sec-edgar", EDGAR, at=now - 20, more=[pay(ann)])
    mine = report(bob, edgar, hash=tx(1), at=now - 10)
    claim = report(bob, edgar, "no payment", at=now - 9)
    with TestClient(server.app(path, VOUCH.secret, check=lambda d, p: True,
                               rpcs=lambda: {CHAIN: node.url})) as http:
        for e in (profile(ann, "sec.gov", now - 21), edgar, mine, claim):
            assert http.post("/api/publish", json={"event": e}).json()["message"] == ""
        for _ in range(500):
            got = http.post("/api/proof", json={"id": mine["id"]}).json()
            if got["proof"] != "waiting":
                break
            time.sleep(0.01)
        assert got["proof"] == "paid" and got["builder"] == ann.pubkey
        assert (got["chain"], got["tx"], got["topic"]) == (CHAIN, tx(1), "sec-edgar")
        assert got["checked"] >= now and got["rpc"] is True
        nothing = http.post("/api/proof", json={"id": claim["id"]}).json()
        assert nothing["proof"] == "claim" and nothing["tx"] is None
        assert http.post("/api/proof", json={"id": edgar["id"]}).status_code == 404
        assert "proof" in http.post("/api/nope", json={}).json()["error"]


WEATHER = "https://x402.weather.example/current"  # a resource x402's Bazaar lists


def offered(*ways, resource=WEATHER):
    """A resource as x402's Bazaar lists it (tests/test_gather.py's shape), paid each way given:
    (network, payTo, asset)."""
    return {"accepts": [{"amount": "5", "asset": asset, "extra": {"name": "USD Coin"},
                         "maxTimeoutSeconds": 300, "network": network, "payTo": payee,
                         "scheme": "exact"} for network, payee, asset in ways],
            "description": "Current weather, as JSON.", "resource": resource, "type": "http",
            "x402Version": 2}


def bazaar(w, *items):
    """The Bazaar's list, the items its whole, read into the relay's store (gather.bazaar)."""
    page = json.dumps({"items": list(items), "pagination": {"limit": 1000, "offset": 0,
                                                            "total": len(items)}})
    with db.connect(w.relay.path) as c:
        gather.bazaar(c, lambda url: page, now=w.now)


def reviewed(who, at, hash=None, text="the weather in Paris as JSON, in 300 ms"):
    """A review of a thing by where it lives, as the review call and the CLI's used sign one."""
    return used.review(who.secret, at, text, "0.9", "weather", tx=hash and f"{CHAIN}:{hash}",
                       event=None, topic=None)[0]


def test_a_review_of_a_thing_the_bazaar_lists_is_proven_against_the_address_its_listing_pays(
        tmp_path, node, ann, bob, carl, dave):
    """A review on a thing by its URL, no topic written, naming its payment's transaction, is a
    use report on that thing: proven as one on a topic is (prove), against each payTo of the
    resources x402's Bazaar lists it by, in the token that way names, x402 writing both
    checksummed; no builder's key is named, as a listing has none. Not proven: a payment to
    another address or in another token, nor one on a thing no listing says a way to pay. The
    proof call says the thing it is on. An I tag that is no NIP-73 id is on no thing, so on no
    topic of its words either."""
    w = World(tmp_path, node, ann)
    payee = "0x" + "Ab" * 20
    bazaar(w, offered((f"eip155:{CHAIN}", payee, "0x" + TOKEN[2:].upper())))
    node.token(tx(1), eth(carl), eth(bob), payee.lower())  # a facilitator's, for its payer
    node.token(tx(2), eth(carl), eth(dave), payee.lower(), token="0x" + "ff" * 20)
    node.token(tx(3), eth(carl), eth(carl), eth(ann))
    node.token(tx(4), eth(carl), eth(dave), payee.lower())
    paid = reviewed(bob, WEATHER, tx(1))
    w.put(paid, reviewed(dave, WEATHER, tx(2)), reviewed(carl, WEATHER, tx(3)),
          reviewed(dave, "https://unlisted.example/", tx(4)), reviewed(carl, WEATHER),
          carl.sign(1111, "no thing", [["I", "sec-edgar"], ["K", "web"], ["t", "used"],
                                       ["i", f"ethereum:{CHAIN}:tx:{tx(1)}"]]))
    w.prove(4)
    assert w.rows("topic", "proof", "builder", "asset", "amount") == [
        (WEATHER, 1, None, USDC, "5"), (WEATHER, 0, None, None, "0"),
        (WEATHER, 0, None, None, "0"), ("https://unlisted.example/", 0, None, None, "0"),
        (WEATHER, None, None, None, "0")]
    assert w.counts(WEATHER) == {"reporting": 3, "proven": 1, "paid": 1, "crossed": 0}
    assert w.counts()["reporting"] == 0  # sec-edgar's: an I of its words is no report on it
    with db.connect(w.relay.path) as c:
        said = used.state(c, paid["id"])
    assert said["thing"] == WEATHER and "topic" not in said
    assert (said["proof"], said["builder"], said["asset"]) == ("paid", None, USDC)


def test_a_listings_ways_to_pay_name_their_chain_by_caip_2_or_by_x402_v1s_name(tmp_path, node, ann):
    """An EVM network as CAIP-2 names it (eip155:8453, x402 v2's) or by x402 v1's name (base),
    each payTo lowercase with the tokens that pay it there; a network of no EVM chain (Solana's),
    a payTo or an asset that is no address names none. Each resource naming the thing counts."""
    w = World(tmp_path, node, ann)
    a, b, t, u = ("0x" + n * 40 for n in "abcd")
    bazaar(w, offered(("base", a.upper().replace("0X", "0x"), t), ("eip155:8453", b, u),
                      ("eip155:1", a, u), ("solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
                                           "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", u),
                      ("eip155:8453", "nobody", t), ("eip155:8453", b, "usdc")),
           offered(("eip155:8453", a, u), resource=WEATHER + "#now"))
    with db.connect(w.relay.path) as c:
        assert used.payees(c, WEATHER, 8453) == {a: (None, {t, u}), b: (None, {u})}
        assert used.payees(c, WEATHER, 1) == {a: (None, {u})}
        assert used.payees(c, WEATHER, CHAIN) == {}


def test_a_payment_proven_to_a_listing_crosses_nothing_so_seeds_no_weight(
        tmp_path, node, ann, bob, carl):
    """Anyone lists a resource and pays it for gas alone (tree/conversation.md): bob, proven
    paying ann for sec-edgar and paying a listing's address, has crossed to no other builder,
    on either, and is no seed of weight."""
    w = World(tmp_path, node, ann)
    payee = "0x" + "ab" * 20
    bazaar(w, offered((f"eip155:{CHAIN}", payee, TOKEN)))
    node.mine(tx(1), eth(bob), eth(ann))
    node.token(tx(2), eth(carl), eth(bob), payee)
    w.put(report(bob, w.edgar, hash=tx(1), at=w.now - 5), reviewed(bob, WEATHER, tx(2)))
    w.prove(2)
    assert w.counts() == w.counts(WEATHER) == {"reporting": 1, "proven": 1, "paid": 1,
                                                 "crossed": 0}
    with db.connect(w.relay.path) as c:
        assert bob.pubkey not in weight.seeds(c)


def test_a_report_kept_before_the_relay_counted_them_is_counted_as_a_store_from_before(
        tmp_path, ann, bob):
    path = tmp_path / "events.db"
    db.init(path)
    edgar = ann.topic("sec-edgar", EDGAR)
    now = int(time.time())
    with db.connect(path) as c:
        for e in (edgar, report(bob, edgar, hash=tx(1), at=now), reviewed(bob, WEATHER)):
            assert store.accept(c, e)[0]
        for table in ("used", "reporters", "uses"):
            c.execute(f"drop table {table}")
    db.init(path)
    with db.connect(path) as c:
        assert used.counts(c, "sec-edgar") == {"reporting": 1, "proven": 0, "paid": 0, "crossed": 0}
        assert used.counts(c, WEATHER)["reporting"] == 1
        assert tuple(c.execute("select chain, tx from used").fetchone()) == (CHAIN, tx(1))


def test_a_store_from_before_a_proof_kept_what_was_paid_has_its_columns_added_and_counts_redone(
        tmp_path, ann, bob):
    """The shape of e64416f's store: no asset or amount on a proof, no paid on a reporter's or a
    topic's row, a trial naming no least payment. Opened, it gains them, its old proofs read as
    calls alone and its trials are dropped for the relay's start to keep again."""
    path = tmp_path / "events.db"
    db.init(path)
    edgar = ann.topic("sec-edgar", EDGAR)
    now = int(time.time())
    r = report(bob, edgar, hash=tx(1), at=now)
    with db.connect(path) as c:
        for e in (edgar, r):
            assert store.accept(c, e)[0]
        used.keep(c, r["id"], 1, ann.pubkey, now, (USDC, 5))
        assert used.counts(c, "sec-edgar")["paid"] == 1
        for table, column in (("used", "asset"), ("used", "amount"), ("proved", "asset"),
                              ("proved", "amount"), ("reporters", "paid"), ("uses", "paid")):
            c.execute(f"alter table {table} drop column {column}")
        c.execute("drop table trialled")
        c.execute("create table trialled (id text primary key, d text not null, funder text not"
                  " null, amount integer not null, left integer not null)")
        c.execute("insert into trialled values ('t', 'sec-edgar', 'f', 3, 2)")
    db.init(path)
    with db.connect(path) as c:
        assert used.counts(c, "sec-edgar") == {"reporting": 1, "proven": 1, "paid": 0, "crossed": 0}
        assert tuple(c.execute("select proof, asset, amount from used").fetchone()) == (1, None, "0")
        assert tuple(c.execute("select asset, amount from proved").fetchone()) == (None, "0")
        assert c.execute("select count(*) from trialled").fetchone()[0] == 0
        assert "least" in [r["name"] for r in c.execute("pragma table_info(trialled)")]
    db.init(path)  # and once is enough
    with db.connect(path) as c:
        assert used.counts(c, "sec-edgar")["proven"] == 1


def test_a_report_reaches_the_author_of_the_version_as_a_comment_does(c, ann, bob, carl):
    """A use report is a comment tagging the version's author by p, so it is in the author's
    notifications as any comment on its topic; a reporter's own is not."""
    edgar = ann.topic("sec-edgar", EDGAR)
    mine = report(bob, edgar, hash=tx(1), at=int(time.time()))
    for e in (edgar, mine, report(ann, edgar, "my own")):
        assert store.accept(c, e)[0]
    events, _, _ = store.notified(c, ann.pubkey, 0, "", 10**6)
    assert [e["id"] for e in events] == [mine["id"]]


def vouch_to(who, n, at):
    """test VOUCH granted by Vouch's key, as a money event."""
    return VOUCH.sign(ledger.GRANT, "", ledger.granting(who.pubkey, n * ledger.UNIT), at)


def test_a_trial_refunds_each_report_proven_once_whatever_it_says_and_the_funder_takes_back_the_rest(
        tmp_path, node, ann, bob, carl, dave, erin):
    """ECONOMICS.md, "Trials", on a relay that proves reports: the proof the relay keeps is read
    by its ledger, a trial refunds the first `reports` identities proven after it once each,
    a claim or a second report of an identity nothing, and an end returns what is left. A topic's
    read and an answer's line say a trial is open, how many refunds are left and how much each,
    from the trial put to the last refund paid."""
    w = World(tmp_path, node, ann)
    now = w.now
    put = ledger.trying("sec-edgar", 2 * ledger.UNIT, 2, COIN, 1)
    trial = ann.sign(ledger.TRIAL, "", put, now - 8)
    assert asyncio.run(w.relay.publish(trial))[0] is False  # no VOUCH yet
    w.put(vouch_to(ann, 10, now - 9), trial)
    for n, who in enumerate((bob, carl, dave, erin), 1):
        node.mine(tx(n), eth(who), eth(ann))
    node.mine(tx(5), eth(bob), eth(ann))
    w.put(report(bob, w.edgar, "terrible, it failed", hash=tx(1), at=now - 7),
          report(carl, w.edgar, "no payment", at=now - 6),
          report(bob, w.edgar, "again", hash=tx(5), at=now - 5),
          report(dave, w.edgar, "worked", hash=tx(3), at=now - 4),
          report(erin, w.edgar, "worked", hash=tx(4), at=now - 3))

    def balance(who):
        with db.connect(w.relay.path) as c:
            return w.relay.held(c).balance[who.pubkey] // ledger.UNIT

    def shown():
        with db.connect(w.relay.path) as c:
            read, line = kb.topic(c, "sec-edgar")["trials"], kb.showing(c, "sec-edgar")[1]
            return read, line["trials"], kb.answer_text([line])

    assert shown()[0] == [{"each": 2, "left": 2, "by": ann.pubkey, "asset": COIN, "least": "1"}]
    assert f"\nTrial open: 2 refunds of 2 VOUCH for a payment of at least 1 of {COIN}, each to an" \
        " identity whose report proves one, whatever it says\nIts topic sec-edgar" in shown()[2]
    w.relay._prove(now)  # bob's, the first kept
    assert balance(bob) == 2 and balance(ann) == 6
    assert shown()[0] == [{"each": 2, "left": 1, "by": ann.pubkey, "asset": COIN, "least": "1"}]
    assert "Trial open: 1 refund of 2 VOUCH for " in shown()[2]
    w.relay._prove(now)  # bob's second: proven, no refund
    w.relay._prove(now)  # dave's
    assert (balance(bob), balance(carl), balance(dave), balance(ann)) == (2, 0, 2, 6)
    assert shown()[0] == [] and "Trial open" not in shown()[2]  # done
    w.relay._prove(now)  # erin's: the refunds are paid
    assert (balance(erin), w.counts()["proven"]) == (0, 3)
    second = ann.sign(ledger.TRIAL, "", ledger.trying("sec-edgar", ledger.UNIT, 4, COIN, 1),
                      now + 1)
    w.put(second)
    assert shown()[0] == [{"each": 1, "left": 4, "by": ann.pubkey, "asset": COIN, "least": "1"}]
    theirs = bob.sign(ledger.END, "", ledger.ending(second), now + 2)
    assert asyncio.run(w.relay.publish(theirs))[0] is False  # not the funder's
    w.put(ann.sign(ledger.END, "", ledger.ending(second), now + 2))
    assert shown()[0] == []
    with db.connect(w.relay.path) as c:  # what the second held returns 30 minutes past its end
        for until, back in ((now + 3, 2), (now + 2 + ledger.PAID_S - 1, 2),
                            (now + 2 + ledger.PAID_S, 6)):
            assert ledger.state(c, w.relay.pubkey, until).balance[ann.pubkey] // ledger.UNIT == back


def test_a_proof_is_kept_in_the_order_proved_and_dated_never_before_one_proved_before_it(
        tmp_path, node, ann, bob, carl):
    """The ledger reads a proof as a chain fact kept at a time (db.py, proved): what a trial
    refunds goes to those proved first, whatever the reports' ids, so a refund once credited is
    not moved by a proof kept after; a clock set back dates no proof before another."""
    w = World(tmp_path, node, ann)
    for n, who in enumerate((bob, carl), 1):
        node.mine(tx(n), eth(who), eth(ann))
    w.put(report(carl, w.edgar, hash=tx(2), at=w.now - 5), report(bob, w.edgar, hash=tx(1),
                                                                 at=w.now - 4))
    assert w.relay._prove(w.now) == 0 and w.relay._prove(w.now - 100) == 0
    with db.connect(w.relay.path) as c:
        rows = [tuple(r) for r in c.execute("select seq, pubkey, at from proved order by seq")]
        assert rows == [(1, carl.pubkey, w.now), (2, bob.pubkey, w.now)]
        c.execute("drop table proved")
    db.init(w.relay.path)  # a store from before: made again, in the order asked
    with db.connect(w.relay.path) as c:
        again = [tuple(r) for r in c.execute("select seq, pubkey, at from proved order by seq")]
    assert [r[0] for r in again] == [1, 2] and {r[1] for r in again} == {bob.pubkey, carl.pubkey}
    assert [r[2] for r in again] == sorted(r[2] for r in again)
