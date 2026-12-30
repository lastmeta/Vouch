"""Use reports (OVERVIEW.md, "Use reports"): a comment tagged used, a review: its rating, the need
it was used for, its cost, in plain English what happened, its result first (a quote of it is
its start: kb.listed), then the check made and under what conditions, and where the product was
paid or called on a chain one i tag naming the transaction as NIP-73 does. On a topic or on a
thing by its NIP-73 id, the relay proves it against the addresses the topic's builders name, or a
thing's x402 listings (gather.paid_at), off the write path as a domain is asked (nip05.py,
relay.Relay.proofs): one report at a time, as it is kept, its result a row (db.py, used), and
keeps the counts a reader sees: the identities reporting use, with a payment proven (what was
paid, an asset and an amount, kept with the proof), with a call alone proven, and of the paid the
ones that proved use of another builder's product too. A chain is read over JSON-RPC as chain.py
reads it, its reads bounded as nip05's are."""
import http.client
import json
import re
from urllib.parse import urlsplit

from coincurve import PublicKey
from eth_utils import keccak

from vouch import gather, nip05, nostr, store

TAG = "used"  # a report's t tag
TIMEOUT = 5  # seconds an RPC has to connect, and then to answer whole: nip05's
MOST = 256 * 1024  # bytes of an RPC's answer read: a receipt of a transaction with a few hundred
# logs is some 100 KB
TRIES = 5  # times a report's chain is asked while its RPC fails or the transaction is not deep
# enough yet, RETRY seconds apart, and then the report waits as one with no RPC does
RETRY = 60
ADDRESSES = 16  # addresses read of a builder's version, the first in its tags' order
BUILDERS = 8  # builders' versions read of a topic, the first kept
TX = re.compile(r"ethereum:([0-9]{1,18}):tx:(0x[0-9a-f]{64})")  # NIP-73's, its hash lowercase
ADDRESS = re.compile(r"ethereum:([0-9]{1,18}):address:(0x[0-9a-f]{40})")
ASSET = re.compile(r"ethereum:([0-9]{1,18}):(coin|address:(0x[0-9a-f]{40}))")  # what a payment is
# in: a chain's own coin, or an ERC-20 as an address of its chain
AMOUNT = 78  # digits of an amount in an asset's smallest unit: a uint256's
TRANSFER = "0x" + keccak(text="Transfer(address,address,uint256)").hex()  # ERC-20's log
FOR = "dev.vouchindex.for"  # a review's NIP-32 namespace for what it was used for: a need named as
# a topic is (NIP-54), so verdicts sum by need
RATING = re.compile(r"[01](\.[0-9]{1,6})?")  # how well it did the job, 0 to 1: schema.org's
# reviewRating, the rating tag of the review kinds proposed to the NIPs (PRs 879, 1914)
DID = 0.5  # a rating at or above it says the thing did the job, one below it that it failed
PRICE = re.compile(r"[0-9]{1,18}(\.[0-9]{1,18})?")  # what it cost, an amount, NIP-99's price shape
CURRENCY = re.compile(r"[A-Za-z]{3,8}")  # its currency: ISO 4217's code or one like it (NIP-99)
FORM = ('a NIP-22 comment (kind 1111) on its topic, or on the thing by where it lives, its URL or'
        " its package's purl as a listed thing's id says it (NIP-73's I and K), tagged"
        ' ["t","used"]; how well it did the job, ["rating","0.8"], 1 it did, 0 it failed; what you'
        f' used it for, a need named as a topic is, ["L","{FOR}"] and ["l","send-email","{FOR}"];'
        ' what it cost, if you know, ["cost","0.03","USD"]; and in plain English what happened,'
        " its result first, then the check you made and under what conditions. If you paid or"
        " called it on a chain,"
        ' add ["i","ethereum:<chain id>:tx:<hash>"], which Vouch proves. If you ran again what a'
        ' review says, reply to it: its root tags, then ["e","<its id>","","<its author>"],'
        f' ["k","1111"] and ["p","<its author>"]; it held when you both rate {DID} or more, or both'
        " under. Without Nostr, in one call: review, over MCP or at /api/review, signs it by your"
        " nsec, or makes you one; or vouch used TOPIC|ID|REVIEW_ID TEXT"
        " --rating 0.8 --for NEED [--cost 0.03 USD] [--tx CHAIN:HASH].")
