"""The asks by text alone, kept as the relay's own record (OVERVIEW.md, "Free asks kept"): one
row for a text and its UTC day, a count of how many times that day, and the topics any of those
asks named, never who asked nor a time finer than the day. Kept as `answered` and `served` keep
what a signed ask's answer served (db.py), and read by the `asked` call a page at a time: the
asks since a day that named no topic, or that named a given one."""
import json

from vouch import ledger, nostr, store

TEXT = 2048  # characters of an ask kept: what the match reads of it (near.ASK times near.SPAN, a
# test holds them equal; near is not imported, the CLI having no model)
TOPICS = 10  # topics a row names at most: an answer's (kb.MOST), the first any ask of it named


def clean(text):
    """An ask's text as it is kept: each run of whitespace a space, its first TEXT characters."""
    return " ".join(text.split())[:TEXT].strip()


def keep(c, text, topics, now, room=lambda: True):
    """An ask by text alone kept at now (a Unix time, of which the day alone is kept), that
    named topics (their names): 1 for a row new, 0 for a count more of one the same text has that
    day, which names the topics too, and None when there is nothing to keep or the row is new
    and room() says there is none."""
    if not (text := clean(text)):
        return None
    day = ledger.day_of(int(now))
    row = c.execute("select id, topics from asked where day = ? and text = ?",
                    (day, text)).fetchone()
    if row is None and not room():
        return None
    held = json.loads(row["topics"]) if row else []
    named = (held + [t for t in dict.fromkeys(topics) if t not in held])[:TOPICS]
    if row is None:
        id = c.execute("insert into asked (day, text, n, topics) values (?, ?, 1, ?)",
                       (day, text, json.dumps(named))).lastrowid
    else:
        id = row["id"]
        c.execute("update asked set n = n + 1, topics = ? where id = ?", (json.dumps(named), id))
    c.executemany("insert or ignore into asked_topics values (?, ?, ?)",
                  [(t, day, id) for t in named])
    return int(row is None)


def read(c, since, topic, cursor, most):
    """(rows, next): the asks kept since a UTC day (a day number, 0 for every one), the ones that
    named no topic, or with topic (its name, normalized) the ones that named it, oldest day first
    and within it the first kept, read on from the one cursor names (the next an answer held): at
    most store.MAX_LIMIT and most bytes as JSON writes them, the one that passes it the last.
    Each row is its day (YYYY-MM-DD), text, count and the topics it named; next, the cursor, when
    more are left, else None."""
    day, id = 0, 0
    if cursor:
        first, _, last = cursor.partition(":")
        if (day := nostr.whole(first, 8)) is None or (id := nostr.whole(last, 18)) is None:
            raise ValueError("a cursor is an answer's next")
    since = max(since, 0)
    if topic:
        ids = c.execute("select ask from asked_topics where topic = ? and (day, ask) > (?, ?) and"
                        " day >= ? order by day, ask limit ?",
                        (topic, day, id, since, store.MAX_LIMIT + 1)).fetchall()
        ids = [r["ask"] for r in ids]
    else:
        ids = [r["id"] for r in c.execute(
            "select id from asked indexed by asked_none where topics = '[]' and (day, id) > (?, ?)"
            " and day >= ? order by day, id limit ?", (day, id, since, store.MAX_LIMIT + 1))]
    rows, held = [], 0
    for n, id in enumerate(ids[:store.MAX_LIMIT]):
        row = c.execute("select day, text, n, topics from asked where id = ?", (id,)).fetchone()
        rows.append(({"day": ledger.date(row["day"]), "text": row["text"], "count": row["n"],
                      "topics": json.loads(row["topics"])}, f"{row['day']}:{id}"))
        if (held := held + len(json.dumps(rows[-1][0], ensure_ascii=False).encode())) >= most:
            break
    more = len(rows) < len(ids)
    return [r for r, _ in rows], rows[-1][1] if rows and more else None
