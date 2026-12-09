"""The knowledge base (OVERVIEW.md): topics as NIP-54 articles, kind 30818, one version each
identity writes; the version shown; an ask matched against the shown versions, by words and
then by meaning (near.py), and answered by Vouch's own key; a topic's and a thread's views."""
import json
import math
import time
import unicodedata

from vouch import ledger, nostr, store

WIKI = store.WIKI  # NIP-54's article
COMMENT = 1111  # NIP-22's
REACTION = 7  # NIP-25's
RELEVANT = 0.5  # by words alone, a topic is named when its BM25 score is at least this share of
# the best match's
MOST = 10  # topics an answer names at most
CONSIDERED = 30  # the best matches by words whose meaning is then weighed (near)
COVER = 2  # a topic holds at least this many of the ask's words, or all of a shorter ask's
# (Lucene's minimum_should_match), so one word in common names nothing
K1, B = 1.2, 0.75  # BM25's textbook defaults, Lucene's
FIELDS = {"title": 5.0, "content": 1.0}  # BM25F: a word in a topic's name, title or summary counts
# five of one in its body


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
    is + (or empty, a like)."""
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


def shown(c, d, held=None):
    """The id of the version a topic shows, None when it shows none: the one backed by the most
    of its shares in the ledger held (ECONOMICS.md, "Shares in topics"); with none backed, of
    each identity's current version, one that does not defer to another (NIP-54), the one the
    most identities reacted + to, ties to the newest. Read from each version's id and date and a
    current one's tags, no version whole (OVERVIEW.md, "What the relay takes")."""
    shares = held.backing(d) if held else {}
    every = [{"id": r["id"], "created_at": r["created_at"], "current": r["tags"] is not None,
              "defers": bool(r["tags"] and marked({"tags": json.loads(r["tags"])}, "defer"))}
             for r in c.execute(
                 "select id, created_at, case when superseded_by is null then tags end as tags"
                 " from events where kind = ? and d = ? and hidden_by is null", (WIKI, d))]
    own = [v for v in every if shares.get(v["id"])]
    if not own:
        current = [v for v in every if v["current"]]
        own = [v for v in current if not v["defers"]] or current
    if not own:
        return None
    plus = backing(c, [v["id"] for v in own])
    return min(own, key=lambda v: (-shares.get(v["id"], 0), -plus[v["id"]], -v["created_at"],
                                   v["id"]))["id"]


def card(v, score=None):
    """A version as an answer or a list names it: its topic, title, summary and naddr link."""
    d = nostr.tag(v, "d") or ""
    return {"topic": d, "title": nostr.tag(v, "title") or d,
            "summary": nostr.tag(v, "summary") or "",
            "naddr": nostr.naddr(WIKI, v["pubkey"], d), "version": v["id"], "author": v["pubkey"],
            **({} if score is None else {"score": score})}