# a report's form, as Vouch's instructions say it (server.instructions: MCP's, NIP-11's, /); an
# ask's answer names it in one line (kb.ASK_REPORT)


def parse(e):
    """(chain id, transaction hash) a use report names by its first i tag of NIP-73's form, each
    None when it names none; None when e is no use report: a comment (kind 1111) tagged t used."""
    if e["kind"] != 1111 or not any(t[:2] == ["t", TAG] for t in e["tags"]):
        return None
    for t in nostr.tags(e, "i"):
        if found := TX.fullmatch(t[1]):
            return int(found[1]), found[2]
    return None, None


def problem(e):
    """Why a comment's review fields are refused, after `invalid:`; None when each it holds is
    well formed: one rating, a decimal from 0 to 1; one need in FOR's namespace, its name a
    topic's normalized (NIP-54); one cost, an amount and its currency as NIP-99 prices. Kept for
    good, a field is summed only as it is written, so one malformed is refused, not kept unread."""
    if e["kind"] != 1111:
        return None
    ratings, costs = ([t for t in e["tags"] if t[0] == n] for n in ("rating", "cost"))
    needs = [t for t in e["tags"] if t[0] == "l" and t[2:3] == [FOR]]
    if len(ratings) > 1 or len(needs) > 1 or len(costs) > 1:
        return "a review holds one rating, one need and one cost at most"
    if ratings and not ((r := RATING.fullmatch((ratings[0] + [""])[1])) and float(r[0]) <= 1):
        return 'a rating is a decimal from 0 to 1, as ["rating","0.8"]: 1 it did the job, 0 it failed'
    if needs and not ((n := needs[0][1]) and n == nostr.normalize(n)
                      and len(n.encode()) <= nostr.NAMED):
        return (f"a need is named as a topic is, normalized as NIP-54 says and at most {nostr.NAMED}"
                f' bytes, as ["l","send-email","{FOR}"]')
    if costs and not (len(costs[0]) > 2 and PRICE.fullmatch(costs[0][1])
                      and CURRENCY.fullmatch(costs[0][2])):
        return 'a cost is an amount and its currency, as NIP-99 prices: ["cost","0.03","USD"]'
    return None


def held(rating, again):
    """Whether a review run again held: its rating and the one running it again say the same of
    the job, both that it did it (DID or more) or both that it failed (schema.org ClaimReview's
    question, one shape: did the claim hold)."""
    return (float(rating) >= DID) == (float(again) >= DID)


def rated(e):
    """A review's rating, its rating tag's text (problem checked it as kept); None for an event
    that is no use report (parse) or one unrated."""
    return None if parse(e) is None else nostr.tag(e, "rating")


def outcome(rating):
    """A review's rating (rated's text) as what happened, for a person or an agent to read: a bare
    "rated 1" reads as 1 of 5, the worst."""
    said = float(rating)
    for least, words in ((1, "it worked"), (0.8, "it mostly worked"), (DID, "it partly worked")):
        if said >= least:
            return words
    return "it mostly failed" if said else "it failed"


def need(e):
    """The need a review names, its l in FOR's namespace, a topic's name as NIP-54 normalizes one
    ("send-email"); "" where it names none."""
    return next((t[1] for t in e["tags"] if t[0] == "l" and t[2:3] == [FOR]), "")


def reviews_for(c, since=0):
    """[(its need, review, what it is on: used's topic, a topic's name or a thing's NIP-73 id)] of
    each use report in view that names a need (used.need), kept past the events' row since."""
    rows = c.execute(
        "select e.*, u.topic as \"on\" from used u join events e on e.id = u.report where e.id in"
        " (select event from tags where name = 'l') and e.rowid > ? and e.hidden_by is null",
        (since,))
    return [(said, e, r["on"]) for r in rows if (said := need(e := store.event(r)))]


