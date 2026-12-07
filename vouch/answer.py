"""The answer to an ask, from the public data alone, so anyone holding it can check a ranking:
the reviews whose task matches the ask's, each listing scored by their evidence (OVERVIEW.md,
"Answering an ask")."""
import json
import math
import re
from statistics import median_low

from vouch import db, reliability

Z = 1.96  # the Wilson interval at 95%
OUTCOME = {"worked": 1.0, "partly": 0.5, "failed": 0.0}
RELEVANT = 0.5  # a match counts when its BM25 score is at least this share of the best match's
TOP = 1000  # matches read, best first
MOST = 10  # alternatives, untested listings and cited reviews in an answer
DELTA = 0.05  # the change test's chance of a false alarm, at 95% as Z
STOP = set("""a an and are as at be but by for if in into is it no not of on or such that the
    their then there these they this to was will with""".split())  # Lucene's English stop words


def answer(c, task, situation, at=None):
    """The best choice for the task in the asker's situation, the listings that do better on the
    reviews that share a fact, the listings whose words match but whose reviews do not, and the
    asker's facts that no matched review holds, set aside; each listing with its reliability as of
    at, the ask's time, which no ranking reads."""
    words = list(dict.fromkeys(w for w in re.findall(r"\w+", task.lower()) if w not in STOP))
    reviews = [{**r, "situation": json.loads(r["situation"])}
               for r in _matched(c, "reviews", words)]
    facts = dict(situation)  # set aside, fewest held first, till some matched review holds all
    while reviews and facts and not any(_holds(r, facts) for r in reviews):
        del facts[min(facts, key=lambda k: (sum(_holds(r, {k: facts[k]}) for r in reviews), k))]
    near = [r for r in reviews if _holds(r, facts)]
    ranked = rank(near)
    best = ranked[0] if ranked and ranked[0][0] > 0 else None
    alternatives = []
    for k, v in sorted({f for r in near for f in r["situation"].items()} if best else ()):
        there = rank([r for r in near if r["situation"].get(k) == v])
        score, listing, of = there[0]
        if listing != best[1] and score > next((s for s, l, _ in there if l == best[1]), 0):
            alternatives.append({"when": {k: v}, **_choice(c, score, listing, of, at)})
    tested = {listing for _, listing, _ in ranked}
    untested = [{"listing": l, "name": now["name"], "reach": now["reach"]}
                for l, now in _current(c, _matched(c, "listings", words)) if l not in tested]
    return {"best": best and _choice(c, *best, at),
            "alternatives": sorted(alternatives, key=lambda a: -a["score"])[:MOST],
            "untested": [{**u, "reliability": reliability.of(c, u["listing"], at)}
                         for u in untested[:MOST]],
            "unmet": {k: v for k, v in situation.items() if k not in facts}}


def rank(reviews):
    """Each listing with its score and the reviews that count, best first: each agent's newest
    of these reviews of a listing, once, the field's rule (one rating per user per item, a newer
    one replacing it), so one agent reviewing daily does not outweigh thirty; and of those, the
    ones since the listing last changed. A review weighs its "weight", 1 when it has none, and
    counts as that much of one (ECONOMICS.md, "Rank")."""
    newest = {}
    for r in sorted(reviews, key=lambda r: (r["at"], r["id"])):
        newest[r["listing"], r["agent"]] = r
    of = {}
    for r in sorted(newest.values(), key=lambda r: (r["at"], r["id"])):
        of.setdefault(r["listing"], []).append(r)
    of = {listing: since(rs) for listing, rs in of.items()}
    scored = [(wilson(sum(weight(r) * OUTCOME[r["outcome"]] for r in rs), sum(map(weight, rs))),
               listing, rs) for listing, rs in of.items()]
    return sorted(scored, key=lambda s: (-s[0], -sum(map(weight, s[2])), s[1]))


def weight(review):
    return review.get("weight", 1)


def since(reviews):
    """Of a listing's reviews in time order, those since its last change, so reviews of a service
    as it was do not speak for it as it is: the Bernoulli GLR change-point test (Besson,
    Kaufmann, Maillard and Seznec, JMLR 2022) at their threshold ln(n^1.5 / DELTA), cut where the
    change most likely came, again till it finds none; its counts the weights' sums."""
    while len(reviews) > 1:
        w = [weight(r) for r in reviews]
        x = [a * OUTCOME[r["outcome"]] for a, r in zip(w, reviews)]
        n, total, s, head, most, cut = sum(w), sum(x), 0, 0, 0, 0
        for k in range(1, len(reviews)):
            s, head = s + w[k - 1], head + x[k - 1]
            if 0 < s < n:
                z = s * kl(head / s, total / n) + (n - s) * kl((total - head) / (n - s), total / n)
                if z > most:
                    most, cut = z, k
        if not most or most < math.log(n ** 1.5 / DELTA):
            break
        reviews = reviews[cut:]
    return reviews


def kl(p, q, eps=1e-15):
    """The Kullback-Leibler divergence between Bernoulli distributions of means p and q, each kept
    within eps of 0 and 1 as Besson's own klBern keeps them (SMPyBandits), so a weighted mean
    that rounding puts at a bound its reviews do not reach is no infinity."""
    p, q = (min(max(v, eps), 1 - eps) for v in (p, q))
    return p * math.log(p / q) + (1 - p) * math.log((1 - p) / (1 - q))


def wilson(good, n):
    """The lower bound of the Wilson score interval on good of n: the standard way to rank by
    ratings, so three good reviews do not beat thirty."""
    if not n:
        return 0.0
    p = good / n
    return (p + Z * Z / (2 * n) - Z * math.sqrt((p * (1 - p) + Z * Z / (4 * n)) / n)) / (1 + Z * Z / n)


def _holds(review, facts):
    """A review's situation says nothing against these facts."""
    return all(review["situation"].get(k, v) == v for k, v in facts.items())


def _matched(c, table, words):
    """The rows whose words match, by BM25 on FTS5, that score near the best."""
    if not words:
        return []
    rows = [dict(r) for r in c.execute(
        f"select t.*, -bm25({table}_words) as relevance from {table}_words"
        f" join {table} t on t.rowid = {table}_words.rowid where {table}_words match ?"
        " order by relevance desc limit ?", (" OR ".join(f'"{w}"' for w in words), TOP))]
    best = rows[0]["relevance"] if rows else 0
    return [r for r in rows if r.pop("relevance") >= RELEVANT * best]


def _current(c, versions):
    """Each listing whose version as it now is matched, with that version, in matched order."""
    for v in versions:
        listing = v["listing"] or v["id"]
        if (now := db.versions(c, listing)[-1])["id"] == v["id"]:
            yield listing, now


def _choice(c, score, listing, reviews, at):
    now = db.versions(c, listing)[-1]
    cited = sorted(reviews, key=lambda r: (-r["at"], r["id"]))[:MOST]
    return {"listing": listing, "name": now["name"], "reach": now["reach"],
            "score": round(score, 3), "cost": median_low(r["cost"] for r in reviews),
            "ms": median_low(r["ms"] for r in reviews), "reviews": len(reviews),
            "cited": [r["id"] for r in cited], "reliability": reliability.of(c, listing, at)}
