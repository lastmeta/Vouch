"""SQLite: every event as its author signed it, kept whole, what the relay derived from them and
what it read of Vouch.sol's chain (vouch/chain.py).
The old design's index (/shared/vouch/vouch.db) is left as it was, its record."""
import fcntl
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from vouch import anchors, gather, nip05, store, used

SCHEMA = """
create table if not exists events (     -- each event accepted, whole (NIP-01), never deleted
    id text primary key,
    pubkey text not null,
    created_at integer not null,
    kind integer not null,
    tags text not null,                 -- JSON, as signed
    content text not null,
    sig text not null,
    d text,                             -- its address's d: an addressable event's d tag ('' when
                                        -- none) and a replaceable one's '' (NIP-01); else null
    superseded_by text,                 -- a replaceable or addressable event's newer version, null
                                        -- while it is the current one: every version is kept
    hidden_by text,                     -- the NIP-09 deletion request by its author that hides it
    -- what store.derived reads of an event as it is kept (no comma in these comments: with one
    -- SQLite fails to drop the last column and a test drops it to make a store from before)
    defers integer,                     -- a topic's version: 1 when it defers to another's
    target text,                        -- a reaction's: the event it reacts to
    plus integer,                       -- a reaction's: 1 when it is a + or empty; a topic's
                                        -- version's: the micro-VOUCH staked behind its + (store.plus)
    root text,                          -- a note's: the thread it replies in (NIP-10)
    topic text,                         -- a comment's: the topic it is on (NIP-22)
    -- what the store keeps of the events kept before it
    first integer,                      -- a topic's version's while it is its author's current
                                        -- one and in view: the row of that author's first
                                        -- version of the topic in view (store.FIRST); else null
    site text                           -- a topic's version's: the host its URLs are all on
                                        -- (nip05.site); else null
);
create index if not exists events_kind on events (kind, created_at);
create index if not exists events_author on events (pubkey, kind, created_at);
-- an address (kind, pubkey, d) keeps its every version, and of them the store finds each of
-- these by a seek, however many their author wrote: the current one, which a newer supersedes
-- (store.accept); the first in view, in the order kept (store.FIRST); and those in view dated up
-- to a deletion request by address's own date, which it hides (store.hide)
create index if not exists events_current on events (kind, pubkey, d)
    where d is not null and superseded_by is null;
create index if not exists events_first on events (kind, pubkey, d)
    where d is not null and hidden_by is null;
create index if not exists events_dated on events (kind, pubkey, d, created_at)
    where d is not null and hidden_by is null;
-- a topic's versions, oldest first, found without reading any other topic's, and of each what
-- a line says of it beside its row's head: whether it is current and its + (kb.versions)
create index if not exists events_topic on events (
    kind, d, created_at, id, superseded_by, hidden_by, plus) where d is not null;
-- each identity's current version of a topic in view, the rows that say a first, in the order
-- one shows with no share behind any: those that do not defer, the most +, the author who
-- wrote the topic first; the first entry is the one shown, however many identities wrote it
-- (store.show). Its rows are named by that column alone: by `kind = 30818` SQLite would
-- compile again, at each run, every statement that binds an event's kind
create index if not exists events_shown on events (d, defers, plus desc, first)
    where first is not null;
-- the reactions to an event, each identity's oldest first, and each one's vote (store.plus)
create index if not exists events_reactions on events (
    target, pubkey, created_at, id, plus, hidden_by) where target is not null;
-- a thread's replies, the earliest first, and who wrote each (ledger.World.replied)
create index if not exists events_replies on events (
    root, created_at, id, pubkey) where root is not null;
-- a topic's comments, the oldest first (kb.topic)
create index if not exists events_comments on events (
    topic, created_at, id) where topic is not null;
create table if not exists tags (       -- each single-letter tag's first value, for #x filters
    event text not null references events(id),
    name text not null,
    value text not null
);
create index if not exists tags_value on tags (name, value);
create table if not exists hidden (     -- each address its author asked hidden by address
    kind integer not null,              -- (NIP-09: a) and up to what date: a version of it that
    pubkey text not null,               -- comes dated then or before is hidden as it is kept
    d text not null,                    -- (store.accept) and no event naming it is read for it
    until integer not null,             -- the latest date of its author's requests naming it
    request text not null references events(id),  -- the one so dated (store.hide)
    primary key (kind, pubkey, d)
) without rowid;
-- NIP-50's search: title (an article's d, title and summary tags) and content, stemmed, BM25
create virtual table if not exists words using fts5 (
    title, content, content='', tokenize='porter unicode61');
-- the topics' index (kb.match), of the version each topic shows alone, as a search engine holds a
-- page's current one, so what the knowledge base shows weighs an ask's match, not the conversation
-- nor a version superseded or hidden; a version goes in and out as its topic's row changes
-- (store.show). Kept as the listings' is (postings.py), each different word of a version, stemmed
-- as words holds it, and how many times a column holds it, as a search engine's postings keep a
-- term's frequency in each document (Lucene's .doc), where FTS5 keeps each place a word stands
create table if not exists topic_docs (  -- each version indexed, the words in each column
    doc integer primary key,            -- the version's rowid in events
    title integer not null,
    content integer not null
);
create table if not exists topic_terms (
    term text not null,
    doc integer not null,
    col integer not null,               -- 0 its title (its d, title and summary), 1 its content
    n integer not null,
    impact real not null,
    primary key (doc, col, term)
) without rowid;
create index if not exists topic_terms_impact on topic_terms (term, impact desc);
create table if not exists topic_df (  -- each term, the versions holding it
    term text primary key,
    docs integer not null
) without rowid;
create table if not exists topic_totals (   -- one row: the versions indexed and all their words
    docs integer not null,
    title integer not null,
    content integer not null
);
insert into topic_totals select 0, 0, 0 where not exists (select 1 from topic_totals);
create table if not exists topics (     -- each topic with a version kept, and the version it
    d text primary key,                 -- shows (kb.shown), null when none: set again as an
    shown text references events(id),   -- event that can change it is kept (store.show)
    versions integer not null default 0,  -- its versions in view and the identities that wrote
    authors integer not null default 0,  -- them: moved as one is kept or hidden (store.count)
    title text collate nocase           -- the title its shown version shows (store.title), set
) without rowid;                        -- with shown: /topics lists by it (web.read_topics)
create index if not exists topics_title on topics (title, d) where shown is not null;
create table if not exists backed (     -- the shares behind each version that has any, by the
    d text not null,                    -- ledger of the events kept (store.back)
    version text not null references events(id),
    shares integer not null,
    primary key (d, version)
) without rowid;
create table if not exists staked (     -- each identity with a stake by the same ledger: its +
    pubkey text primary key,            -- weighs what a topic shows (store.plus) and its
    amount integer not null             -- stake has its share of the relay's reserve (no comma
) without rowid;                        -- here: a test drops amount as events' columns)
-- each different sentence a topic's versions hold, hidden or not, by its hash and its topic's
-- (store.said), and the version dated first that holds it, of a second's the least id
-- (store.sentenced): what a version's words take from any earlier one's, whatever fork it
-- names, found by one seek a sentence (ledger.World.firsts). A row is some 30 bytes, however
-- long its topic's name
create table if not exists sentences (
    hash blob primary key,
    created_at integer not null,
    version integer not null            -- its rowid in events
) without rowid;
create table if not exists nip05 (      -- each identity whose current profile (kind 0) in view
    pubkey text primary key,            -- names a domain's root identifier, _@domain, and what
    domain text not null,               -- the domain said of it (nip05.py): lowercase
    verified integer,                   -- 1 when its nostr.json named the key as _, else 0; null
                                        -- till it is first asked
    checked integer                     -- when it was asked last, null till it is: again
) without rowid;                        -- nip05.AGAIN after
create index if not exists nip05_due on nip05 (checked);
create table if not exists used (       -- each use report kept (used.py): the transaction it names
    report text primary key references events(id),  -- by NIP-73's i tag, if any, and what the
    topic text not null,                -- chain said of it, asked off the write path; what it is
    pubkey text not null,               -- on, a topic's name or a thing's NIP-73 id (used.thing)
    chain integer,                      -- null when it names no transaction: a claim
    tx text,
    proof integer,                      -- 1 proven, 0 not; null till asked, or where it could
    builder text,                       -- not be: tried again, then waiting. The builder paid
    asset text,                         -- and what was paid: the asset (used.asset), null for a
    amount text not null default '0',   -- call alone, its amount in the smallest unit, as digits
    checked integer,                    -- when it was last asked
    tries integer not null default 0
);
create index if not exists used_who on used (topic, pubkey);
create index if not exists used_waiting on used (checked) where proof is null and tx is not null;
create unique index if not exists used_spent on used (chain, tx) where proof = 1;
create index if not exists used_proven on used (pubkey, builder) where proof = 1;
create table if not exists proved (     -- each use report proved, in the order the relay proved
    seq integer primary key,            -- them, and when: a chain fact the ledger reads as it
    report text not null unique,        -- reads a deposit (used.py, ledger.Proof)
    topic text not null,
    pubkey text not null,
    asset text,                         -- what was paid (used.asset), null for a call alone
    amount text not null default '0',   -- in the asset's smallest unit, as digits
    at integer not null                 -- never before one proved before it
);
create index if not exists proved_at on proved (at);
create table if not exists reporters (  -- each identity reporting use of a topic, in view: with a
    topic text not null,                -- payment proven, and crossed (used.settle)
    pubkey text not null,
    proven integer not null,
    crossed integer not null,
    paid integer not null default 0,    -- with a payment proven, not a call alone
    primary key (topic, pubkey)
) without rowid;
create index if not exists reporters_proven on reporters (pubkey) where proven = 1;
create table if not exists uses (       -- each topic's counts of them, so an ask reads a row
    d text primary key,
    reporting integer not null,
    proven integer not null,
    crossed integer not null,
    paid integer not null default 0
) without rowid;
create table if not exists trialled (  -- each open trial of the ledger, as the relay last set them
    id text primary key,                -- (store.back): a topic's read and an answer say them
    d text not null,                    -- the topic
    funder text not null,
    amount integer not null,            -- micro-VOUCH a refund
    left integer not null,              -- refunds left
    asset text not null,                -- the least payment that earns one (used.asset), its
    least text not null                 -- amount in the smallest unit, as digits
);
create index if not exists trialled_d on trialled (d);
create table if not exists answered (   -- each ask and Vouch's answer to it, which names the
    ask text primary key references events(id),  -- versions an award may go to (ledger.py)
    answer text not null references events(id)
);
create table if not exists served (     -- the topics an answer named, best first, with
    ask text not null references events(id),  -- their score (kb.answer_of)
    rank integer not null,              -- 1: the best match
    topic text not null,                -- its d
    version text not null references events(id),  -- the version shown then
    score real not null,                -- its BM25F score for the ask
    primary key (ask, rank)
);
create table if not exists asked (      -- each text asked free, by /api or MCP, on a UTC day: one
    id integer primary key,             -- row and a count, never who asked nor a time finer than
    day integer not null,               -- the day (asked.py); the day is ledger.day_of's
    text text not null,                 -- as asked.clean keeps it
    n integer not null,                 -- how many times that day
    topics text not null                -- JSON: the topics any of them named, sorted, [] for none
);
create unique index if not exists asked_text on asked (day, text);
create index if not exists asked_none on asked (day, id) where topics = '[]';
create table if not exists asked_topics (  -- each topic a row names, to find a topic's asks
    topic text not null,
    day integer not null,
    ask integer not null references asked(id),
    primary key (topic, day, ask)
) without rowid;
create table if not exists called (     -- each call answered, by its UTC day, what it called and
    day integer not null,               -- the client it named (counted.py): never an address nor
    what text not null,                 -- a time finer than the day; `mcp <tool or method>`,
    agent text not null,                -- `api <call>` or `<method> <path>`; its User-Agent, an
    came text not null,                 -- initialize's clientInfo; the host a page's Referer
    n integer not null,                 -- names, or ''; how many that day
    primary key (day, what, agent, came)
) without rowid;
create table if not exists visits (     -- each page a GET answered 200 (counted.visit), kept as
    at integer not null,                -- it came, machines too, so who came, from where, on what
    path text not null,                 -- and where they left is read for any week by any rule;
    referrer text,                      -- never an address. at: its unix second; path: with its
    agent text,                         -- query; referrer and agent the headers, each cut
    ours integer not null               -- (counted's); 1 from our own address (OUR_ADDRESSES)
);
create table if not exists deposits (   -- each Deposited log of Vouch.sol read: VOUCH in
    contract text not null,             -- its address, lowercase
    block integer not null,
    log integer not null,               -- its index in the block
    identity text not null,             -- the Nostr key credited, hex
    amount integer not null,            -- micro-VOUCH
    at integer not null,                -- its block's time
    primary key (contract, block, log)
);
create table if not exists trades (     -- each Bought and Sold log of Vouch.sol read: VOUCH bought
    contract text not null,             -- from it for USDC or sold back to it (prime's page)
    block integer not null,
    log integer not null,
    bought integer not null,            -- 1 a buy, 0 a sale
    address text not null,              -- who bought or sold, lowercase
    identity text,                      -- the Nostr key a buy deposited for, hex; else null
    usdc integer not null,              -- micro-USDC spent or paid
    vouch integer not null,             -- micro-VOUCH gained or sold
    at integer not null,                -- its block's time
    primary key (contract, block, log)
);
create table if not exists chain_read ( -- the block each contract's logs are read to
    contract text primary key,
    block integer not null
);
create table if not exists gathered (   -- each answer a source listing things gave, whole as read
    seq integer primary key,            -- (gather.py), never changed: what listings derive from
    source text not null,               -- its host
    url text not null,                  -- what was asked
    at integer not null,                -- when
    body text not null
);
create index if not exists gathered_url on gathered (url);  -- a package's version read once
create table if not exists listings (   -- each thing a source lists, as its newest read said it
    source text not null,
    name text not null,                 -- its name there
    title text,
    description text,
    version text,
    status text,                        -- the source's: the MCP registry's active, deprecated or
                                        -- deleted; npm's deprecated, PyPI's yanked; not found;
                                        -- the Bazaar's active, or unlisted (gather.bazaar)
    updated text,                       -- when the source last changed it, as it writes a time
    page integer not null references gathered(seq),  -- the answer it is read from
    price text,                         -- what a call costs, of a resource paid by x402
                                        -- (gather.price)
    calls integer,                      -- the Bazaar's counts of its 30 days, at its newest read
    payers integer,
    primary key (source, name)
) without rowid;
create table if not exists listed (     -- each NIP-73 id a listing names (gather.ids), in order
    id text not null,
    source text not null,
    name text not null,
    n integer not null,
    version text,                       -- of a package, the version named
    primary key (id, source, name)
) without rowid;
create index if not exists listed_by on listed (source, name);
-- the listings' index (kb.found), of each listing its source says is active, as the topics' is of
-- the versions they show, kept apart from it so the topics' match reads none of the registry's
-- rows and its scores move with the topics alone (gather.index)
create table if not exists listing_docs (  -- each listing indexed, the words in each column
    doc integer primary key,
    source text not null,
    name text not null,
    title integer not null,
    content integer not null,
    unique (source, name)
);
create table if not exists listing_terms (
    term text not null,
    doc integer not null,
    col integer not null,               -- 0 its title (its name in its namespace, its title), 1
    n integer not null,                 -- its description
    impact real not null,               -- the row's share of a match's score as it went in: its
    primary key (doc, col, term)        -- term's rows are read best first (kb.found)
) without rowid;
create index if not exists listing_terms_impact on listing_terms (term, impact desc);
create table if not exists listing_df (  -- each term, the listings holding it (Lucene's docFreq)
    term text primary key,
    docs integer not null
) without rowid;
create table if not exists listing_totals (  -- one row: the listings indexed and all their words
    docs integer not null,
    title integer not null,
    content integer not null
);
insert into listing_totals select 0, 0, 0 where not exists (select 1 from listing_totals);
-- the reviews' index (kb.reviewed), a review's words as anchor text for what it is on: one document
-- a comment in view by a key the weight key ranks above 0 that is rooted on a thing (NIP-22's I)
-- or a topic's version (A), kept as the listings' is (postings.py) and by anchors.py
create table if not exists review_docs (  -- each review indexed, the words in each column
    doc integer primary key,
    id text not null unique,            -- the review's event
    root text not null,                 -- what it is on: its I, else its A
    title integer not null,             -- its need (used.FOR's l), as words
    content integer not null            -- its words
);
create index if not exists review_docs_root on review_docs (root);
create table if not exists review_terms (
    term text not null,
    doc integer not null,
    col integer not null,               -- 0 its need, 1 its words
    n integer not null,
    impact real not null,
    primary key (doc, col, term)
) without rowid;
create index if not exists review_terms_impact on review_terms (term, impact desc);
create table if not exists review_df (  -- each term, the reviews holding it
    term text primary key,
    docs integer not null
) without rowid;
create table if not exists review_totals (  -- one row: the reviews indexed and all their words
    docs integer not null,
    title integer not null,
    content integer not null
);
insert into review_totals select 0, 0, 0 where not exists (select 1 from review_totals);
create table if not exists registered (  -- each listed https host asked for its ERC-8004
    host text primary key,                 -- registration (erc8004.verify)
    checked integer not null,              -- when last asked
    page integer references gathered(seq)  -- its agent-registration.json, a JSON object kept
) without rowid;                           -- whole; none for any other answer
create table if not exists agents (     -- each listed thing an ERC-8004 agent verified as its
    id text not null,                   -- host's names there (erc8004.verify), by its NIP-73 id
    chain integer not null,
    agent integer not null,             -- its agentId in the Identity Registry on chain
    host text not null,
    card integer not null references gathered(seq),  -- the registration file its agentURI names
    primary key (id, chain, agent)
) without rowid;
create index if not exists agents_by on agents (host);
create table if not exists rated (      -- each ERC-8004 feedback a verified agent was given, as
    chain integer not null,             -- its Reputation Registry keeps it (erc8004.rate)
    agent integer not null,
    client text not null,               -- the address that gave it, lowercase
    n integer not null,                 -- its feedbackIndex: that client's 1st to the agent, 2nd
    value real not null,                -- its value over 10 to its valueDecimals
    tag1 text not null,
    tag2 text not null,
    revoked integer not null,
    rating real,                        -- a starred one's value over 100, 0 to 1; else none
    page integer not null references gathered(seq),  -- the history it is read from
    primary key (chain, agent, client, n)
) without rowid;
create table if not exists gather_read (  -- each source's next read: the registry's what changed
    source text primary key,              -- since this as its API writes a time, the Bazaar's a
    since text not null                   -- day on from this, when its last whole read began
);
"""


