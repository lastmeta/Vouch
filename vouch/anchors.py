"""The reviews' index (OVERVIEW.md, "The knowledge base"): reviews are a thing's anchor text,
others' words for what it did (BM25F's anchor field, Robertson et al. 2004), so an ask finds a
thing by them when its own words and its topic's miss (kb.reviewed). One document a review: a
comment in view whose author the weight key ranks above 0 (weight.USER, rank), rooted on
something, NIP-22's uppercase root, a thing's NIP-73 id (I) else a topic's address (A). Its title
column is its need, the l it names under used.FOR, a topic's name read as words; its content
column its words, as store.searched reads a comment's. A free key's words are in no index, as in
no answer (kb.told): a flood of them fills no champion list. Kept as events are, by the store: a
review in as it is kept (kept), out as it is hidden (hidden), and all of a key's in or out as the
weight key's assertion moves it between rank 0 (or none) and above (kept). The rows are
postings.py's, as the listings' are. store imports this, and it the store: each reads the
other's names as it runs, never as it loads."""
import json

from vouch import nostr, postings, store, used, weight


def root(e):
    """What a comment is rooted on, NIP-22's uppercase root: its I, a thing's NIP-73 id, else its A,
    a topic's address (store.commented); None for a comment rooted on neither."""
    return nostr.tag(e, "I") or (nostr.tag(e, "A") if store.commented(e) else None)


def words(e):
    """(its need as words, its words) of a comment, the columns of its document."""
    need = next((t[1] for t in e["tags"] if t[0] == "l" and len(t) > 2 and t[2] == used.FOR), "")
    return need.replace("-", " "), store.searched(e, "")[1]


def ranked(tags):
    """A rank assertion's rank (weight.USER) from its tags: 0 where it says none or no number."""
    try:
        return int(dict(t[:2] for t in tags if len(t) > 1).get("rank", 0))
    except ValueError:
        return 0


def rank(c, pubkey):
    """The rank the weight key last gave a key, 0 where it gave none (weight.shown reads it as
    weight); by the current assertion's row."""
    row = c.execute("select tags from events indexed by events_current where kind = ? and"
                    " pubkey = ? and d = ? and superseded_by is null and hidden_by is null",
                    (weight.USER, weight.KEY, pubkey)).fetchone()
    return ranked(json.loads(row["tags"])) if row else 0


def add(c, reviews):
    """Each of these comments, not hidden and by a ranked key, rooted on something and not in the
    index yet, into it (postings.write)."""
    def docs():
        for e in reviews:
            if not (at := root(e)) or c.execute("select 1 from review_docs where id = ?",
                                                (e["id"],)).fetchone():
                continue
            need, text = words(e)
            doc = c.execute("insert into review_docs (id, root, title, content) values"
                            " (?, ?, 0, 0)", (e["id"], at)).lastrowid
            yield doc, need, text
    postings.write(c, "review", docs())


def out(c, ids):
    """Each of these events, if it is in the index, out of it (postings.remove)."""
    for id in ids:
        if row := c.execute("delete from review_docs where id = ? returning doc, title, content",
                            (id,)).fetchone():
            postings.remove(c, "review", *row)


def comments(c, pubkey):
    """The comments of a key in view, as events."""
    return [store.event(r) for r in c.execute(
        "select * from events indexed by events_author where pubkey = ? and kind = ? and"
        " hidden_by is null", (pubkey, store.COMMENT))]


def kept(c, e, before):
    """What an event kept (store.accept) moves in the index, when it is in view and current: a
    comment by a ranked key goes in; the weight key's assertion of a key's rank (before, the id
    of the assertion it supersedes, if any) puts that key's comments in view in or out when it
    moves the key between rank 0 and above."""
    if e["kind"] == store.COMMENT:
        if rank(c, e["pubkey"]):
            add(c, [e])
    elif e["kind"] == weight.USER and e["pubkey"] == weight.KEY:
        was = c.execute("select tags from events where id = ?", (before,)).fetchone() \
            if before else None
        now, was = ranked(e["tags"]), ranked(json.loads(was["tags"])) if was else 0
        if (now > 0) != (was > 0) and (key := nostr.tag(e, "d")):
            if now:
                add(c, comments(c, key))
            else:
                out(c, [r["id"] for r in c.execute(
                    "select id from events indexed by events_author where pubkey = ? and kind = ?",
                    (key, store.COMMENT))])


def hidden(c, ids):
    """Each of these events, hidden (NIP-09), out of the index."""
    out(c, ids)


def reindex(c):
    """The reviews' index made of the store: each comment in view by a key the weight key now
    ranks above 0 (db.init), where a store from before has none."""
    postings.clear(c, "review")
    keys = [r["d"] for r in c.execute(
        "select d, tags from events indexed by events_current where kind = ? and pubkey = ? and"
        " d is not null and superseded_by is null and hidden_by is null", (weight.USER, weight.KEY))
        if ranked(json.loads(r["tags"]))]
    add(c, [e for key in keys for e in comments(c, key)])
