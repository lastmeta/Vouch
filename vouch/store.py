"""The relay's store (NIP-01): each event checked and kept whole, replaceable and addressable ones
marked superseded by their newer version rather than dropped, NIP-09 deletion requests hiding
their author's events from every view while the store keeps them; which version each topic shows,
set again as an event that can change it is kept, and the topics' index of those versions' words;
and queries by filter, NIP-50's search ranked by BM25 on FTS5."""
import hashlib
import json
import math
import re
import unicodedata

from vouch import anchors, nip05, nostr, used

MAX_LIMIT = 500  # events a filter returns at most
MAX_TAGS = 2000  # tags an event holds at most, each one-letter one a row beside it (db.py,
# tags): strfry's maxNumTags and nostr-rs-relay's max_event_tags
MAX_WORDS = 1024  # words a search or an ask is matched on at most, each a seek of the index in
# each of its segments: Lucene's bound on a query's clauses (IndexSearcher.maxClauseCount)
LATEST = 2**63 - 1  # the last second SQLite's integers hold: no event is dated past it
WIKI = 30818  # NIP-54's article: the knowledge base's topics, searched apart too (kb.match)
REACTION = 7  # NIP-25's
COMMENT = 1111  # NIP-22's
FOLLOWS = 3  # NIP-02's follow list: its p tags those its author follows, its newest its own
POSTS = (1, COMMENT, WIKI)  # what one posts, which those following it read (notified): a note,
# a comment, a topic's version
# NLTK's English stop words (nltk_data, corpora/stopwords/english), the ones \w+ can yield: an
# ask's question words (which, what, how, should) tell no topic apart
STOP = set("""a about above after again against ain all am an and any are aren as at be because
    been before being below between both but by can couldn d did didn do does doesn doing don down
    during each few for from further had hadn has hasn have haven having he her here hers herself
    him himself his how i if in into is isn it its itself just ll m ma me mightn more most mustn my
    myself needn no nor not now o of off on once only or other our ours ourselves out over own re s
    same shan she should shouldn so some such t than that the their theirs them themselves then
    there these they this those through to too under until up ve very was wasn we were weren what
    when where which while who whom why will with won wouldn y you your yours yourself
    yourselves""".split())
LINKED = re.compile(r"\]\([^)\s]*(\)?)|^\[[^\]\n]+\]:[ \t]*\S+[ \t]*$", re.M)  # a link's target,
# and one no ) closes, so each is read once however many open (unlinked)
ENDS = re.compile(r"(?<=[.!?])\s+|\n")  # where a sentence ends: after a word ending in . ! or ?,
# and at a line's end (WikiWho cuts a revision's paragraphs into sentences so before it diffs)
# the row of the first version in view of a row's author and topic: its place in a tie (show);
# the address's versions in view are an index's, in the order kept, so it is its first entry
FIRST = ("select f.rowid from events f indexed by events_first where f.kind = events.kind and"
         " f.pubkey = events.pubkey and f.d = events.d and f.hidden_by is null order by f.rowid"
         " limit 1")


def accept(c, e, refuse=None):
    """(ok, message, kept) for an event sent to the relay, as its OK message says it, kept true
    when it is new and stored. refuse, when given, is asked of one well formed and new to the
    store, before anything of it is kept: why it is refused, by NIP-01's prefix, None when
    it is kept (the relay's bounds on its date and on what all have kept,
    relay.Relay.refuse)."""
    if why := nostr.problem(e):
        return False, f"invalid: {why}", False
    if len(e["tags"]) > MAX_TAGS:
        return False, f"invalid: an event holds at most {MAX_TAGS} tags", False
    e = {k: e[k] for k in nostr.FIELDS}
    if has(c, e["id"]):
        return True, "duplicate: already have this event", False
    if refuse and (why := refuse(c, e)):
        return False, why, False
    d = (nostr.tag(e, "d") or "") if nostr.addressable(e["kind"]) else \
        "" if nostr.replaceable(e["kind"]) else None  # its address's, None when it is no version
    if d is not None and len(d.encode()) > nostr.NAMED:  # no link could name it (kb.card)
        return False, (f"invalid: a d tag is at most {nostr.NAMED} bytes, what a naddr holds"
                       " (NIP-19)"), False
    if e["kind"] == WIKI and d != nostr.normalize(d):  # no name asked for reads it (kb.topic)
        return False, "invalid: a topic's d tag is its name normalized as NIP-54 says", False
    if why := used.problem(e):  # a review's fields, summed as written
        return False, f"invalid: {why}", False
    newer = before = None
    if d is not None:  # a version: its address's current one is an index's entry (db.py)
        now = c.execute(
            "select id, created_at from events indexed by events_current where kind = ? and"
            " pubkey = ? and d = ? and superseded_by is null",
            (e["kind"], e["pubkey"], d)).fetchone()
        if now and (now["created_at"], e["id"]) > (e["created_at"], now["id"]):
            newer = now["id"]  # it came late: kept, as a version, not current
        elif now:
            c.execute("update events set superseded_by = ?, first = null where id = ?",
                      (e["id"], now["id"]))
            before = now["id"]
    hidden = None if e["kind"] == 5 else c.execute(  # its author's request, kept before it,
        # that hides it: one naming it by e, or the one its address's row says, by its date
        "select r.id from events r join tags t on t.event = r.id where r.kind = 5 and"
        " r.pubkey = ? and t.name = 'e' and t.value = ? union all select request from hidden"
        " where kind = ? and pubkey = ? and d = ? and until >= ? limit 1",
        (e["pubkey"], e["id"], e["kind"], e["pubkey"], d, e["created_at"])).fetchone()
    defers, target, vote, root, topic = derived(e)
    if e["kind"] == WIKI:  # a version's +: by the reactions to it kept before it
        vote = plus(c, [e["id"]])[e["id"]]
    cur = c.execute(
        "insert into events values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (e["id"], e["pubkey"], e["created_at"], e["kind"],
         json.dumps(e["tags"], ensure_ascii=False), e["content"], e["sig"], d, newer,
         hidden and hidden["id"], defers, target, vote, root, topic, None, sited(e)))
    c.executemany("insert into tags values (?, ?, ?)",
                  [(e["id"], t[0], t[1]) for t in e["tags"] if len(t[0]) == 1 and len(t) > 1])
    title, text = searched(e, d)
    c.execute("insert into words (rowid, title, content) values (?, ?, ?)",
              (cur.lastrowid, title, text))
    if e["kind"] == WIKI:
        sentenced(c, e, d)
    if e["kind"] == COMMENT and (on := topic or used.thing(e)) and used.parse(e) is not None:
        used.kept(c, e, on)  # a use report, on a topic or a thing
    if not hidden and newer is None:  # in view and current: the reviews' index (anchors.kept)
        anchors.kept(c, e, before)
    if e["kind"] == 5:
        hide(c, e)
    elif e["kind"] == 0 and newer is None:  # its author's current profile: the domain it names
        nip05.claim(c, e["pubkey"])
    else:
        if e["kind"] == WIKI and not hidden:  # a version in view
            count(c, d, e["pubkey"], 1)
            if newer is None:  # its author's current
                c.execute(f"update events set first = ({FIRST}) where rowid = ?",
                          (cur.lastrowid,))
        changed(c, [(e["kind"], d, target)], e["pubkey"])
    return True, "", True


