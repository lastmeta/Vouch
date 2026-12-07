"""The knowledge base (OVERVIEW.md): topics as NIP-54 articles, kind 30818, one version each
identity writes; the version shown; an ask matched against the shown versions and answered by
Vouch's own key; a topic's and a thread's views."""
import time
import unicodedata

from vouch import nostr, store

WIKI = store.WIKI  # NIP-54's article
COMMENT = 1111  # NIP-22's
REACTION = 7  # NIP-25's
RELEVANT = 0.5  # a topic is named when its BM25 score is at least this share of the best match's
MOST = 10  # topics an answer names at most
COVER = 2  # a topic holds at least this many of the ask's words, or all of a shorter ask's
# (Lucene's minimum_should_match), so one word in common names nothing


def normalize(name):
    """A topic's d tag from its name, as NIP-54 says: lowercase, whitespace to -, punctuation
    and symbols removed, repeated - collapsed, none leading or trailing; letters of any script
    and numbers kept."""
    out = []
    for ch in name.lower():
        if ch.isspace() or ch == "-":
            out.append("-")
        elif unicodedata.category(ch)[0] in "LNM":
            out.append(ch)
    return "-".join(p for p in "".join(out).split("-") if p)


def is_ask(e):
    """An ask: a kind 1 note tagged t vouch and t ask."""
    ts = {t[1] for t in nostr.tags(e, "t")}
    return e["kind"] == 1 and {"vouch", "ask"} <= ts


def marked(e, marker):
    """The id of the version e names with a NIP-54 marker (fork, defer) on an e tag, if any."""
    return next((t[1] for t in nostr.tags(e, "e") if len(t) > 3 and t[3] == marker), None)


def versions(c, d):
    """Every version of a topic, oldest first: each identity's current one and those it replaced,
    hidden ones left out."""
    rows = c.execute("select *, superseded_by is null as current from events where kind = ? and"
                     " d = ? and hidden_by is null order by created_at, id", (WIKI, d))
    return [{**store.event(r), "current": bool(r["current"])} for r in rows]


def backing(c, ids):
    """Each version's backers: the identities whose newest reaction to it (NIP-25, its last e tag)
    is + (or empty, a like). Where the ledger's shareholders will come first (ECONOMICS.md)."""
    if not ids:
        return {}
    newest = {}
    for r in c.execute(
            "select e.* from events e join tags t on t.event = e.id where e.kind = ? and"
            f" e.hidden_by is null and t.name = 'e' and t.value in ({','.join('?' * len(ids))})"
            " order by e.created_at, e.id", (REACTION, *ids)):
        e = store.event(r)
        if es := nostr.tags(e, "e"):
            newest[es[-1][1], e["pubkey"]] = e["content"] in ("+", "")
    return {id: sum(liked for (v, _), liked in newest.items() if v == id) for id in ids}


def shown(c, d):
    """The version a topic shows: of each identity's current version, one that does not defer to
    another (NIP-54), the one the most identities reacted + to, ties to the newest. With the
    ledger, the one its shareholders back comes first (ECONOMICS.md, "Shares in topics")."""
    current = [v for v in versions(c, d) if v["current"]]
    own = [v for v in current if not marked(v, "defer")] or current
    if not own:
        return None
    plus = backing(c, [v["id"] for v in own])
    best = min(own, key=lambda v: (-plus[v["id"]], -v["created_at"], v["id"]))
    return {k: best[k] for k in nostr.FIELDS}


def card(v, score=None):
    """A version as an answer or a list names it: its topic, title, summary and naddr link."""
    d = nostr.tag(v, "d") or ""
    return {"topic": d, "title": nostr.tag(v, "title") or d,
            "summary": nostr.tag(v, "summary") or "",
            "naddr": nostr.naddr(WIKI, v["pubkey"], d), "version": v["id"], "author": v["pubkey"],
            **({} if score is None else {"score": score})}


def match(c, text):
    """The topics an ask's words match, best first: BM25 on FTS5 over the topics' versions, the
    shown ones named, each holding at least COVER of the ask's words and scoring at least RELEVANT
    of the best's, at most MOST."""
    if not (said := store.words(text)):
        return []
    scored = {}
    for r in c.execute(
            "select e.*, w.rowid as w_row, -bm25(topic_words) as score from topic_words w"
            " join events e on e.rowid = w.rowid where topic_words match ?"
            " and e.hidden_by is null and"
            " e.superseded_by is null order by score desc", (store.match(said),)):
        if r["d"] not in scored and (now := shown(c, r["d"])) and now["id"] == r["id"] \
                and holds(c, r["w_row"], said) >= min(COVER, len(said)):
            scored[r["d"]] = (r["score"], now)
    ranked = sorted(scored.values(), key=lambda s: -s[0])
    best = ranked[0][0] if ranked else 0
    return [card(v, s) for s, v in ranked if s >= RELEVANT * best][:MOST]