def ran(e):
    """The id of the review e ran again, None when it ran none: e is a review replying to a
    comment (NIP-22's parent, e and k 1111)."""
    return nostr.tag(e, "e") if rated(e) is not None and nostr.tag(e, "k") == "1111" else None


def held_by(was, e):
    """Whether e, a review replying to the review was (ran), held it; None where it ran nothing
    of it again: by was's own author, on another root (its I, or its A), or either unrated."""
    root = lambda x: (nostr.tag(x, "I"), nostr.tag(x, "A"))  # noqa: E731
    if was["pubkey"] == e["pubkey"] or root(was) != root(e) or None in (
            of := rated(was), again := rated(e)):
        return None
    return held(of, again)


def onchain(text, what, size):
    """(chain id, lowercase hex) of CHAIN:0x... naming an address (size 40 hex characters) or a
    transaction (64) on a chain, as NIP-73's i tag writes it; ValueError saying what it is not."""
    chain_id, _, hexed = text.partition(":")
    if not (chain_id.isascii() and chain_id.isdigit() and len(chain_id) <= 18
            and re.fullmatch(f"0x[0-9a-fA-F]{{{size}}}", hexed)):
        raise ValueError(f"{text!r} is not {what}: CHAIN_ID:0x and {size} hex characters, as"
                         " 8453:0x...")
    return int(chain_id), hexed.lower()


def on_topic(read):
    """The tags of a comment on a topic, a use report's too (NIP-22), of the topic as its call
    answers it (read): its address the root and the parent, the version shown its e, and p the
    author of that version and each builder's."""
    now = read["shown"]["event"]
    at, kind, by = nostr.address(now), str(store.WIKI), now["pubkey"]
    authors = dict.fromkeys([by, *(v["author"] for v in read["versions"] if v.get("builder"))])
    return [["A", at], ["K", kind], ["P", by], ["a", at], ["e", now["id"], "", by], ["k", kind],
            *(["p", p] for p in authors)]


def review(secret, name, text, rating, need, cost=(), tx="", *, event, topic):
    """A review signed by secret, as the command line's used and Vouch's review call sign one,
    and what it is on, {"thing": its id} or {"topic": its name}: a comment tagged used, its
    rating, the need it was used for (a NIP-32 label, named as a topic is), its cost when given,
    an amount and its currency, and the transaction that paid or called it when given,
    CHAIN:HASH, as NIP-73's i tag (FORM), each judged by the relay (problem). On what name
    names: a review's id, running that review again, a reply to it on its root (NIP-22), to its
    author; a thing by where it lives (nostr.external), its NIP-73 id the root, no topic written
    first; else a topic by its name, to the author of the version shown and of each builder's.
    event(id) and topic(name) read what it rests on, an event by its id and a topic call's
    answer, None when none is kept. ValueError: a field or a name that is none; LookupError:
    nothing kept by that name."""
    said = [["rating", rating], ["L", FOR], ["l", nostr.normalize(need), FOR],
            *([["cost", *cost]] if cost else []),
            *([["i", "ethereum:%d:tx:%s" % onchain(tx, "a transaction", 64)]] if tx else [])]
    if nostr.named(name):
        if (was := event(name.removeprefix("nostr:"))) is None:
            raise LookupError(f"no event {name}")
        if rated(was) is None:
            raise ValueError(f"{name} is not a review's id: a thing's page or a topic's read"
                             " gives each review's")
        by = was["pubkey"]
        tags = [t for t in was["tags"] if t[0] in ("A", "I", "K", "P")]
        tags += [["e", was["id"], "", by], ["k", str(store.COMMENT)], ["p", by], ["t", TAG],
                 *said]
    elif thing := nostr.external(name):
        at, k = thing
        tags = [["I", at], ["K", k], ["i", at], ["k", k], ["t", TAG], *said]
    else:
        if (read := topic(name)) is None:
            raise LookupError(f"no topic {nostr.normalize(name)!r} yet")
        tags = [*on_topic(read), ["t", TAG], *said]
    e = nostr.sign(secret, store.COMMENT, text, [*tags, ["t", "vouch"]])
    return e, {"thing": at} if (at := nostr.tag(e, "I")) else {"topic": store.commented(e)}