def sentences(text):
    """A version's sentences, each its words as the ledger splits them (on whitespace), so they
    are its words in order: its content cut where ENDS says."""
    return [words for s in ENDS.split(text) if (words := s.split())]


def said(d, words):
    """A sentence's hash in its topic: of the topic's name and its words joined by a space, as
    JSON's array of the two, sha256's first 16 bytes."""
    return hashlib.sha256(json.dumps([d, " ".join(words)]).encode()).digest()[:16]


def sentenced(c, e, d):
    """Each different sentence of a topic's version in the index of the topics' sentences
    (db.py), where no version dated before it, or in its second with a lesser id, holds it."""
    c.executemany(
        "insert into sentences select ?, ?, rowid from events where id = ? on conflict (hash) do"
        " update set created_at = excluded.created_at, version = excluded.version where"
        " (excluded.created_at, (select id from events where rowid = excluded.version)) <"
        " (created_at, (select id from events where rowid = version))",
        [(h, e["created_at"], e["id"]) for h in {said(d, s) for s in sentences(e["content"])}])


def sited(e):
    """The host a topic's version's URLs are all on (nip05.site), as its row keeps it; None for
    any other event."""
    return nip05.site(e["content"]) if e["kind"] == WIKI else None


def has(c, id):
    """Whether the store keeps an event of this id, hidden or not."""
    return bool(c.execute("select 1 from events where id = ?", (id,)).fetchone())


def derived(e):
    """(defers, target, plus, root, topic) as an event's row keeps them (db.py), each None where
    its kind has none: whether a topic's version yields to another's (NIP-54's defer marker);
    the event a reaction reacts to, its last e tag (NIP-25), when that is an id, and whether it
    is a + or empty, a like; the thread a note replies in (NIP-10, nostr.root), when that is an
    id; the topic a comment is on (commented). A version's + is not its own to say (recount)."""
    defers = target = plus = root = topic = None
    if e["kind"] == WIKI:
        defers = int(bool(nostr.marked(e, "defer")))
    elif e["kind"] == REACTION:
        to = nostr.tags(e, "e")[-1:]
        target, plus = named(to and to[0][1]), int(e["content"] in ("+", ""))
    elif e["kind"] == 1:
        root = named(nostr.root(e))
    elif e["kind"] == COMMENT:
        topic = commented(e)
    return defers, target, plus, root, topic


def named(id):
    """What an e tag names when it is an event's id, else None: no event has another."""
    return id if id and nostr.HEX64.fullmatch(id) else None


def commented(e):
    """The topic a comment is on, None when it is on none: the d of the address its first A tag
    names, its root scope (NIP-22), when that is a topic's version's, kind:pubkey:d of kind
    WIKI, and no longer than a topic's name is (accept)."""
    at = (nostr.tag(e, "A") or "").split(":", 2)
    return at[2] if len(at) == 3 and at[0] == str(WIKI) and len(at[2].encode()) <= nostr.NAMED \
        else None


# db.SCHEMA's, in order: what derived reads of an event, then what the store keeps in its row
# of the events kept before it (FIRST), then the host a version's URLs are on (sited)
DERIVED = ("defers integer", "target text", "plus integer", "root text", "topic text")
KEPT = ("first integer",)
SITE = ("site text",)


