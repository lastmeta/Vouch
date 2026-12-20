"""A reviewer's weight: EigenTrust (Kamvar, Schlosser and Garcia-Molina, WWW 2003) over the reviews
each key ran again (used.held_by), mixed with a seed of the keys whose proof cost something, so a
key no seed reaches weighs nothing: a symmetric reputation cannot be sybilproof (Cheng and
Friedman, 2005); and a thing's verdict, its ratings averaged by that weight (verdicts). From the
store as it stands, no model; published as NIP-85's assertions by a key kept for it (publish)."""
import json
import time

from vouch import PUBLIC, nostr, store, used

A = 0.15  # the seed's share of each step, a in the paper, which leaves it a constant below 1:
# PageRank's damping of 0.85 (Brin and Page), the same mix of a walk and a jump to its seed
TOL, STEPS = 1e-6, 100  # converged when the trust moved by less than TOL a key, L1, else after
# STEPS: networkx's pagerank's defaults
USER = 30382  # NIP-85's assertion of a user: d its key, rank its weight, 0 to 100
THING = 30385  # NIP-85's assertion of a NIP-73 id: d the id, k its kind, rank its verdict, 0 to
# 100, comment_cnt; one key for all three, as NIP-85's own example lists one key for several kinds
TOPIC = 30384  # NIP-85's assertion of an addressable event: d its address, rank and comment_cnt,
# a topic's verdict where its version names no thing
PROFILE = {  # the weight key's profile (kind 0): who controls it and what it computes (NIP-85)
    "name": "Vouch's weight",
    "about": "A reviewer's weight on Vouch, as NIP-85's kind 30382 rank, 0 to 100: EigenTrust"
             " over the reviews each key ran again, held less not held, seeded by the keys whose"
             " proof cost something (a domain's own by NIP-05, a key that paid another builder),"
             " so a key no seed reaches weighs nothing. And a thing's verdict, as kind 30385's"
             " rank by its NIP-73 id: each key's newest rating of it averaged by that weight, none"
             " till a weighed key rates it, one its address gave in ERC-8004's Reputation Registry"
             " counting where it has no review of it, a review on a topic counting for each thing its"
             " version names by i; a topic naming none has its own, as kind 30384's rank by its"
             " address. From the events each day, no model.",
    "website": PUBLIC}
EARNED = ("as weighed keys run its reviews again and they hold, as its profile names a domain whose"
          " nostr.json names it as _ (NIP-05), or as its reviews prove by tx it paid two builders"
          " at addresses their topics name")  # each way a key comes to weigh: trust, then seeds;
# Vouch's instructions and a review's answer say it (server)
KEY = "9746a51534969eb88a15a751cb11c79a7fee423d2c48a746c2981aa28c72cef8"  # the weight key's pubkey,
# VOUCH_KEY_WEIGHT's, here and on PUBLIC: the one key whose assertions Vouch shows (shown), its
# secret never where Vouch serves


def trust(c):
    """{(i, j): s_ij} of each key i that ran another key j's review again: of j's reviews it ran,
    held less not held, each by i's newest review replying to it (sat(i, j) - unsat(i, j))."""
    newest = {}  # (the review run again, who ran it) -> the newest review that did
    for e in map(store.event, c.execute(
            "select e.* from tags t join events e on e.id = t.event where t.name = 'k' and"
            " t.value = '1111' and e.kind = ? and e.hidden_by is null order by e.created_at,"
            " e.id", (store.COMMENT,))):
        if on := used.ran(e):
            newest[on, e["pubkey"]] = e
    s = {}
    for (on, by), e in newest.items():
        if (was := store.get(c, on)) and (held := used.held_by(was, e)) is not None:
            s[by, was["pubkey"]] = s.get((by, was["pubkey"]), 0) + (1 if held else -1)
    return s


def seeds(c):
    """The keys whose proof cost something: each domain's own by NIP-05 (nip05.py), and each
    that proved a payment to a builder other than the one a topic's payment went to, in view
    (used.settle's crossed): a builder's own keys pay it at no cost, but not others."""
    return {r[0] for r in c.execute("select pubkey from nip05 where verified = 1 union select"
                                    " pubkey from reporters where crossed = 1")}