def match(c, text, held=None, near=None):
    """The topics that answer an ask, best first, at most MOST. By words: the shown versions (by
    the ledger held), each holding at least COVER of the ask's words, scored by BM25F over FTS5's
    own index (fts5vocab; a version's length and the totals as FTS5 keeps them), with Lucene's
    IDF, which stays above zero where FTS5's own bm25 sets a word in over half the topics to
    nearly nothing, so a small knowledge base of related topics ranked by noise. Then by
    meaning, as the relay does: near (near.named) keeps, of the CONSIDERED best by words, those
    near the ask in meaning, nearest first, each one's score its nearness. With no near (a test,
    the simulation, whose words are made up), words alone: those scoring at least RELEVANT of
    the best's."""
    if not (said := stems(c, " ".join(store.words(text)))):
        return []
    c.execute("create virtual table if not exists temp.topic_terms"
              " using fts5vocab(main, topic_words, instance)")
    marks = ",".join("?" * len(said))
    tf = {}  # rowid -> term -> column -> count
    for row, term, col, n in c.execute(
            f"select doc, term, col, count(*) from temp.topic_terms where term in ({marks})"
            " group by doc, term, col", said):
        tf.setdefault(row, {}).setdefault(term, {})[col] = n
    if not tf:
        return []
    docs, total = totals(c)
    mean = {col: total[col] / docs or 1 for col in FIELDS}
    df = {t: sum(t in terms for terms in tf.values()) for t in said}
    scored, now = {}, {}  # each topic's score, and the version it shows, found once
    for r in c.execute(f"select rowid, id, d from events where rowid in"
                       f" ({','.join('?' * len(tf))}) and hidden_by is null", list(tf)):
        terms = tf[r["rowid"]]
        if len(terms) < min(COVER, len(said)):
            continue
        if r["d"] not in now:
            now[r["d"]] = shown(c, r["d"], held)
        if now[r["d"]] != r["id"]:
            continue
        score, words = 0.0, length(c, r["rowid"])
        for t, cols in terms.items():
            weighted = sum(w * cols.get(col, 0) / (1 - B + B * words[col] / mean[col])
                           for col, w in FIELDS.items())
            idf = math.log(1 + (docs - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * weighted * (K1 + 1) / (weighted + K1)
        scored[r["d"]] = (score, r["id"])
    ranked = sorted(scored.values(), key=lambda s: -s[0])  # read whole: those weighed or named
    if near:
        weighed = [store.get(c, id) for _, id in ranked[:CONSIDERED]]
        return [card(v, n) for n, v in near(c, text, weighed)][:MOST]
    best = ranked[0][0] if ranked else 0
    return [card(store.get(c, id), s) for s, id in ranked[:MOST] if s >= RELEVANT * best]


def varints(blob):
    """The numbers in a blob of SQLite's varints, as FTS5 writes its sizes (fts5_varint.c): 7
    bits a byte, the high bit set on all but a number's last. A count of words never reaches a
    ninth byte, which would hold 8."""
    out, n = [], 0
    for byte in blob:
        n = n << 7 | byte & 0x7f
        if byte < 0x80:
            out.append(n)
            n = 0
    return out


def length(c, row):
    """The words in each column of a version, by its row, as FTS5 kept them indexing it
    (fts5_storage.c, sqlite3Fts5StorageIndexInsert: topic_words_docsize), where counting them
    reads every word of every version kept (OVERVIEW.md, "What the relay takes")."""
    sz = c.execute("select sz from topic_words_docsize where id = ?", (row,)).fetchone()[0]
    return dict(zip(FIELDS, varints(sz)))


def totals(c):
    """(the versions the topics' index holds, the words in each column of them all), a
    superseded or hidden one's too, as FTS5 keeps them: its averages record, row 1 of
    topic_words_data, written at a sync (fts5StorageSaveTotals), which store.accept has it
    make as each version is kept."""
    block = c.execute("select block from topic_words_data where id = 1").fetchone()[0]
    docs, *words = varints(block)
    return docs, dict(zip(FIELDS, words))


def stems(c, text):
    """The distinct stems FTS5's porter tokenizer makes of the text, as the index holds words."""
    c.execute("create virtual table if not exists temp.ask"
              " using fts5(x, tokenize='porter unicode61')")
    c.execute("create virtual table if not exists temp.ask_terms using fts5vocab(temp, ask, row)")
    c.execute("delete from temp.ask")
    c.execute("insert into temp.ask values (?)", (text,))
    return [t for (t,) in c.execute("select term from temp.ask_terms")]


def answer_text(topics):
    if not topics:
        return ("Vouch's knowledge base has no topic for this yet. Anyone may answer here, and"
                " anyone may write the topic: a NIP-54 article, kind 30818.")
    lines = [f"Vouch's knowledge base has {len(topics)} topic{'s' * (len(topics) > 1)} for this,"
             " best match first:"]
    for n, t in enumerate(topics, 1):
        lines.append(f"\n{n}. {t['title']}: {t['summary']}\nnostr:{t['naddr']}")
    return "\n".join(lines)


def answer(c, ask, secret, now=None, held=None, near=None):
    """Vouch's answer to an ask it just kept: a kind 1 reply signed by Vouch's key naming the
    topics that match (NIP-10, e marked root, p the asker), kept with the topics it served. The
    versions shown are the ledger's at now (held, when the caller has it); near as match's."""
    now = int(time.time()) if now is None else now
    held = held or ledger.state(c, nostr.pubkey(secret), now)
    topics = match(c, ask["content"], held, near)
    made = nostr.sign(secret, 1, answer_text(topics), [
        ["e", ask["id"], "", "root", ask["pubkey"]], ["p", ask["pubkey"]], ["t", "vouch"],
        *(["a", f"{WIKI}:{t['author']}:{t['topic']}"] for t in topics)],
        created_at=max(now, ask["created_at"]))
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


def topic(c, name, held=None):
    """A topic by name: its shown version (by the ledger held), every version with its author,
    backers and the shares behind it, and the comments on any of them (NIP-22, scoped by A to the
    topic's address); None if it shows none."""
    d = normalize(name)
    if not (now := store.get(c, shown(c, d, held))):
        return None
    every = versions(c, d)
    plus = backing(c, [v["id"] for v in every])
    shares = held.backing(d) if held else {}
    comments = [e for e in map(store.event, c.execute(
        "select distinct e.* from events e join tags t on t.event = e.id where e.kind = ? and"
        " e.hidden_by is null and t.name = 'A' and t.value like ? order by e.created_at, e.id",
        (COMMENT, f"{WIKI}:%"))) if any(t[1].split(":", 2)[2:] == [d] for t in nostr.tags(e, "A"))]
    return {"topic": d, "shown": {**card(now), "event": now, "plus": plus[now["id"]],
                                  "shares": shares.get(now["id"], 0)},
            "versions": [{"id": v["id"], "author": v["pubkey"], "npub": nostr.npub(v["pubkey"]),
                          "created_at": v["created_at"], "title": nostr.tag(v, "title") or d,
                          "summary": nostr.tag(v, "summary") or "", "current": v["current"],
                          "plus": plus[v["id"]], "shares": shares.get(v["id"], 0),
                          "fork": marked(v, "fork"),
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