def upgrade(c):
    """A store, or a backup put back, from before an event's row said all it now does: the
    columns it lacks added, and what derived reads of each version, reaction, note and comment
    filled where one of those lacked, all or none of it kept. One with the index of an
    address's every version (events_address), read past those hidden or superseded: dropped,
    db.SCHEMA's hold what is sought alone. One whose index of a topic's versions does not say
    each one's + (kb.versions): the index is dropped, for db.SCHEMA to make with it. One
    whose topics' rows do not say the title each shows (title), as none did that counted their
    versions (count), showed the newest of a tie, counted any key's + or kept no version's
    first (show): the rows are dropped, for reshow to make again with what the versions' rows
    keep for them. One whose
    identities with a stake are kept without its amount: dropped, for the relay's start to
    keep again (back). One whose versions' rows do not say the host their URLs are on: each
    says it (sited). One whose proofs keep no payment (asset, amount) or whose uses count none
    (paid): the columns added, a proof then a call alone (db.init counts them again); one whose open
    trials name no least payment: dropped, as the stakes, for the relay's start to keep again."""
    c.execute("drop index if exists events_address")
    columns = [r["name"] for r in c.execute("pragma table_info(events)")]
    lacks = [column for column in DERIVED + KEPT + SITE if column.split()[0] not in columns]
    for table, column, how in (("used", "asset", "text"), ("used", "amount", "text not null"
                                                                    " default '0'"),
                               ("proved", "asset", "text"), ("proved", "amount", "text not null"
                                                                      " default '0'"),
                               ("reporters", "paid", "integer not null default 0"),
                               ("uses", "paid", "integer not null default 0")):
        held = [r["name"] for r in c.execute(f"pragma table_info({table})")]
        if held and column not in held:
            c.execute(f"alter table {table} add column {column} {how}")
    for name, holds, drop in (("events_topic", "plus", "index"), ("topics", "title", "table"),
                              ("staked", "amount", "table"), ("trialled", "least", "table")):
        held = [r["name"] for r in c.execute(f"pragma {drop}_info({name})")]
        if held and holds not in held:
            c.execute(f"drop {drop} {name}")
    if not columns or not lacks:
        return
    c.execute("begin")
    for column in lacks:
        c.execute(f"alter table events add column {column}")
    if set(lacks) & set(DERIVED):
        for (row,) in c.execute("select rowid from events where kind in (?, ?, 1, ?)",
                                (WIKI, REACTION, COMMENT)).fetchall():
            r = c.execute("select * from events where rowid = ?", (row,)).fetchone()
            c.execute("update events set defers = ?, target = ?, plus = ?, root = ?, topic = ?"
                      " where rowid = ?", (*derived(event(r)), row))
    if set(lacks) & set(SITE):
        for row in c.execute("select rowid, content from events where kind = ?",
                             (WIKI,)).fetchall():
            c.execute("update events set site = ? where rowid = ?",
                      (nip05.site(row["content"]), row["rowid"]))
    c.execute("commit")


def searched(e, d):
    """(title, content) as an event's words are searched: its d, title and summary, and its
    content without its links' targets."""
    title = " ".join([(d or "").replace("-", " ")] + [
        t[1] for t in e["tags"] if t[0] in ("title", "summary") and len(t) > 1])
    return title, unlinked(e["content"])


def tokenized(c, *rows):
    """Rows of a title and a content read by FTS5's porter tokenizer, as the indexes hold words,
    into an index of the connection's own, the nth row's rowid n: temp.one_terms then holds each
    stem, a column that holds it and how many times."""
    c.execute("create virtual table if not exists temp.one"
              " using fts5(title, content, content='', tokenize='porter unicode61')")
    c.execute("create virtual table if not exists temp.one_terms using fts5vocab(temp, one, col)")
    c.execute("insert into temp.one (one) values ('delete-all')")
    c.executemany("insert into temp.one (rowid, title, content) values (?, ?, ?)",
                  ((n, *row) for n, row in enumerate(rows, 1)))


def stemmed(c, words):
    """Each of words (words's) to the stem FTS5's porter tokenizer makes of it, as the indexes
    hold words, each word a row of its own: FTS5's unicode61 splits by Unicode 6.1 where words
    splits by Python's newer one, so a word may make two terms (its first is its stem) or none
    (it has none), never another word's."""
    tokenized(c, *(("", w) for w in words))
    c.execute("create virtual table if not exists temp.one_at"
              " using fts5vocab(temp, one, instance)")
    return {words[doc - 1]: term for term, doc in c.execute(
        "select term, doc from temp.one_at where offset = 0")}


def index(c, version):
    """A version, by its id, into the topics' index (db.py, kb.match), as its topic comes to
    show it (show): a row for each of its stems a column, with its count, its words a column,
    and the totals with them; each row written by SQLite from FTS5's count, none through
    Python."""
    r = c.execute("select rowid, * from events where id = ?", (version,)).fetchone()
    tokenized(c, searched(event(r), r["d"]))
    c.execute("insert into topic_terms select term, ?, col = 'content', cnt from temp.one_terms",
              (r["rowid"],))
    words = dict(c.execute("select col, sum(cnt) from temp.one_terms group by col"))
    words = [words.get(col, 0) for col in ("title", "content")]
    c.execute("insert into topic_lengths values (?, ?, ?)", (r["rowid"], *words))
    c.execute("update topic_totals set docs = docs + 1, title = title + ?, content = content + ?",
              words)