def deletion(secret, id, *, event):
    """The deletion request (NIP-09: e, and k its kind) that takes the review id names back,
    signed by secret, its author's, as the command line's delete and Vouch's delete call sign
    one. event(id) reads it, None when none is kept. LookupError: none kept; ValueError: not a
    review, or another key's."""
    if (was := event(id)) is None:
        raise LookupError(f"no review {id}: none is kept by that id, or it is taken back")
    if parse(was) is None:
        raise ValueError(f"{id} is not a review's id")
    if was["pubkey"] != nostr.pubkey(secret):
        raise ValueError("that review is not this key's")
    return nostr.sign(secret, 5, "",
                      [["e", was["id"]], ["k", str(store.COMMENT)], ["t", "vouch"]])


def asset(chain, token=None):
    """What a payment is in, as a trial's least and a proof name it: the chain's own coin, or
    the ERC-20 token at that address of the chain."""
    return f"ethereum:{chain}:" + (f"address:{token}" if token else "coin")


def paid(tags):
    """[(chain id, address, the token that pays it or None)] a version's tags name as where it
    is paid, by i tags of NIP-73's form, the first ADDRESSES of them. A third element names the
    token, an address of the same chain in the same form; one that does not leaves the address
    paid in the chain's coin alone."""
    found = []
    for t in tags:
        if len(t) > 1 and t[0] == "i" and (a := ADDRESS.fullmatch(t[1])):
            token = ADDRESS.fullmatch(t[2]) if len(t) > 2 and isinstance(t[2], str) else None
            found.append((int(a[1]), a[2], token[2] if token and token[1] == a[1] else None))
            if len(found) == ADDRESSES:
                break
    return found


def addresses(pubkey):
    """The Ethereum addresses of a Nostr key (x only, keys.py): its point's with either y, as
    the key holds the negation too; lowercase."""
    return {"0x" + keccak(PublicKey(bytes([parity]) + bytes.fromhex(pubkey)).format(
        compressed=False)[1:])[12:].hex() for parity in (2, 3)}


def builders(c, d):
    """[(pubkey, [(chain, address)])] of a topic's builders: the identities whose domain is
    proven (nip05.domain) and whose current version of it in view has all its URLs on that
    domain, the first BUILDERS kept, each with the addresses its version names (paid)."""
    found = []
    for row in c.execute(
            "select e.pubkey, e.tags, e.site, n.domain from events e indexed by events_shown"
            " join nip05 n on n.pubkey = e.pubkey and n.verified where e.d = ? and e.first is"
            " not null order by e.rowid", (d,)):
        if nip05.on(row["site"], row["domain"]):
            found.append((row["pubkey"], paid(json.loads(row["tags"]))))
            if len(found) == BUILDERS:
                break
    return found


def thing(e):
    """The thing a comment is on by its NIP-73 id (NIP-22's I) where it is one as nostr.external
    writes it (nostr.written), else None: what its use report's row names in place of a topic
    (kept), a ':' in it that no topic's name holds (NIP-54)."""
    return at if nostr.written(at := nostr.tag(e, "I")) else None


def payees(c, on, chain):
    """{address: (the builder's pubkey, {the tokens that pay it})} a payment on a chain may go to
    for a use of what a report is on. A topic's: the first builder naming one, with the tokens it
    names for it. A thing's (thing): each payTo its x402 listings name (gather.paid_at), no
    builder's key with it, as a listing has none, so its proof crosses nothing (settle)."""
    if ":" in on:
        return {a: (None, tokens) for a, tokens in gather.paid_at(c, on, chain).items()}
    out = {}
    for pubkey, named in builders(c, on):
        for at, address, token in named:
            if at == chain and out.setdefault(address, (pubkey, set()))[0] == pubkey and token:
                out[address][1].add(token)
    return out


