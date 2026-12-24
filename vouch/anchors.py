"""The reviews' index (OVERVIEW.md, "The knowledge base"): reviews are a thing's anchor text,
others' words for what it did (BM25F's anchor field, Robertson et al. 2004), so an ask finds a
thing by them when its own words and its topic's miss (kb.by_reviews). One document a review: a
comment in view whose author the weight key ranks above 0 (weight.rank), rooted on something,
NIP-22's uppercase root, a thing's NIP-73 id (I) else a topic's address (A). Its title column is
its need, the l it names under used.FOR, a topic's name read as words; its content column its
words, as store.searched reads a comment's. A free key's words are in no index, as in no answer
(kb.told): a flood of them fills no champion list. Kept as events are, by the store: a review in
as it is kept (kept), out as it is hidden (out), and all of a key's in or out by the weight key's
assertion of its rank (kept). The rows are postings.py's, as the listings' are. store imports
this, and it the store: each reads the other's names as it runs, never as it loads."""
from vouch import nostr, postings, store, used, weight


def root(e):
    """What a comment is rooted on, NIP-22's uppercase root: its I, a thing's NIP-73 id, else its A,
    a topic's address (store.commented); None for a comment rooted on neither."""
    return nostr.tag(e, "I") or (nostr.tag(e, "A") if store.commented(e) else None)


def add(c, reviews):
    """Each of these comments, not hidden and by a ranked key, rooted on something and not in the
    index yet, into it (postings.write)."""
    def docs():
        for e in reviews:
            if not (at := root(e)) or c.execute("select 1 from review_docs where id = ?",
                                                (e["id"],)).fetchone():
                continue
            doc = c.execute("insert into review_docs (id, root, title, content) values"
                            " (?, ?, 0, 0)", (e["id"], at)).lastrowid
            yield doc, used.need(e).replace("-", " "), store.searched(e, "")[1]
    postings.write(c, "review", docs())


def out(c, ids):
    """Each of these events, if it is in the index, out of it (postings.remove): hidden (NIP-09,
    store.hide), or its key's rank 0."""
    for id in ids:
        if row := c.execute("select doc from review_docs where id = ?", (id,)).fetchone():
            postings.remove(c, "review", row[0])


def comments(c, pubkey):
    """The comments of a key in view, as events."""
    return [store.event(r) for r in c.execute(
        "select * from events indexed by events_author where pubkey = ? and kind = ? and"
        " hidden_by is null", (pubkey, store.COMMENT))]


def kept(c, e):
    """What an event kept (store.accept) moves in the index, when it is in view and current: a
    comment by a ranked key goes in; the weight key's assertion of a key's rank puts that key's
    comments in view in where it ranks it above 0, else out, each move once (add, out)."""
    if e["kind"] == store.COMMENT:
        if weight.rank(c, e["pubkey"]):
            add(c, [e])
    elif e["kind"] == weight.USER and e["pubkey"] == weight.KEY and (key := nostr.tag(e, "d")):
        if weight.rank(c, key):
            add(c, comments(c, key))
        else:
            out(c, [x["id"] for x in comments(c, key)])


def reindex(c):
    """The reviews' index made of the store: each comment in view by a key the weight key now
    ranks above 0 (db.init), where a store from before has none."""
    postings.clear(c, "review")
    add(c, [e for key in weight.weighed(c) for e in comments(c, key)])