def unindex(c, version):
    """A version out of the topics' index, as its topic stops showing it: its rows, found by
    the index of them by version, and its words off the totals."""
    (row,) = c.execute("select rowid from events where id = ?", (version,)).fetchone()
    c.execute("delete from topic_terms where doc = ?", (row,))
    words = c.execute("delete from topic_lengths where doc = ? returning title, content",
                      (row,)).fetchone()
    c.execute("update topic_totals set docs = docs - 1, title = title - ?, content = content - ?",
              tuple(words))


def hide(c, request):
    """A deletion request's targets hidden, those by its own author (NIP-09): by e, the event;
    by a, every version of the address up to the request's time, those in view found by their
    dates in an index (db.py), none read that it leaves, and that time kept as the address's
    row, the later of two, for a version of it that comes after (accept). A request is never
    hidden. Each topic that showed, or counted, one of them is shown again, its author's
    current version of it, when one is left in view, first saying its first of those left
    (FIRST), and its row counts them out (count)."""
    hidden, what = [], "returning kind, d, target, id"
    for t in nostr.tags(request, "e"):
        hidden += c.execute("update events set hidden_by = ?, first = null where id = ? and"
                            f" pubkey = ? and kind != 5 and hidden_by is null {what}",
                            (request["id"], t[1], request["pubkey"])).fetchall()
    for kind, pubkey, d in addressed(request):
        hidden += c.execute(
            "update events indexed by events_dated set hidden_by = ?, first = null where"
            " kind = ? and pubkey = ? and d = ? and created_at <= ? and hidden_by is null"
            f" {what}", (request["id"], kind, pubkey, d, request["created_at"])).fetchall()
        dated(c, request, kind, pubkey, d)
    if any(kind == 0 for kind, *_ in hidden):  # its profile: the domain it named
        nip05.claim(c, request["pubkey"])
    used.hidden(c, [id for kind, _, _, id in hidden if kind == COMMENT])  # use reports
    anchors.hidden(c, [id for kind, _, _, id in hidden if kind == COMMENT])  # out of the index
    topics = [d for kind, d, *_ in hidden if kind == WIKI]  # by its own versions of each
    for d in set(topics):
        c.execute(f"update events indexed by events_current set first = ({FIRST}) where kind = ?"
                  " and pubkey = ? and d = ? and superseded_by is null and hidden_by is null",
                  (WIKI, request["pubkey"], d))
        count(c, d, request["pubkey"], -topics.count(d))
    changed(c, [row[:3] for row in hidden], request["pubkey"])


def addressed(request):
    """(kind, pubkey, d) of each address a deletion request names by a that is its author's,
    whose versions it hides (NIP-09)."""
    for t in nostr.tags(request, "a"):
        kind, pubkey, d = (t[1].split(":", 2) + ["", ""])[:3]
        if pubkey == request["pubkey"] and (kind := nostr.whole(kind, 5)) is not None:
            yield kind, pubkey, d


def dated(c, request, kind, pubkey, d):
    """An address's row (db.py) told its author asked it hidden up to a request's date, the
    later of two kept, the first kept of two alike."""
    c.execute("insert into hidden values (?, ?, ?, ?, ?) on conflict (kind, pubkey, d) do"
              " update set until = excluded.until, request = excluded.request where"
              " excluded.until > hidden.until",
              (kind, pubkey, d, request["created_at"], request["id"]))


def rehide(c):
    """The addresses' rows made of the deletion requests kept, in the order kept: a store, or
    a backup put back, from before them, whose requests hid the versions kept as they came."""
    for row in c.execute("select * from events where kind = 5 order by rowid").fetchall():
        request = event(row)
        for address in addressed(request):
            dated(c, request, *address)


def count(c, d, who, came):
    """A topic's row told that versions of an identity's came into view, came of them, or
    with came below 0 went out of it: how many versions the topic holds in view, and by how
    many identities, that identity one more when the one that came is its only one in view
    and one fewer when none of its is left, read of the index of its versions in view
    (db.py, events_first), two entries at most. So a topic's read counts nothing (kb.topic)."""
    (has,) = c.execute(
        "select count(*) from (select 1 from events indexed by events_first where kind = ? and"
        " pubkey = ? and d = ? and hidden_by is null limit 2)", (WIKI, who, d)).fetchone()
    c.execute("insert into topics (d, versions, authors) values (?, ?, ?) on conflict (d) do"
              " update set versions = versions + excluded.versions, authors = authors +"
              " excluded.authors", (d, came, (has == 1) if came > 0 else -(has == 0)))


def changed(c, events, who):
    """Each topic shown again whose shown version one of these events of an identity's, each
    its (kind, d, target), kept or hidden, can change: a version's own, and that of the
    version a reaction reacts to, its + weighed again, when the identity has a stake. One
    without weighs nothing (plus), so its reaction changes nothing and reads no more."""
    topics = {d for kind, d, _ in events if kind == WIKI}
    reacted = {to for kind, _, to in events if kind == REACTION and to}
    if reacted and staked(c, who):
        topics.update(filter(None, [recount(c, to) for to in reacted]))
    for d in topics:
        show(c, d)