def rpc(url, method, *params, timeout=TIMEOUT):
    """One JSON-RPC call's result, as chain.rpc makes it, but read as nip05 reads a domain: from
    an RPC the operator names, connected and answered whole within timeout, in MOST bytes. An
    answer cut short is an OSError, one too long or not JSON a ValueError, its error a
    RuntimeError."""
    at = urlsplit(url)
    how = http.client.HTTPSConnection if at.scheme == "https" else http.client.HTTPConnection
    try:
        asked = how(at.hostname, at.port, timeout=timeout)
        asked.connect()
        status, body = nip05.answered(asked, timeout, MOST, "POST", at.path or "/", json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}),
            {"Content-Type": "application/json", "User-Agent": "Vouch (proof)"})
    except http.client.HTTPException as e:
        raise OSError(f"{method}: {e}")
    if status != 200:
        raise OSError(f"{method}: HTTP {status}")
    if body is None:
        raise ValueError(f"{method}: an answer of over {MOST} bytes")
    out = json.loads(body)
    if not isinstance(out, dict):
        raise ValueError(f"{method}: not a JSON-RPC answer")
    if err := out.get("error"):
        raise RuntimeError(f"{method}: {err.get('message') if isinstance(err, dict) else err}")
    return out.get("result")


def prove(url, chain, tx, pubkey, payees, deep=0):
    """(the builder, what was paid) a transaction proves the reporter's use of, None when it
    proves none: the node at url is the chain's, the transaction succeeded, and either its sender
    is the reporter's address and its recipient one of payees' (a call), or its receipt holds an
    ERC-20 Transfer log (three topics) from the reporter's address to one of them, emitted by a
    token payees names for it. What was paid is (asset, amount): the chain's coin and the
    transaction's value where it is above zero, else the first such token and the sum of its logs;
    (None, 0) for a call that paid nothing. Raises where nothing is known yet: the RPC not
    answering (OSError, ValueError, RuntimeError), or the transaction fewer than deep blocks
    behind the head."""
    if int(rpc(url, "eth_chainId"), 16) != chain:
        raise RuntimeError(f"{url} is not chain {chain}'s RPC")
    if not (receipt := rpc(url, "eth_getTransactionReceipt", tx)) or int(receipt["status"], 16) != 1:
        return None
    if deep and int(rpc(url, "eth_blockNumber"), 16) - int(receipt["blockNumber"], 16) < deep:
        raise RuntimeError(f"{tx} is not {deep} blocks deep yet")
    me = addresses(pubkey)
    sent = rpc(url, "eth_getTransactionByHash", tx) or {}
    to = (sent.get("to") or "").lower()
    called = (sent.get("from") or "").lower() in me and to in payees
    if called and (value := int(sent.get("value") or "0x0", 16)):
        return payees[to][0], (asset(chain), value)
    sums = {}  # (token, payee) -> what its logs from the reporter to the payee sum to
    for log in receipt["logs"]:
        topics = log.get("topics") or []
        if len(topics) == 3 and topics[0] == TRANSFER and all(
                int(t, 16) < 2 ** 160 for t in topics[1:]):
            payer, payee = ("0x" + t[-40:].lower() for t in topics[1:])
            token = (log.get("address") or "").lower()
            if payer in me and payee in payees and token in payees[payee][1]:
                sums[token, payee] = sums.get((token, payee), 0) + int(log.get("data") or "0x0", 16)
    for (token, payee), amount in sums.items():
        if amount:
            return payees[payee][0], (asset(chain, token), amount)
    if called:
        return payees[to][0], (None, 0)
    return (payees[next(iter(sums))[1]][0], (None, 0)) if sums else None


def kept(c, e, topic):
    """A use report kept (store.accept): its row, unasked, and its identity's row of the topic,
    or of the thing (thing) it is on, with its counts (settle)."""
    chain, tx = parse(e)
    c.execute("insert into used (report, topic, pubkey, chain, tx) values (?, ?, ?, ?, ?)",
              (e["id"], topic, e["pubkey"], chain, tx))
    settle(c, topic, e["pubkey"])


def hidden(c, ids):
    """Each use report of these events, taken back (NIP-09), counted out: its identity's row of
    its topic made again, and, where it was proven, the rows its crossing moved."""
    for id in ids:
        if row := c.execute("select topic, pubkey, proof from used where report = ?",
                            (id,)).fetchone():
            settle(c, row["topic"], row["pubkey"], row["proof"] == 1)


