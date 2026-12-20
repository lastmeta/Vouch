"""The asks by text alone, kept as the relay's own record (OVERVIEW.md, "Free asks kept"): one
row for a text and its UTC day, a count of how many times that day, and the topics any of those
asks named, never who asked nor a time finer than the day. Kept as `answered` and `served` keep
what a signed ask's answer served (db.py), and read by the `asked` call a page at a time: the
asks since a day that named no topic, or that named a given one."""
import json

from vouch import kb, ledger, nostr, store

TEXT = 2048  # characters of an ask kept: each run of its whitespace a space, as the match reads it


def keep(c, text, topics, now, room=lambda: True):
    """Whether an ask by text alone was kept at now (a Unix time, of which the day alone is
    kept), that named topics (their names): a row new, or a count more of one the same text has
    that day, which names the topics too, the first kb.MOST any ask of it named (an answer's);
    not when there is nothing to keep or the row is new and room() says there is none."""
    if not (text := " ".join(text.split())[:TEXT].strip()):
        return False
    day = ledger.day_of(int(now))
    row = c.execute("select topics from asked where day = ? and text = ?", (day, text)).fetchone()
    if row is None and not room():
        return False
    held = json.loads(row["topics"]) if row else []
    named = (held + [t for t in dict.fromkeys(topics) if t not in held])[:kb.MOST]
    (id,) = c.execute("insert into asked (day, text, n, topics) values (?, ?, 1, ?) on conflict"
                      " (day, text) do update set n = n + 1, topics = excluded.topics returning id",
                      (day, text, json.dumps(named))).fetchone()
    c.executemany("insert or ignore into asked_topics values (?, ?, ?)",
                  [(t, day, id) for t in named])
    return True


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
    after = (day, id, since, store.MAX_LIMIT + 1)
    found = (c.execute("select a.id, a.day, text, n, topics from asked_topics t join asked a on"
                       " a.id = t.ask where topic = ? and (t.day, ask) > (?, ?) and t.day >= ?"
                       " order by t.day, ask limit ?", (topic, *after)) if topic else
             c.execute("select id, day, text, n, topics from asked indexed by asked_none where"
                       " topics = '[]' and (day, id) > (?, ?) and day >= ? order by day, id"
                       " limit ?", after)).fetchall()
    rows, held = [], 0
    for row in found[:store.MAX_LIMIT]:
        rows.append({"day": ledger.date(row["day"]), "text": row["text"], "count": row["n"],
                     "topics": json.loads(row["topics"])})
        if (held := held + len(json.dumps(rows[-1], ensure_ascii=False).encode())) >= most:
            break
    last = found[len(rows) - 1] if len(rows) < len(found) else None
    return rows, f"{last['day']}:{last['id']}" if last else None
