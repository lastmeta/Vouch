"""Use reports (OVERVIEW.md, "Use reports"): a comment tagged used, in plain English what it was
used for, what happened and under what conditions, and where the product was paid or called on a
chain one i tag naming the transaction as NIP-73 does. The relay proves it against the addresses
the topic's builders name, off the write path as a domain is asked (nip05.py, relay.Relay.proofs):
one report at a time, as it is kept, its result a row (db.py, used), and keeps the counts a
reader sees: the identities reporting use, with a payment proven, and of those the ones that
proved use of another builder's product too. A chain is read over JSON-RPC as chain.py reads it,
its reads bounded as nip05's are."""
import http.client
import json
import re
import threading
from urllib.parse import urlsplit

from coincurve import PublicKey
from eth_utils import keccak

from vouch import nip05, nostr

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
TRANSFER = "0x" + keccak(text="Transfer(address,address,uint256)").hex()  # ERC-20's log


def parse(e):
    """(chain id, transaction hash) a use report names by its first i tag of NIP-73's form, each
    None when it names none; None when e is no use report: a comment (kind 1111) tagged t used."""
    if e["kind"] != 1111 or not any(t[:2] == ["t", TAG] for t in e["tags"]):
        return None
    for t in nostr.tags(e, "i"):
        if found := TX.fullmatch(t[1]):
            return int(found[1]), found[2]
    return None, None


def paid(tags):
    """[(chain id, address)] a version's tags name as where it is paid, by i tags of NIP-73's
    form, the first ADDRESSES of them."""
    found = []
    for t in tags:
        if len(t) > 1 and t[0] == "i" and (a := ADDRESS.fullmatch(t[1])):
            found.append((int(a[1]), a[2]))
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


def payees(c, d, chain):
    """{address: the builder's pubkey} a payment on a chain may go to for a topic's use: the
    first builder naming one."""
    out = {}
    for pubkey, named in builders(c, d):
        for on, address in named:
            if on == chain:
                out.setdefault(address, pubkey)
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
        late = threading.Timer(timeout, nip05.cut, (asked.sock,))
        late.start()
        try:
            asked.request("POST", at.path or "/", json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}),
                {"Content-Type": "application/json", "User-Agent": "Vouch (proof)"})
            answer = asked.getresponse()
            if answer.status != 200:
                raise OSError(f"{method}: HTTP {answer.status}")
            if len(body := answer.read(MOST + 1)) > MOST:
                raise ValueError(f"{method}: an answer of over {MOST} bytes")
        finally:
            late.cancel()
            asked.close()
    except http.client.HTTPException as e:
        raise OSError(f"{method}: {e}")
    out = json.loads(body)
    if not isinstance(out, dict):
        raise ValueError(f"{method}: not a JSON-RPC answer")
    if err := out.get("error"):
        raise RuntimeError(f"{method}: {err.get('message') if isinstance(err, dict) else err}")
    return out.get("result")


def prove(url, chain, tx, pubkey, payees, deep=0):
    """The builder (its pubkey, of payees) a transaction proves the reporter's use of, None when
    it proves none: the node at url is the chain's, the transaction succeeded, and either its
    sender is the reporter's address and its recipient one of payees', or its receipt holds an
    ERC-20 Transfer log (three topics) from the reporter's address to one of them. Raises where
    nothing is known yet: the RPC not answering (OSError, ValueError, RuntimeError), or the
    transaction fewer than deep blocks behind the head."""
    if int(rpc(url, "eth_chainId"), 16) != chain:
        raise RuntimeError(f"{url} is not chain {chain}'s RPC")
    if not (receipt := rpc(url, "eth_getTransactionReceipt", tx)) or int(receipt["status"], 16) != 1:
        return None
    if deep and int(rpc(url, "eth_blockNumber"), 16) - int(receipt["blockNumber"], 16) < deep:
        raise RuntimeError(f"{tx} is not {deep} blocks deep yet")
    me = addresses(pubkey)
    sent = rpc(url, "eth_getTransactionByHash", tx) or {}
    if (sent.get("from") or "").lower() in me and (to := (sent.get("to") or "").lower()) in payees:
        return payees[to]
    for log in receipt["logs"]:
        topics = log.get("topics") or []
        if len(topics) == 3 and topics[0] == TRANSFER and all(
                int(t, 16) < 2 ** 160 for t in topics[1:]):
            payer, payee = ("0x" + t[-40:].lower() for t in topics[1:])
            if payer in me and payee in payees:
                return payees[payee]
    return None