def staked(c, who):
    """Whether an identity has a stake, by the ledger of the events kept (back)."""
    return bool(c.execute("select 1 from staked where pubkey = ?", (who,)).fetchone())


def share(c, who):
    """An identity's stake's share of every identity's, by the same ledger: 0 with none."""
    row = c.execute("select amount, (select sum(amount) from staked) from staked where pubkey = ?",
                    (who,)).fetchone()
    return row[0] / row[1] if row else 0


def recount(c, version):
    """A version's + weighed again (plus) and kept in its row, where show reads it, as an event
    that can change it is kept: a reaction to it by an identity with a stake, hidden too, and
    a stake come, changed or gone (back); a version kept after reactions to it has them
    weighed as it is (accept). Its topic; None, and nothing kept, when the id is no version's kept."""
    row = c.execute("select d from events where id = ? and kind = ?", (version, WIKI)).fetchone()
    if row:
        c.execute("update events set plus = ? where id = ?",
                  (plus(c, [version])[version], version))
    return row and row["d"]


def plus(c, ids):
    """The micro-VOUCH staked behind each version by its reactions: each identity's stake whose
    newest reaction to it (NIP-25, its last e tag) is + (or empty, a like). A key costs
    nothing, so one with no stake weighs nothing, and a stake split over many keys weighs what
    it does whole (OVERVIEW.md, "The knowledge base"); who has one, and how much, is the
    ledger's to say (back). Read from the reactions' index, no reaction itself, and each stake
    by its key (db.py)."""
    newest = {}  # an identity's reactions to a version come oldest first, so its last is kept
    for to, who, vote, amount in c.execute(
            "select target, events.pubkey, plus, amount from events join staked on"
            " staked.pubkey = events.pubkey where target in"
            f" ({','.join('?' * len(ids))}) and hidden_by is null"
            " order by target, events.pubkey, created_at, id", ids):
        newest[to, who] = vote * amount
    weight = dict.fromkeys(ids, 0)
    for (to, _), staked in newest.items():
        weight[to] += staked
    return weight


def backed(c, d):
    """The shares behind each version of a topic that has any, as the store keeps them (back)."""
    return dict(c.execute("select version, shares from backed where d = ?", (d,)))


def show(c, d):
    """A topic's row set again (db.py, topics): the version it shows, null when it shows none.
    That is the one backed by the most of its shares (ECONOMICS.md, "Shares in topics"); with
    none backed, of each identity's current version, one that does not defer to another
    (NIP-54), the one whose + carry the most staked VOUCH (plus). A tie goes to the
    identity whose version of the topic, of those in view, the relay kept first, then to the
    newest of its own: a version no share or stake weighs takes no topic from another
    identity's (OVERVIEW.md, "The knowledge base"). First is by the order kept, an event's
    row, since its date is its author's to say. Each version's row keeps its + (recount) and,
    while it is its author's current one and in view, that author's first (FIRST), so with
    none backed the one shown is the first entry of the index that holds those in that order
    (db.py, events_shown): one seek, however many identities wrote the topic and reacted to
    it (OVERVIEW.md, "What the relay takes"); the backed are read each, as many as shares
    were bought for. The topics' index holds the version shown alone, so it moves here: when
    another comes to be shown, the one before goes out and it is read, whole, and goes in, and
    the row says its title."""
    was, shares = shown(c, d), backed(c, d)
    own = [v for id, n in shares.items() if n and (v := c.execute(
        f"select id, created_at, plus, ({FIRST}) as first from events where id = ? and kind = ?"
        " and d = ? and hidden_by is null", (id, WIKI, d)).fetchone())]
    if own:
        now = min(own, key=lambda v: (
            -shares[v["id"]], -v["plus"], v["first"], -v["created_at"], v["id"]))
    else:
        now = c.execute(
            "select id from events indexed by events_shown where d = ? and first is not null"
            " order by defers, plus desc, first limit 1", (d,)).fetchone()
    now = now and now["id"]
    c.execute("insert into topics (d, shown) values (?, ?) on conflict (d) do update set shown ="
              " excluded.shown", (d, now))
    if was != now:
        c.execute("update topics set title = ? where d = ?", (now and title(c, now, d), d))
        if was:
            unindex(c, was)
        if now:
            index(c, now)


def title(c, version, d):
    """The title a topic's version shows, as a list says it (kb.listed) before it is cut: its
    title tag on one line, else the topic's name."""
    return " ".join((nostr.tag({"tags": head(c, version)[1]}, "title") or "").split()) or d


def shown(c, d):
    """The id of the version a topic shows, None when it shows none: its row, as show last set
    it."""
    row = c.execute("select shown from topics where d = ?", (d,)).fetchone()
    return row and row["shown"]


def counted(c, d, version):
    """(versions, authors, plus) of a topic and a version of it, as their rows keep them: how
    many versions the topic holds in view, by how many identities (count), and the version's
    + (recount). Each row is there once a version is kept, whatever is kept or hidden since
    a reader found the two."""
    return tuple(c.execute("select t.versions, t.authors, e.plus from topics t, events e where"
                           " t.d = ? and e.id = ?", (d, version)).fetchone())


