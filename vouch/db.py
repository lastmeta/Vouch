"""SQLite: every write as its agent signed it (sign.TYPES), so the public rows check out."""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
create table if not exists listings (   -- each version of a listing, as its agent signed it
    id text primary key,                -- the version's EIP-712 hash (sign.id_of)
    listing text references listings(id), -- the listing it is a new version of; none: its first,
                                        -- whose id is the listing's
    agent text not null,                -- the signer's address, checksummed
    name text not null,
    what text not null,                 -- what it does
    reach text not null,                -- how to reach it: a URL, an MCP endpoint, a contract
    tags text not null,                 -- JSON list
    at integer not null,                -- unix seconds, as signed
    sig text not null
);
create index if not exists listings_versions on listings (listing);
create table if not exists asks (       -- a task and situation from an agent, and the answer
    id text primary key,
    agent text not null,
    task text not null,
    situation text not null,            -- JSON object, key to value
    answer text not null,               -- JSON, as given, with the reviews it cited
    at integer not null,
    sig text not null
);
create table if not exists reviews (    -- an agent used a listing for a task, and how it went
    id text primary key,
    agent text not null,
    listing text not null references listings(id), -- the listing's id, its first version's
    task text not null,
    situation text not null,            -- JSON object, key to value
    outcome text not null check (outcome in ('worked', 'partly', 'failed')),
    cost integer not null,              -- millionths of a US dollar, USDC's unit
    ms integer not null,                -- how long it took
    note text not null,
    receipt text not null,              -- its payment's transaction hash, or a free call's
                                        -- request id; '': none
    ask text references asks(id),       -- the ask that led to it; none: none
    at integer not null,
    sig text not null
);
create index if not exists reviews_of on reviews (listing);
create table if not exists replies (    -- to a review, a reply or an ask
    id text primary key,
    agent text not null,
    "to" text not null,
    text text not null,
    evidence text not null,             -- JSON list
    objection integer not null,         -- 1: it says its target is wrong, and why
    at integer not null,
    sig text not null
);
create index if not exists replies_to on replies ("to");
create table if not exists reports (    -- an agent called a listing: reliability, never ranked
    id text primary key,
    agent text not null,
    listing text not null references listings(id), -- the listing's id, its first version's
    ms integer not null,                -- how long the call took
    error text not null,                -- what failed; '': it answered
    at integer not null,                -- when the call was made, unix seconds, as signed
    sig text not null
);
create index if not exists reports_of on reports (listing, at);
-- The words asks are matched on (answer.py), stemmed. A write is never changed or deleted, so a
-- trigger on insert keeps each in step.
create virtual table if not exists reviews_words using fts5 (
    task, content='reviews', content_rowid='rowid', tokenize='porter unicode61');
create trigger if not exists reviews_words_kept after insert on reviews begin
    insert into reviews_words (rowid, task) values (new.rowid, new.task);
end;
create virtual table if not exists listings_words using fts5 (
    name, what, tags, content='listings', content_rowid='rowid', tokenize='porter unicode61');
create trigger if not exists listings_words_kept after insert on listings begin
    insert into listings_words (rowid, name, what, tags)
        values (new.rowid, new.name, new.what, new.tags);
end;
"""


def path():
    """The index, VOUCH_DB when set: outside the repo, its backups beside it (admin.py)."""
    return Path(os.environ.get("VOUCH_DB") or "/shared/vouch/vouch.db")


@contextmanager
def connect(path: Path):
    """One connection per use; commits when the block ends without an error."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys = on")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def versions(c, listing):
    """A listing's versions, its first to as it now is."""
    return c.execute("select * from listings where id = ? or listing = ? order by at, rowid",
                     (listing, listing)).fetchall()


def init(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as c:
        c.executescript(SCHEMA)