def holds(c, rowid, said):
    """How many of the ask's words a version's indexed text holds, as FTS5 stems them."""
    return sum(bool(c.execute("select 1 from topic_words where rowid = ? and topic_words match ?",
                              (rowid, store.match([w]))).fetchone()) for w in said)


def answer_text(topics):
    if not topics:
        return ("Vouch's knowledge base has no topic for this yet. Anyone may answer here, and"
                " anyone may write the topic: a NIP-54 article, kind 30818.")
    lines = [f"Vouch's knowledge base has {len(topics)} topic{'s' * (len(topics) > 1)} for this,"
             " best match first:"]
    for n, t in enumerate(topics, 1):
        lines.append(f"\n{n}. {t['title']}: {t['summary']}\nnostr:{t['naddr']}")
    return "\n".join(lines)


def answer(c, ask, secret):
    """Vouch's answer to an ask it just kept: a kind 1 reply signed by Vouch's key naming the
    topics that match (NIP-10, e marked root, p the asker), kept with the topics it served."""
    topics = match(c, ask["content"])
    made = nostr.sign(secret, 1, answer_text(topics), [
        ["e", ask["id"], "", "root", ask["pubkey"]], ["p", ask["pubkey"]], ["t", "vouch"],
        *(["a", f"{WIKI}:{t['author']}:{t['topic']}"] for t in topics)],
        created_at=max(int(time.time()), ask["created_at"]))
    ok, why, _ = store.accept(c, made)
    assert ok, why
    c.execute("insert into answered values (?, ?)", (ask["id"], made["id"]))
    c.executemany("insert into served values (?, ?, ?, ?, ?)",
                  [(ask["id"], n, t["topic"], t["version"], t["score"])
                   for n, t in enumerate(topics, 1)])
    return made


def answer_of(c, ask_id):
    """Vouch's answer to an ask and the topics it served, as kept; None if it has none."""
    row = c.execute("select answer from answered where ask = ?", (ask_id,)).fetchone()
    if not row:
        return None
    served = c.execute("select version, score from served where ask = ? order by rank",
                       (ask_id,)).fetchall()
    return {"answer": store.get(c, row["answer"]),
            "topics": [card(v, r["score"]) for r in served if (v := store.get(c, r["version"]))]}


def topic(c, name):
    """A topic by name: its shown version, every version with its author and backers, and the
    comments on any of them (NIP-22, scoped by A to the topic's address); None if no version."""
    d = normalize(name)
    every = versions(c, d)
    if not every:
        return None
    plus = backing(c, [v["id"] for v in every])
    now = shown(c, d)
    comments = [e for e in map(store.event, c.execute(
        "select distinct e.* from events e join tags t on t.event = e.id where e.kind = ? and"
        " e.hidden_by is null and t.name = 'A' and t.value like ? order by e.created_at, e.id",
        (COMMENT, f"{WIKI}:%"))) if any(t[1].split(":", 2)[2:] == [d] for t in nostr.tags(e, "A"))]
    return {"topic": d, "shown": {**card(now), "event": now, "plus": plus[now["id"]]},
            "versions": [{"id": v["id"], "author": v["pubkey"], "npub": nostr.npub(v["pubkey"]),
                          "created_at": v["created_at"], "title": nostr.tag(v, "title") or d,
                          "summary": nostr.tag(v, "summary") or "", "current": v["current"],
                          "plus": plus[v["id"]], "fork": marked(v, "fork"),
                          "defer": marked(v, "defer")} for v in every],
            "authors": len({v["pubkey"] for v in every}), "comments": comments}


def thread(c, id):
    """An event and the thread it is in (NIP-10): its root, every kind 1 reply in it oldest
    first, each naming the event it answers, and Vouch's answer when the root is an ask; None if
    no such event is kept."""
    e = store.get(c, id)
    if not e:
        return None
    root_id = (nostr.root(e) if e["kind"] == 1 else None) or e["id"]
    replies = [{**r, "to": nostr.parent(r)} for r in map(store.event, c.execute(
        "select distinct e.* from events e join tags t on t.event = e.id where e.kind = 1 and"
        " e.hidden_by is null and t.name = 'e' and t.value = ? order by e.created_at, e.id",
        (root_id,)))]
    return {"event": e, "root": store.get(c, root_id), "replies": replies,
            "vouch": answer_of(c, root_id)}