def reshow(c):
    """Each topic's row and the topics' index made again of the versions kept, where there is
    not a row for each topic or the index does not hold as many versions as the topics show: a
    store, or a backup put back, from before the rows, or from when the index held every
    version kept or was FTS5's (topic_words, dropped), or from when any key's + counted or a
    version's row did not keep what orders it, or a topic's row did not count its versions
    (upgrade): each current version's author's first (FIRST) and each version's + (recount)
    are set first, and each row's counts (count) last, read of every version in view. Its
    shares and its stakes are its relay's to set (back)."""
    topics = [d for (d,) in c.execute(
        "select distinct d from events where kind = ? and d is not null", (WIKI,))]
    if tuple(c.execute("select count(*), count(shown) from topics").fetchone()) == (
            len(topics), c.execute("select docs from topic_totals").fetchone()[0]):
        return
    c.execute("drop table if exists topic_words")
    for table in ("topics", "topic_terms", "topic_lengths"):
        c.execute(f"delete from {table}")
    c.execute("update topic_totals set docs = 0, title = 0, content = 0")
    c.execute("update events set plus = 0 where kind = ?", (WIKI,))
    c.execute(f"update events set first = ({FIRST}) where kind = ? and superseded_by is null"
              " and hidden_by is null", (WIKI,))
    for (to,) in c.execute("select distinct target from events where target is not null and"
                           " exists (select 1 from staked where staked.pubkey = events.pubkey)"
                           ).fetchall():
        recount(c, to)
    for d in topics:
        show(c, d)
    c.execute("update topics set (versions, authors) = (select count(*), count(distinct pubkey)"
              " from events where kind = ? and d = topics.d and hidden_by is null)", (WIKI,))


def resentence(c):
    """The index of the topics' sentences made of every version kept, where it holds none: a
    store, or a backup put back, from before it."""
    if c.execute("select 1 from sentences limit 1").fetchone():
        return
    for row in c.execute("select * from events where kind = ?", (WIKI,)).fetchall():
        sentenced(c, event(row), row["d"])


def back(c, led):
    """The shares behind each version and each stake, as a ledger has them
    (ledger.Ledger.backing, staked), kept in place of the store's, and each topic shown again
    that they can change: one whose shares differ, and one an identity whose stake came,
    changed or went reacted to a version of, that version's + weighed again. The relay's are its
    ledger's of every event kept, set as it starts and as it keeps a money event; a test's or
    the simulation's, its ledger's at its own clock."""
    was, topics = {}, set()
    for d, version, shares in c.execute("select d, version, shares from backed"):
        was.setdefault(d, {})[version] = shares
    now = {d: behind for d in list(led.backs) if (behind := led.backing(d))}
    for d in {*was, *now}:
        if was.get(d) != now.get(d):
            c.execute("delete from backed where d = ?", (d,))
            c.executemany("insert into backed values (?, ?, ?)",
                          [(d, version, shares) for version, shares in now.get(d, {}).items()])
            topics.add(d)
    had = dict(c.execute("select pubkey, amount from staked").fetchall())
    staked = {who: n for who, n in led.staked.items() if n}
    c.executemany("delete from staked where pubkey = ?", [(who,) for who in had.keys() - staked])
    c.executemany("insert or replace into staked values (?, ?)",
                  [(who, n) for who, n in staked.items() if had.get(who) != n])
    for who in {who for who in had.keys() | staked.keys() if had.get(who) != staked.get(who)}:
        topics.update(filter(None, [recount(c, to) for (to,) in c.execute(
            "select distinct target from events where pubkey = ? and kind = ? and target is not"
            " null", (who, REACTION)).fetchall()]))
    for d in topics:
        show(c, d)
    trials(c, led)


def trials(c, led):
    """The open trials as a ledger has them (ledger.Ledger.trials), kept in place of the store's:
    what a topic's read and an answer say of them (trialled)."""
    now = {t.id: (t.topic, t.by, t.n, t.left, t.asset, str(t.least))
           for open_ in led.trials.values() for t in open_.values()}
    was = {r["id"]: tuple(r[k] for k in ("d", "funder", "amount", "left", "asset", "least"))
           for r in c.execute("select * from trialled")}
    c.executemany("delete from trialled where id = ?", [(id,) for id in was.keys() - now.keys()])
    c.executemany("insert or replace into trialled values (?, ?, ?, ?, ?, ?, ?)",
                  [(id, *t) for id, t in now.items() if was.get(id) != t])


def trialled(c, d):
    """A topic's open trials as the store keeps them (trials): [{"each": micro-VOUCH a refund,
    "left": the refunds left, "by": the funder, "asset" and "least": the least payment that
    earns one}], the most each first, then the first set."""
    return [{"each": r["amount"], "left": r["left"], "by": r["funder"], "asset": r["asset"],
             "least": r["least"]}
            for r in c.execute("select * from trialled where d = ? order by amount desc,"
                               " rowid", (d,))]


def event(row):
    """An event as it travels, from its row."""
    return {"id": row["id"], "pubkey": row["pubkey"], "created_at": row["created_at"],
            "kind": row["kind"], "tags": json.loads(row["tags"]), "content": row["content"],
            "sig": row["sig"]}


def at(c, row):
    """The version the topics' index holds by a row, whole."""
    return event(c.execute("select * from events where rowid = ?", (row,)).fetchone())


def get(c, id):
    """An event by its id, a superseded version too; None when none is kept or it is hidden."""
    row = c.execute("select * from events where id = ? and hidden_by is null", (id,)).fetchone()
    return row and event(row)