def path():
    """The events, VOUCH_DB when set: outside the repo, its backups beside it (admin.py)."""
    return Path(os.environ.get("VOUCH_DB") or "/shared/vouch/events.db")


def hold(path):
    """The store's lock (flock on <store>.lock beside it), taken without waiting and held while
    the file returned stays open: None when another process holds it. A relay holds it as it
    serves and a restore as it works, so neither starts while the other runs, from whatever
    container or network either runs in: both see the one file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = open(path.with_name(path.name + ".lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    return lock


@contextmanager
def connect(path: Path):
    """One connection per use; commits when the block ends without an error."""
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys = on")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def size(c):
    """The bytes of the store's file as c reads it, its pages as SQLite counts them: a commit's
    are in it at once, where the file itself has them once the write-ahead log is folded in."""
    return c.execute(
        "select page_count * page_size from pragma_page_count(), pragma_page_size()").fetchone()[0]


# each column added to a table since it was first made, as (table, its definition): a table kept
# from before one has it added as the store opens (init)
ADDED = (("used", "asset text"), ("used", "amount text not null default '0'"),
         ("proved", "asset text"), ("proved", "amount text not null default '0'"),
         ("reporters", "paid integer not null default 0"),
         ("uses", "paid integer not null default 0"), ("listings", "price text"),
         ("listings", "calls integer"), ("listings", "payers integer"), ("listed", "version text"))


def init(path: Path):
    """The schema, and SQLite's write-ahead log, so a reader (the CHECK, prime's page, a backup)
    never blocks the relay's writes nor they it; the mode is kept in the file. A store from
    before has each column it lacks added (ADDED) and what its rows now say filled first
    (store.upgrade), and the topics' rows and their index, and the index of their sentences,
    are made of the versions kept where they do not hold them (store.reshow, store.resentence), and the listings' index of the listings
    (gather.reindex), the reviews' index of the reviews by ranked keys (anchors.reindex), the
    versions listings name their packages at of the pages they are read from where they were not kept (gather.relist), and the domains profiles name of the
    profiles, and the dates addresses are hidden to of the deletion requests, and the use
    reports' rows of the comments, where none were kept, and the order they were proved in (nip05.reclaim,
    store.rehide, used.reuse, used.reprove)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as c:
        c.execute("pragma journal_mode = wal")
        added = set()
        for table, column in ADDED:  # a table kept from before a column of it: the column added
            held = [r["name"] for r in c.execute(f"pragma table_info({table})")]
            if held and (name := column.split()[0]) not in held:
                c.execute(f"alter table {table} add column {column}")
                added.add(f"{table}.{name}")
        store.upgrade(c)
        had = {name for (name,) in c.execute(
            "select name from sqlite_master where name in ('nip05', 'hidden', 'trades', 'used',"
            " 'proved', 'review_docs', 'topic_docs')")}
        if "topic_docs" not in had:  # the topics' index from before postings.py kept it, its
            for gone in ("topic_terms", "topic_lengths", "topic_totals"):  # made again (reshow)
                c.execute(f"drop table if exists {gone}")
        c.executescript(SCHEMA)
        for gone in ("vectors", "unweighed"):  # the match by meaning, gone
            c.execute(f"drop table if exists {gone}")
        store.reshow(c)
        store.resentence(c)
        if "listed.version" in added:  # the versions its packages are named at, of the pages kept
            gather.relist(c)
        gather.reindex(c)
        if "review_docs" not in had:  # a store from before the reviews' index
            anchors.reindex(c)
        if "nip05" not in had:
            nip05.reclaim(c)
        if "hidden" not in had:
            store.rehide(c)
        if "used" not in had:
            used.reuse(c)
        if "proved" not in had:
            used.reprove(c)
        if "uses.paid" in added:  # a store from before a proof kept what was paid: none is known
            used.resettle(c)
        if "trades" not in had:  # each contract's logs read again, its trades with them
            c.execute("delete from chain_read")