def settle(c, topic, pubkey, cascade=False):
    """An identity's row of a topic made again of its reports in view (reporters), the topic's
    counts (uses) moved by what changed: it reports use; one of them is proven; one of them
    proves a payment (an amount above zero), the rest a call alone; and it is crossed, being paid
    there and having proved a payment to a builder other than every one it paid for this topic,
    on any topic; a payment to a listing names no builder (null), so it crosses nothing, as
    anyone lists a resource and pays it for gas alone (weight.seeds). With cascade its other
    topics' rows are made again too, where that last can have changed: a proof came or went."""
    rows = c.execute("select u.proof, u.builder, u.amount from used u join events e on e.id ="
                     " u.report where u.topic = ? and u.pubkey = ? and e.hidden_by is null",
                     (topic, pubkey)).fetchall()
    paid_to = {r["builder"] for r in rows if r["proof"] == 1 and r["amount"] != "0"}
    now = (int(bool(rows)), int(any(r["proof"] == 1 for r in rows)), int(bool(paid_to)),
           int(bool(paid_to) and bool(c.execute(
               "select 1 from used u join events e on e.id = u.report where u.pubkey = ? and"
               " u.proof = 1 and u.amount != '0' and e.hidden_by is null and u.builder not in (%s)"
               " limit 1" % ",".join("?" * len(paid_to)), (pubkey, *paid_to)).fetchone())))
    was = c.execute("select proven, paid, crossed from reporters where topic = ? and pubkey = ?",
                    (topic, pubkey)).fetchone()
    before = (1, *was) if was else (0, 0, 0, 0)
    if now != before:
        c.execute("delete from reporters where topic = ? and pubkey = ?", (topic, pubkey))
        if now[0]:
            c.execute("insert into reporters (topic, pubkey, proven, paid, crossed) values"
                      " (?, ?, ?, ?, ?)", (topic, pubkey, *now[1:]))
        c.execute("insert into uses (d, reporting, proven, paid, crossed) values (?, 0, 0, 0, 0)"
                  " on conflict (d) do nothing", (topic,))
        c.execute("update uses set reporting = reporting + ?, proven = proven + ?, paid = paid +"
                  " ?, crossed = crossed + ? where d = ?",
                  (*(a - b for a, b in zip(now, before)), topic))
    if cascade:
        for (other,) in c.execute("select topic from reporters where pubkey = ? and topic != ?"
                                  " and paid = 1", (pubkey, topic)).fetchall():
            settle(c, other, pubkey)


def counts(c, d):
    """A topic's use counts as its row keeps them (settle): the identities reporting use, how
    many of them with a proof (proven), how many of those with a payment (paid), the rest a
    call alone, and how many of the paid proved use of another builder's product too."""
    row = c.execute("select reporting, proven, paid, crossed from uses where d = ?",
                    (d,)).fetchone()
    return dict(zip(("reporting", "proven", "paid", "crossed"), row or (0, 0, 0, 0)))


def resettle(c):
    """Every identity's row of each topic, and each topic's counts, made again of the reports
    (db.init), where a store from before kept no payment with a proof."""
    c.execute("delete from reporters")
    c.execute("delete from uses")
    for row in c.execute("select distinct topic, pubkey from used").fetchall():
        settle(c, *row)


def due(c, now, chains):
    """The report to ask a chain of next: its row, the longest kept first, one whose chain has an
    RPC (chains), is not hidden and was not asked within RETRY, and whose transaction no report
    kept before it undecided names too, so the first kept that holds is the one proved; else the
    seconds till one is due, None when none waits."""
    where = ("u.proof is null and u.tx is not null and u.tries < ? and u.chain in (%s) and exists"
             " (select 1 from events e where e.id = u.report and e.hidden_by is null)"
             % ",".join("?" * len(chains)))
    row = c.execute(
        f"select u.* from used u where {where} and (u.checked is null or u.checked + ? <= ?)"
        " and not exists (select 1 from used o where o.chain = u.chain and o.tx = u.tx and"
        " o.rowid < u.rowid and o.proof is null and o.tries < ? and exists (select 1 from"
        " events oe where oe.id = o.report and oe.hidden_by is null)) order by u.rowid limit 1",
        (TRIES, *chains, RETRY, now, TRIES)).fetchone()
    if row:
        return dict(row)
    (soon,) = c.execute(f"select min(u.checked) from used u where {where}",
                        (TRIES, *chains)).fetchone()
    return None if soon is None else soon + RETRY - now