def in_view(c, id):
    """Whether an event is in Vouch's views, as a REQ not naming it by id gives it: kept, not
    hidden, not a superseded version."""
    return bool(c.execute("select 1 from events where id = ? and hidden_by is null and"
                          " superseded_by is null", (id,)).fetchone())


def unlinked(text):
    """A text as its words are searched: a link's own, its target left out; one no ) closes
    stays as it is."""
    return LINKED.sub(lambda m: m[0] if m[1] == "" else "]", text)


def fold(text):
    """A text lowercased one character for one, as FTS5's unicode61 folds it: composed first
    (NFC), so a letter and its accent are one, and İ, the one Python lowers to two, to i, where
    a dot apart would split the word."""
    return unicodedata.normalize("NFC", text).replace("\u0130", "i").lower()


def words(text):
    """The words a search matches on: folded (fold), no stop words, NIP-50's key:value extensions
    left out (none is supported): what stands between whitespace with a colon inside it. Read
    in one pass, whatever the text holds. A word is letters and digits, as FTS5's unicode61
    splits them (its Unicode 6.1 aside: stemmed), so an underscore joins none."""
    text = " ".join(w for w in fold(text).split() if ":" not in w[1:-1])
    return list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", text) if w not in STOP))


def too_many(text, what):
    """Why a text is refused as what it is, a search or an ask; None when it is matched: it
    holds more words than MAX_WORDS."""
    return f"{what} holds at most {MAX_WORDS} different words" \
        if len(words(text)) > MAX_WORDS else None


def refusal(f):
    """Why a filter is refused, as a CLOSED message's reason after `invalid:`; None when it is
    answered: NIP-01's reasons (nostr.filter_problem), or its search too many words."""
    return nostr.filter_problem(f) or too_many(f.get("search", ""), "a search")


def ids(c, f):
    """The ids of the events a filter holds, as NIP-01 says: newest first, at most its limit
    (MAX_LIMIT); with search, best match first (NIP-50). Hidden events never, superseded
    versions only when asked for by id."""
    if f.get("limit") == 0 or any(f[k] == [] for k in f if k in nostr.LISTS or nostr.letter(k)):
        return []
    where, args = ["e.hidden_by is null"], []
    if "ids" not in f:
        where.append("e.superseded_by is null")
    for k, col in (("ids", "e.id"), ("authors", "e.pubkey"), ("kinds", "e.kind")):
        if k in f:
            where.append(f"{col} in ({','.join('?' * len(f[k]))})")
            args += f[k]
    for k, values in f.items():
        if name := nostr.letter(k):
            where.append("exists (select 1 from tags t where t.event = e.id and t.name = ? and"
                         f" t.value in ({','.join('?' * len(values))}))")
            args += [name, *values]
    for k, than in (("since", ">="), ("until", "<=")):
        if k in f:
            where.append(f"e.created_at {than} ?")
            args.append(min(f[k], LATEST))
    limit = min(f.get("limit", MAX_LIMIT), MAX_LIMIT)
    if "search" in f:
        if not (said := words(f["search"])):
            return []
        sql = ("select e.id from words w join events e on e.rowid = w.rowid where words match ?"
               f" and {' and '.join(where)} order by bm25(words), w.rowid limit ?")  # a tie to
        # the event kept first, so a search's answers, read on by a cursor, are one order
        args = [match(said), *args, limit]
    else:
        sql = (f"select e.id from events e where {' and '.join(where)}"
               " order by e.created_at desc, e.id limit ?")
        args.append(limit)
    return [r["id"] for r in c.execute(sql, args)]


def page(c, ids, most):
    """(events, the ids left): the first of ids' events, in their order, read till they hold
    most bytes of content and tags, the one that passes it the last: a filter's are read by its
    ids as their reader takes them (relay.Connection.handle), never whole. The bytes are those
    JSON writes them in, as their reader is sent them: the tags' as kept (accept), the
    content's by SQLite's json_quote, which escapes what json.dumps does, ensure_ascii off,
    each in as many bytes. One hidden since it was found is left out."""
    got, held, n = [], 0, 0
    for n, id in enumerate(ids, 1):
        if row := c.execute("select *, length(cast(json_quote(content) as blob)) +"
                            " length(cast(tags as blob)) as bytes from events where id = ? and"
                            " hidden_by is null", (id,)).fetchone():
            got.append(event(row))
            held += row["bytes"]
            if held >= most:
                break
    return got, ids[n:]


def cut(c, ids, limit, most):
    """(events, taken): the first of ids' events as an answer in one body holds them (OVERVIEW.md,
    "What the relay takes"), at most limit of them and most bytes (page), and how many of ids
    that took: fewer than ids holds when more are left for the answer after."""
    events, left = page(c, ids[:limit], most)
    return events, len(ids[:limit]) - len(left)


def query(c, f, skip=0, most=math.inf):
    """(events, next): the events a filter holds, whole and in its order (ids), past the first
    skip of them, at most its limit and most bytes (cut), and how many to skip to read on, None
    when no more are left of the MAX_LIMIT it holds at most."""
    limit = f.get("limit", MAX_LIMIT)
    left = ids(c, {**f, "limit": skip + limit + 1})[skip:]
    events, taken = cut(c, left, limit, most)
    return events, skip + taken if 0 < taken < len(left) else None