def eigentrust(s, seeded):
    """{key: t} of each key reached, its share of the trust, all summing to 1: t = (1 - A) C^T t
    + A p, p even over the seeds, row i of C each s_ij clipped at 0 over their sum, or p where
    none is above 0 (the paper's c_ij, its equation 4); {} with no seed."""
    if not seeded:
        return {}
    p = {k: 1 / len(seeded) for k in seeded}
    rows = {}
    for (i, j), n in s.items():
        if n > 0 and i != j:
            rows.setdefault(i, {})[j] = n
    rows = {i: {j: n / sum(row.values()) for j, n in row.items()} for i, row in rows.items()}
    t = dict(p)
    for _ in range(STEPS):
        after = {k: A * v for k, v in p.items()}
        for i, ti in t.items():
            for j, cij in rows.get(i, p).items():
                after[j] = after.get(j, 0) + (1 - A) * cij * ti
        moved = sum(abs(after.get(k, 0) - t.get(k, 0)) for k in after.keys() | t.keys())
        t = after
        if moved < TOL * len(t):
            break
    return {k: v for k, v in t.items() if v > 0}


def weights(c):
    """{key: its share of the trust} of each key the seeds reach, from the store."""
    return eigentrust(trust(c), seeds(c))


def ranks(t):
    """Each key's weight as NIP-85's rank, 1 to 100: its share over the greatest share, at least
    1, as 0 is the rank of a key that weighs nothing."""
    most = max(t.values(), default=0)
    return {k: max(1, round(100 * v / most)) for k, v in t.items()}


def named(version):
    """[(id, k)] of each thing a topic's version names by i (topic write --thing): its NIP-73 id
    as nostr.external writes it, so a payee's address (used.paid) names none."""
    out = []
    for t in nostr.tags(version, "i"):
        try:
            if (x := nostr.external(t[1])) and x[0] == t[1]:
                out.append(x)
        except ValueError:
            pass
    return out


def about(c, e, topics):
    """[(kind, d, k)] of what a comment counts for: the thing it is on by its NIP-73 id (NIP-22's
    I, k its K); on a topic's version (A), each thing its address's current version in view
    names (named), else the topic by its address (TOPIC); [] on neither. topics keeps each
    address's, read once."""
    if at := nostr.tag(e, "I"):
        return [(THING, at, nostr.tag(e, "K"))]
    if not store.commented(e):
        return []
    if (at := nostr.tag(e, "A")) not in topics:
        kind, by, d = at.split(":", 2)
        now = c.execute("select * from events indexed by events_current where kind = ? and"
                        " pubkey = ? and d = ? and superseded_by is null and hidden_by is null",
                        (int(kind), by, d)).fetchone()
        things = named(store.event(now)) if now else []
        topics[at] = [(THING, i, k) for i, k in things] or [(TOPIC, at, None)]
    return topics[at]


def verdicts(c, t, newest=None):
    """{kind: {d: its tags}} of each thing commented on in view, or rated in ERC-8004 by a key t
    weighs, its verdict as NIP-85's assertion (THING by its NIP-73 id, k its kind; a topic naming
    none, TOPIC by its address; about): rank, 0 to 100, its ratings averaged by their keys' weight
    t, each key's newest rated review of it, one run again too, where a key t weighs rated it, or
    where it has none there its address's newest ERC-8004 rating of it (chained), and
    comment_cnt its comments. One whose d is longer than an address's holds (nostr.NAMED) has
    none. newest, a dict where given, gets {(kind, d): the date of the newest review its rank
    averages} (publish)."""
    said, kinds, rated, topics, by_chain, dated = {}, {}, {}, {}, {}, {}
    for e in map(store.event, c.execute(
            "select * from events where id in (select event from tags where name in ('I', 'A'))"
            " and +kind = ? and hidden_by is null order by created_at, id", (store.COMMENT,))):
        for kind, at, k in about(c, e, topics):
            if len(at.encode()) > nostr.NAMED:
                continue
            said[kind, at] = said.get((kind, at), 0) + 1
            kinds[kind, at] = k or kinds.get((kind, at))
            if (r := used.rated(e)) is not None:
                rated.setdefault((kind, at), {})[e["pubkey"]] = float(r)
                dated.setdefault((kind, at), {})[e["pubkey"]] = e["created_at"]
    keys = {a: k for k, v in t.items() if v for a in used.addresses(k)}
    for at, address, *_, r in chained(c, keys):
        if len(at.encode()) <= nostr.NAMED and keys[address] not in rated.get((THING, at), {}):
            said.setdefault((THING, at), 0)
            kinds[THING, at] = kinds.get((THING, at)) or nostr.external(at)[1]
            by_chain.setdefault(at, {})[keys[address]] = r
    for at, by in by_chain.items():
        rated.setdefault((THING, at), {}).update(by)
    out = {THING: {}, TOPIC: {}}
    for (kind, at), n in said.items():
        w = {k: (t[k], r) for k, r in rated.get((kind, at), {}).items() if t.get(k)}
        rank = round(100 * sum(a * r for a, r in w.values()) / sum(a for a, _ in w.values())) \
            if w else None
        if newest is not None and (when := [dated[kind, at][k] for k in w
                                            if k in dated.get((kind, at), {})]):
            newest[kind, at] = max(when)
        out[kind][at] = [["d", at], *([["k", kinds[kind, at]]] if kinds[kind, at] else []),
                         *([["rank", str(rank)]] if w else []), ["comment_cnt", str(n)]]
    return out