PROVED = ("insert or ignore into proved (report, topic, pubkey, asset, amount, at) values (?, ?,"
          " ?, ?, ?, max(?, coalesce((select max(at) from proved), 0)))")  # a proof as the ledger
# reads it, at the time kept and never before a proof kept before (keep, reprove)


def keep(c, report, proof, builder, now, paid=(None, 0)):
    """What a chain said of a report, at now: proof 1, the builder and what was paid (an asset,
    an amount: prove), 0, or None where it could not say (tried once more, asked again RETRY
    after). A transaction a report proved already proves no other: a second that holds is not
    proven. The topic's counts follow."""
    row = c.execute("select topic, pubkey, chain, tx from used where report = ?",
                    (report,)).fetchone()
    if proof and c.execute("select 1 from used where chain = ? and tx = ? and proof = 1",
                           (row["chain"], row["tx"])).fetchone():
        proof, builder = 0, None
    asset, amount = paid if proof else (None, 0)
    c.execute("update used set proof = ?, builder = ?, asset = ?, amount = ?, checked = ?,"
              " tries = tries + 1 where report = ?",
              (proof, builder if proof else None, asset, str(amount), int(now), report))
    if proof:
        c.execute(PROVED, (report, row["topic"], row["pubkey"], asset, str(amount), int(now)))
    settle(c, row["topic"], row["pubkey"], bool(proof))


def state(c, id):
    """Where a use report stands (the proof call): its topic, or thing, reporter, the chain and
    transaction it names (None for a claim), its proof's word (proofs), the builder it proved use
    of, what was paid (the asset, None for a call alone, and the amount in its smallest unit, as
    a number text), when it was last asked and how many times; None when it is no use report
    kept."""
    if (row := c.execute("select * from used where report = ?", (id,)).fetchone()) is None:
        return None
    return {"report": id, ("thing" if ":" in row["topic"] else "topic"): row["topic"],
            "identity": row["pubkey"], "chain": row["chain"], "tx": row["tx"],
            "proof": proofs(c, [id])[id], "builder": row["builder"], "asset": row["asset"],
            "amount": row["amount"], "checked": row["checked"], "tries": row["tries"]}


def proofs(c, ids):
    """{id: where its proof stands, a word} of each of ids that is a use report kept: claim, it
    names no transaction; waiting, not yet asked of its chain; paid, a payment proven; proven, a
    call alone, nothing paid; not, its transaction proves neither."""
    return {r["report"]: "claim" if r["tx"] is None else "waiting" if r["proof"] is None else
            "not" if not r["proof"] else "proven" if r["amount"] == "0" else "paid"
            for r in c.execute("select report, tx, proof, amount from used where report in (%s)"
                               % ",".join("?" * len(ids)), ids)}


def reuse(c):
    """The rows of the use reports kept, made of the comments kept, a store's from before
    them (db.init)."""
    for row in c.execute("select e.* from events e join tags t on t.event = e.id where t.name ="
                         " 't' and t.value = ? and e.kind = 1111 order by e.rowid", (TAG,)).fetchall():
        e = {"id": row["id"], "pubkey": row["pubkey"], "kind": row["kind"],
             "tags": json.loads(row["tags"])}
        if (on := row["topic"] or thing(e)) and not c.execute(
                "select 1 from used where report = ?", (row["id"],)).fetchone():
            kept(c, e, on)


def reprove(c):
    """The rows of the use reports proved, made of the reports' own where a store from before
    them has none (db.init), in the order they were asked."""
    for row in c.execute("select report, topic, pubkey, asset, amount, checked from used where"
                         " proof = 1 order by checked, rowid").fetchall():
        c.execute(PROVED, tuple(row))