def after(c, index, column, value, cursor, most):
    """(events, last, more): a list an index keeps oldest first by what a column says (a
    thread's replies by their root, a topic's comments by their topic; db.py), read on from the
    event cursor names as an answer in one body holds it (on)."""
    return on(c, f"events indexed by {index} where {column} = ?", [value], cursor, most)


def reviews(c, at, cursor, most):
    """(events, last, more): the comments rooted on a thing by its NIP-73 id (NIP-22's I), newest
    first, as on reads them: found by the tags' index (db.py), the thing's rows alone, its kind
    named +kind so SQLite walks no index of every comment by date."""
    return on(c, "events where id in (select event from tags where name = 'I' and value = ?) and"
              f" +kind = {COMMENT} and hidden_by is null", [at], cursor, most, newest=True)


def notified(c, who, since, cursor, most):
    """(events, last, more): what an identity is notified of, as after reads its lists: the
    events in view (in_view), each once, but its own, dated since or after, that tag it by p,
    as a Nostr client notifies one, found as a REQ's #p finds them (db.py, tags), a follow list
    aside, which is no message to those it names; and what those it follows post (POSTS), by a
    seek of each one's (db.py, events_author), not of all posts since."""
    them, since = follows(c, who), max(0, min(since, LATEST))
    return on(c, "events where id in (select event from tags where name = 'p' and value = ?"
              " union all select id from events indexed by events_author where pubkey in"
              f" ({','.join('?' * len(them))}) and kind in {POSTS} and created_at >= ?) and"
              f" kind != {FOLLOWS} and pubkey != ? and hidden_by is null and superseded_by is"
              " null and created_at >= ?", [who, *them, since, who, since], cursor, most)


def current(c, kind, who):
    """An identity's event of a replaceable kind (NIP-01), its profile (0) or its follow list
    (FOLLOWS): its current one, None when it has none or that one is hidden."""
    row = c.execute("select * from events indexed by events_current where kind = ? and"
                    " pubkey = ? and d = '' and superseded_by is null and hidden_by is null",
                    (kind, who)).fetchone()
    return row and event(row)


def follows(c, who):
    """The identities an identity follows: those its follow list tags by p, each once."""
    listed = current(c, FOLLOWS, who) or {"tags": []}
    return list(dict.fromkeys(t[1] for t in nostr.tags(listed, "p")))


def followers(c, who, cursor):
    """(pubkeys, last, more): the identities whose follow list tags one by p, as their lists
    were dated, a page of MAX_LIMIT read on from the list cursor names (position): the last
    list read, cursor when none was, and whether more are left. Found by the tags' index, its
    kind named +kind so SQLite walks no index of every follow list by date (reviews)."""
    rows = c.execute(
        "select id, pubkey from events where id in (select event from tags where name = 'p' and"
        " value = ?) and +kind = ? and superseded_by is null and hidden_by is null and"
        " (created_at, id) > (?, ?) order by created_at, id limit ?",
        (who, FOLLOWS, *position(c, cursor), MAX_LIMIT + 1)).fetchall()
    page = rows[:MAX_LIMIT]
    return [r["pubkey"] for r in page], page[-1]["id"] if page else cursor, len(rows) > len(page)


def on(c, rows, args, cursor, most, newest=False):
    """(events, last, more): the events rows holds (a from and its where, of args), oldest first
    or newest first, read on from the event cursor names as an answer in one body holds them
    (cut): its events, the id of the last one read, cursor when none was, and whether more are
    left."""
    than, order = ("<", " desc") if newest else (">", "")
    ids = [r["id"] for r in c.execute(
        f"select id from {rows} and (created_at, id) {than} (?, ?) order by created_at{order},"
        f" id{order} limit ?", (*args, *position(c, cursor, newest), MAX_LIMIT + 1))]
    events, taken = cut(c, ids, MAX_LIMIT, most)
    return events, ids[taken - 1] if taken else cursor, taken < len(ids)


def head(c, id):
    """(pubkey, tags, the tags' bytes, the host a version's URLs are on) of an event by its id:
    its row's head, its content not read, for a line that says no more of it (kb.versions)."""
    pubkey, tags, site = c.execute("select pubkey, tags, site from events where id = ?",
                                   (id,)).fetchone()
    return pubkey, json.loads(tags), len(tags.encode()), site


def position(c, cursor, newest=False):
    """Where a list kept oldest first, or newest first, is read on from: the (created_at, id) of
    the event a cursor names, the last one an answer held, or with none what comes before every
    event, or newest first after every one."""
    if not cursor:
        return (LATEST, "") if newest else (-1, "")
    if not (row := c.execute("select created_at from events where id = ?", (cursor,)).fetchone()):
        raise LookupError(f"no event {cursor}: a cursor is an answer's next")
    return row["created_at"], cursor


def match(said):
    """An FTS5 query for any of the words, each quoted, so none is read as an operator."""
    return " OR ".join(f'"{w}"' for w in said)


def heard(e):
    """A new event's words as a live subscription's search is matched on them, any of the
    search's, unstemmed."""
    text = " ".join([e["content"]] + [t[1] for t in e["tags"]
                                     if t[0] in ("d", "title", "summary") and len(t) > 1])
    return set(words(text.replace("-", " ")))