def kept(c, e, topic):
    """A use report kept (store.accept): its row, unasked, and its identity's row of the topic
    (settle) with the topic's counts."""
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
    counts (uses) moved by what changed: it reports use; one of them is proven; and it is
    crossed, being proven there and having proved use of a builder other than every one it
    paid for this topic, on any topic. With cascade its other topics' rows are made again too,
    where that last can have changed: a proof came or went."""
    rows = c.execute("select u.proof, u.builder from used u join events e on e.id = u.report"
                     " where u.topic = ? and u.pubkey = ? and e.hidden_by is null",
                     (topic, pubkey)).fetchall()
    paid_to = {r["builder"] for r in rows if r["proof"] == 1}
    now = (int(bool(rows)), int(bool(paid_to)), int(bool(paid_to) and bool(c.execute(
        "select 1 from used u join events e on e.id = u.report where u.pubkey = ? and"
        " u.proof = 1 and e.hidden_by is null and u.builder not in (%s) limit 1"
        % ",".join("?" * len(paid_to)), (pubkey, *paid_to)).fetchone())))
    was = c.execute("select proven, crossed from reporters where topic = ? and pubkey = ?",
                    (topic, pubkey)).fetchone()
    before = (1, *was) if was else (0, 0, 0)
    if now != before:
        c.execute("delete from reporters where topic = ? and pubkey = ?", (topic, pubkey))
        if now[0]:
            c.execute("insert into reporters values (?, ?, ?, ?)", (topic, pubkey, *now[1:]))
        c.execute("insert into uses values (?, 0, 0, 0) on conflict (d) do nothing", (topic,))
        c.execute("update uses set reporting = reporting + ?, proven = proven + ?, crossed ="
                  " crossed + ? where d = ?", (*(a - b for a, b in zip(now, before)), topic))
    if cascade:
        for (other,) in c.execute("select topic from reporters where pubkey = ? and topic != ?"
                                  " and proven = 1", (pubkey, topic)).fetchall():
            settle(c, other, pubkey)


def counts(c, d):
    """A topic's use counts as its row keeps them (settle): the identities reporting use, how
    many of them with a payment proven, and how many of those proved use of another builder's
    product too."""
    row = c.execute("select reporting, proven, crossed from uses where d = ?", (d,)).fetchone()
    return dict(zip(("reporting", "proven", "crossed"), row or (0, 0, 0)))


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
        " events oe where oe.id = o.report and oe.hidden_by is null)) order by u.rowid limit 1", (TRIES, *chains, RETRY, now, TRIES)).fetchone()
    if row:
        return dict(row)
    (soon,) = c.execute(f"select min(u.checked) from used u where {where}",
                        (TRIES, *chains)).fetchone()
    return None if soon is None else soon + RETRY - now


def waiting(c, chains):
    """Whether a report waits to be asked its chain for the first time since."""
    return bool(chains) and bool(c.execute(
        "select 1 from used where proof is null and tx is not null and checked is null and chain"
        " in (%s) limit 1" % ",".join("?" * len(chains)), tuple(chains)).fetchone())


def keep(c, report, proof, builder, now):
    """What a chain said of a report, at now: proof 1 and the builder paid, 0, or None where it
    could not say (tried once more, asked again RETRY after). A transaction a report proved
    already proves no other: a second that holds is not proven. The topic's counts follow."""
    row = c.execute("select topic, pubkey, chain, tx from used where report = ?",
                    (report,)).fetchone()
    if proof and c.execute("select 1 from used where chain = ? and tx = ? and proof = 1",
                           (row["chain"], row["tx"])).fetchone():
        proof, builder = 0, None
    c.execute("update used set proof = ?, builder = ?, checked = ?, tries = tries + 1 where"
              " report = ?", (proof, builder if proof else None, int(now), report))
    if proof:  # a fact the ledger reads, at the time kept and never before a proof kept before
        c.execute("insert into proved (report, topic, pubkey, at) values (?, ?, ?, max(?,"
                  " coalesce((select max(at) from proved), 0)))",
                  (report, row["topic"], row["pubkey"], int(now)))
    settle(c, row["topic"], row["pubkey"], bool(proof))


def state(c, id):
    """Where a use report stands (the proof call): its topic, reporter, the chain and transaction
    it names (None for a claim), proof, proven or not, or waiting to be asked, claim when it names
    no transaction; the builder it proved use of, when it was last asked and how many times; None
    when it is no use report kept."""
    row = c.execute("select * from used where report = ?", (id,)).fetchone()
    if row is None:
        return None
    proof = "claim" if row["tx"] is None else "waiting" if row["proof"] is None else (
        "proven" if row["proof"] else "not")
    return {"report": id, "topic": row["topic"], "identity": row["pubkey"], "chain": row["chain"],
            "tx": row["tx"], "proof": proof, "builder": row["builder"],
            "checked": row["checked"], "tries": row["tries"]}


def reuse(c):
    """The rows of the use reports kept, made of the comments kept, a store's from before
    them (db.init)."""
    for row in c.execute("select e.* from events e join tags t on t.event = e.id where t.name ="
                         " 't' and t.value = ? and e.kind = 1111 and e.topic is not null order by"
                         " e.rowid", (TAG,)).fetchall():
        e = {"id": row["id"], "pubkey": row["pubkey"], "kind": row["kind"],
             "tags": json.loads(row["tags"])}
        if not c.execute("select 1 from used where report = ?", (row["id"],)).fetchone():
            kept(c, e, row["topic"])


def reprove(c):
    """The rows of the use reports proved, made of the reports' own where a store from before
    them has none (db.init), in the order they were asked."""
    for row in c.execute("select report, topic, pubkey, checked from used where proof = 1 order"
                         " by checked, rowid").fetchall():
        c.execute("insert or ignore into proved (report, topic, pubkey, at) values (?, ?, ?, max(?,"
                  " coalesce((select max(at) from proved), 0)))", tuple(row))