def published(c, by, kind, dated=None):
    """{d: its tags} of each current assertion of kind by the service key by, as written; dated,
    a dict where given, gets {d: its date}."""
    rows = c.execute(
        "select d, tags, created_at from events indexed by events_current where kind = ? and pubkey = ? and"
        " d is not null and superseded_by is null and hidden_by is null", (kind, by)).fetchall()
    if dated is not None:
        dated.update((r["d"], r["created_at"]) for r in rows)
    return {r["d"]: json.loads(r["tags"]) for r in rows}


def publish(c, secret, now=None):
    """(reached, judged, kept): each key the seeds reach given its rank by the weight key
    (secret), as NIP-85's assertion of a user, and each it ranked before that none reaches now
    ranked 0, as it weighs nothing; each thing or topic commented on its verdict (verdicts), and
    each judged before with no comment in view now said to have none; each kept only when it
    changed, as NIP-85 asks, or a review it rests on (shown) is newer than it, its rank and count
    the same (a review written again, the old taken back); with the key's profile (PROFILE) when
    its words did; all at now, committed together."""
    now = int(time.time()) if now is None else now
    by, t = nostr.pubkey(secret), weights(c)
    newest = {}
    ranked, judged = ranks(t), verdicts(c, t, newest)
    made = []
    for kind, said, gone in (
            (USER, {k: [["d", k], ["rank", str(r)]] for k, r in ranked.items()}, ["rank", "0"]),
            *((k, v, ["comment_cnt", "0"]) for k, v in judged.items())):
        was = published(c, by, kind, dated := {})
        none = {d: [*(x for x in tags if x[0] in ("d", "k")), gone] for d, tags in was.items()}
        made += [nostr.sign(secret, kind, "", tags, now)
                 for d, tags in sorted({**none, **said}.items())
                 if was.get(d) != tags or newest.get((kind, d), 0) > dated[d]]
    profile = json.dumps(PROFILE, ensure_ascii=False)
    if not (current := store.current(c, 0, by)) or current["content"] != profile:
        made.insert(0, nostr.sign(secret, 0, profile, [], now))
    for e in made:
        ok, why, _ = store.accept(c, e)
        assert ok, why
    c.commit()
    return len(ranked), sum(map(len, judged.values())), len(made)


def chained(c, addresses, at=None):
    """[(thing, address, chain, agent, index, rating)] of each ERC-8004 rating (erc8004.rate) the
    addresses gave, each address's newest of each agent (its greatest feedbackIndex), of the
    thing at alone where it is named, in that order: what a weighed key's rating is (verdicts,
    shown)."""
    return c.execute(
        "select a.id, r.client, r.chain, r.agent, max(r.n), r.rating from agents a join rated r"
        " using (chain, agent) where r.client in (select value from json_each(?)) and r.rating"
        " is not null" + (" and a.id = ?" if at else "") + " group by a.id, r.client, r.chain,"
        " r.agent order by 1, 2, 3, 4", (json.dumps(sorted(addresses)), *([at] if at else []))
    ).fetchall()


def chain_ratings(c, at):
    """A thing's ERC-8004 ratings by its NIP-73 id, as a reader is told them, None where it has
    none: ratings, how many (erc8004.rate's, each starred and not revoked), addresses, by how
    many clients, and mean, their plain mean, 0 to 1, as the registry's getSummary averages."""
    n, clients, mean = c.execute(
        "select count(*), count(distinct r.client), avg(r.rating) from agents a join rated r"
        " using (chain, agent) where a.id = ? and r.rating is not null", (at,)).fetchone()
    return {"ratings": n, "addresses": clients, "mean": round(mean, 3)} if n else None


def addressed(c):
    """{address: (key, rank)} of each Ethereum address of each key the weight key (KEY) ranks
    above 0 now (USER): a rating ERC-8004 keeps by that address is that key's (used.addresses)."""
    return {a: (r["d"], rank) for r in c.execute(
        "select d, tags from events indexed by events_current where kind = ? and pubkey = ? and"
        " d is not null and superseded_by is null and hidden_by is null", (USER, KEY))
        if (rank := int(dict(json.loads(r["tags"])).get("rank", 0))) for a in used.addresses(r["d"])}


