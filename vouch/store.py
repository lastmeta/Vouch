"""The relay's store (NIP-01): each event checked and kept whole, replaceable and addressable ones
marked superseded by their newer version rather than dropped, NIP-09 deletion requests hiding
their author's events from every view while the store keeps them; and queries by filter, NIP-50's
search ranked by BM25 on FTS5."""
import json
import re

from vouch import nostr

MAX_LIMIT = 500  # events a filter returns at most
STOP = set("""a an and are as at be but by for if in into is it no not of on or such that the
    their then there these they this to was will with""".split())  # Lucene's English stop words


def accept(c, e):
    """(ok, message, kept) for an event sent to the relay, as its OK message says it, kept true
    when it is new and stored. An ephemeral event is ok and passed on, never kept."""
    if why := nostr.problem(e):
        return False, f"invalid: {why}", False
    e = {k: e[k] for k in nostr.FIELDS}
    if nostr.ephemeral(e["kind"]):
        return True, "", False
    if c.execute("select 1 from events where id = ?", (e["id"],)).fetchone():
        return True, "duplicate: already have this event", False
    d = (nostr.tag(e, "d") or "") if nostr.addressable(e["kind"]) else None
    newer = None
    if d is not None or nostr.replaceable(e["kind"]):
        same = "kind = ? and pubkey = ? and d is ? and superseded_by is null"
        now = c.execute(f"select id, created_at from events where {same}",
                        (e["kind"], e["pubkey"], d)).fetchone()
        if now and (now["created_at"], e["id"]) > (e["created_at"], now["id"]):
            newer = now["id"]  # it came late: kept, as a version, not current
        else:
            c.execute(f"update events set superseded_by = ? where {same}",
                      (e["id"], e["kind"], e["pubkey"], d))
    versioned = d is not None or nostr.replaceable(e["kind"])
    hidden = None if e["kind"] == 5 else c.execute(
        "select r.id from events r join tags t on t.event = r.id where r.kind = 5 and"
        " r.pubkey = ? and ((t.name = 'e' and t.value = ?) or (t.name = 'a' and t.value = ? and"
        " r.created_at >= ?)) limit 1",
        (e["pubkey"], e["id"], nostr.address(e) if versioned else None,
         e["created_at"])).fetchone()
    cur = c.execute("insert into events values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (e["id"], e["pubkey"], e["created_at"], e["kind"],
                     json.dumps(e["tags"], ensure_ascii=False), e["content"], e["sig"], d, newer,
                     hidden and hidden["id"]))
    c.executemany("insert into tags values (?, ?, ?)",
                  [(e["id"], t[0], t[1]) for t in e["tags"] if len(t[0]) == 1 and len(t) > 1])
    title = " ".join([(d or "").replace("-", " ")] + [
        t[1] for t in e["tags"] if t[0] in ("title", "summary") and len(t) > 1])
    c.execute("insert into words (rowid, title, content) values (?, ?, ?)",
              (cur.lastrowid, title, e["content"]))
    if e["kind"] == 5:
        hide(c, e)
    return True, "", True


def hide(c, request):
    """A deletion request's targets hidden, those by its own author (NIP-09): by e, the event;
    by a, every version of the address up to the request's time. A request is never hidden."""
    for t in nostr.tags(request, "e"):
        c.execute("update events set hidden_by = ? where id = ? and pubkey = ? and kind != 5"
                  " and hidden_by is null", (request["id"], t[1], request["pubkey"]))
    for t in nostr.tags(request, "a"):
        kind, pubkey, d = (t[1].split(":", 2) + ["", ""])[:3]
        if pubkey == request["pubkey"] and kind.isdigit():
            c.execute("update events set hidden_by = ? where kind = ? and pubkey = ? and"
                      " coalesce(d, '') = ? and created_at <= ? and hidden_by is null",
                      (request["id"], int(kind), pubkey, d, request["created_at"]))


def event(row):
    """An event as it travels, from its row."""
    return {"id": row["id"], "pubkey": row["pubkey"], "created_at": row["created_at"],
            "kind": row["kind"], "tags": json.loads(row["tags"]), "content": row["content"],
            "sig": row["sig"]}


def get(c, id):
    """An event by its id, a superseded version too; None when none is kept or it is hidden."""
    row = c.execute("select * from events where id = ? and hidden_by is null", (id,)).fetchone()
    return row and event(row)


def words(text):
    """The words a search matches on: lowercase, no stop words, NIP-50's key:value extensions
    left out (none is supported)."""
    text = re.sub(r"\S+:\S+", " ", text.lower())
    return list(dict.fromkeys(w for w in re.findall(r"\w+", text) if w not in STOP))


def query(c, f):
    """The events a filter holds, as NIP-01 says: newest first, at most its limit (MAX_LIMIT);
    with search, best match first (NIP-50). Hidden events never, superseded versions only when
    asked for by id."""
    if f.get("limit") == 0 or any(f[k] == [] for k in f if k in nostr.LISTS or k.startswith("#")):
        return []
    where, args = ["e.hidden_by is null"], []
    if "ids" not in f:
        where.append("e.superseded_by is null")
    for k, col in (("ids", "e.id"), ("authors", "e.pubkey"), ("kinds", "e.kind")):
        if k in f:
            where.append(f"{col} in ({','.join('?' * len(f[k]))})")
            args += f[k]
    for k, values in f.items():
        if k.startswith("#") and len(k) == 2:
            where.append("exists (select 1 from tags t where t.event = e.id and t.name = ? and"
                         f" t.value in ({','.join('?' * len(values))}))")
            args += [k[1], *values]
    if "since" in f:
        where.append("e.created_at >= ?")
        args.append(f["since"])
    if "until" in f:
        where.append("e.created_at <= ?")
        args.append(f["until"])
    limit = min(f.get("limit", MAX_LIMIT), MAX_LIMIT)
    if "search" in f:
        if not (said := words(f["search"])):
            return []
        sql = ("select e.* from words w join events e on e.rowid = w.rowid where words match ?"
               f" and {' and '.join(where)} order by bm25(words) limit ?")
        args = [match(said), *args, limit]
    else:
        sql = (f"select e.* from events e where {' and '.join(where)}"
               " order by e.created_at desc, e.id limit ?")
        args.append(limit)
    return [event(r) for r in c.execute(sql, args)]


def match(said):
    """An FTS5 query for any of the words, each quoted, so none is read as an operator."""
    return " OR ".join(f'"{w}"' for w in said)


def found(e, search):
    """Whether a new event matches a live subscription's search: any of its words, unstemmed."""
    text = " ".join([e["content"]] + [t[1] for t in e["tags"]
                                     if t[0] in ("d", "title", "summary") and len(t) > 1])
    return bool(set(words(search)) & set(words(text.replace("-", " "))))