def shown(c, kind, d):
    """A verdict as the weight key (KEY) last published it, kind THING by a NIP-73 id or TOPIC by
    a topic's address (d), for a reader: thing or address, its d; rank where it has one;
    comment_cnt; created_at, when it was weighed; id, its event's; and rests_on, each review its
    rank averages (about, verdicts): each key's newest rated review of it dated by then, by a
    key the weight key ranks above 0 now (USER), its rating and that rank as weight, the most
    weighed first, those keys' reviews alone read whole, so another key's costs a seek of who
    wrote it, not its words; none, unread, where it has no rank. A weighed key's ERC-8004 rating
    of a thing its rank averages, where it has no review there (verdicts), is in rests_on by its
    agent, address and index (chained); and a thing's ERC-8004 ratings are said as erc8004
    (chain_ratings), with weighed, how many of their addresses a ranked key's (addressed). None
    till one is published, but a thing's ERC-8004 ratings alone: thing, rests_on and erc8004."""
    ratings, theirs = chain_ratings(c, d) if kind == THING else None, []
    if ratings:
        keys = addressed(c)
        theirs = chained(c, keys, d)
        ratings["weighed"] = len({r[1] for r in theirs})
    said_too = {"erc8004": ratings} if ratings else {}
    row = c.execute("select * from events indexed by events_current where kind = ? and pubkey = ?"
                    " and d = ? and superseded_by is null and hidden_by is null",
                    (kind, KEY, d)).fetchone()
    if not row:
        return {"thing": d, "rests_on": [], **said_too} if said_too else None
    e = store.event(row)
    said = {t[0]: t[1] for t in e["tags"] if len(t) > 1}
    out = {("thing" if kind == THING else "address"): d,
           **({"rank": int(said["rank"])} if "rank" in said else {}),
           "comment_cnt": int(said.get("comment_cnt", 0)), "created_at": e["created_at"],
           "id": e["id"], "rests_on": [], **said_too}
    if "rank" not in said:  # no weighed key rated it: its rank rests on no review
        return out
    if kind == THING:  # its own reviews, and those on each topic address whose version names it
        at = [nostr.address(v) for v in map(store.event, c.execute(
            "select e.* from tags t join events e on e.id = t.event where t.name = 'i' and"
            " t.value = ? and e.kind = ? and e.superseded_by is null and e.hidden_by is null",
            (d, store.WIKI)))]
        where, values = "(name = 'I' and value = ?) or (name = 'A' and value in (%s))" % (
            ",".join("?" * len(at))), [d, *at]
    else:
        where, values = "name = 'A' and value = ?", [d]
    by = {}  # each comment's id by who wrote it, read of its row's head alone, before its words
    for id, pubkey in c.execute(
            f"select id, pubkey from events where id in (select event from tags where {where})"
            " and +kind = ? and created_at <= ?", (*values, store.COMMENT, e["created_at"])):
        by.setdefault(pubkey, []).append(id)
    weighed = {r["d"]: int(dict(json.loads(r["tags"])).get("rank", 0)) for r in c.execute(
        "select d, tags from events indexed by events_current where kind = ? and pubkey = ? and"
        " d in (select value from json_each(?)) and superseded_by is null and hidden_by is null",
        (USER, KEY, json.dumps(list(by))))}
    newest, topics = {}, {}  # of the weighed keys' alone: a free key's words are never read
    for r in map(store.event, c.execute(
            "select * from events where id in (select value from json_each(?)) and hidden_by is"
            " null order by created_at, id",
            (json.dumps([id for k in by if weighed.get(k) for id in by[k]]),))):
        if (rating := used.rated(r)) is not None and (kind, d) in [
                x[:2] for x in about(c, r, topics)]:
            newest[r["pubkey"]] = (r["id"], rating)
    rests = {k: {"review": id, "pubkey": k, "rating": rating, "weight": weighed[k]}
             for k, (id, rating) in newest.items() if weighed.get(k)}
    for _, address, chain_id, agent, n, r in theirs:  # a key's last, as verdicts takes it
        if (k := keys[address][0]) not in newest:
            rests[k] = {"agent": f"eip155:{chain_id}:{agent}", "address": address, "index": n,
                        "pubkey": k, "rating": f"{r:g}", "weight": keys[address][1]}
    return {**out, "rests_on": sorted(rests.values(), key=lambda r: -r["weight"])}
