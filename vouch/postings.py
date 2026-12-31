"""The indexes an ask reads (OVERVIEW.md, "Asking"): the topics' (store.index), read whole, and
by champion lists the listings' (gather.index) and the reviews' (anchors.py), one implementation
for all three. An index is four tables under a prefix, `topic`, `listing` or `review` (db.py):
`<prefix>_docs`, a row a document with the words it holds in each column (title, content);
`<prefix>_terms`, a row a term and document and column, with its count and its impact;
`<prefix>_df`, each term's count of documents; `<prefix>_totals`, one row, the documents and all
their words. `write` and `remove` keep them as documents come and go; `read` finds what an ask's
words score best in, `rank` scores it (BM25F). No import of the store, so the writers of an index
and the readers of it both take this."""
import json
import math

K1, B = 1.2, 0.75  # BM25's textbook defaults, Lucene's
FIELDS = {"title": 5.0, "content": 1.0}  # BM25F: a word in a document's title counts five of one
# in its content, as in a topic's name, title or summary against its body
COLUMNS = tuple(FIELDS)  # as every index numbers them (db.py, <prefix>_terms)
COVER = 2  # a document holds at least this many of the ask's words, or all of a shorter ask's
# (Lucene's minimum_should_match), so one word in common names nothing
HALF = 0.5  # and at least this share of them, unless it says one in what it is (its title): one
# clause or the other, as a bool query's two should clauses, so words its body holds in passing
# (an API call, a User-Agent) name it for no ask of what it is


def write(c, prefix, docs):
    """Documents, each (doc, title, content) whose row in `<prefix>_docs` is already made (its
    title and content counts 0), into the index: their words read in one temporary FTS5 index,
    its vocabulary (fts5vocab) each row's count, written by SQLite in its documents' order,
    none through Python, over three times as fast as a document at a time (5601f49). Each row
    keeps its impact, its share of a match's score as the index stands with them (BM25F's
    weighted count, FIELDS), the order a term's rows are read in; the totals and each term's
    count of documents move with them."""
    c.execute("create virtual table if not exists temp.many"
              " using fts5(title, content, content='', tokenize='porter unicode61')")
    c.execute("create virtual table if not exists temp.many_at using fts5vocab(temp, many, instance)")
    c.execute("insert into temp.many (many) values ('delete-all')")
    added = 0
    for doc, title, content in docs:
        c.execute("insert into temp.many (rowid, title, content) values (?, ?, ?)",
                  (doc, title, content))
        added += 1
    if not added:
        return
    c.execute("drop table if exists temp.many_terms")
    c.execute("create temp table many_terms as select term, doc, col = 'content' as at, count(*) as n"
              " from temp.many_at group by term, doc, col")
    c.execute(f"update {prefix}_docs set title = w.title, content = w.content from (select doc,"
              " coalesce(sum(n) filter (where not at), 0) as title, coalesce(sum(n) filter (where"
              " at), 0) as content from temp.many_terms group by doc) as w where"
              f" {prefix}_docs.doc = w.doc")
    c.execute(f"update {prefix}_totals set docs = docs + ?, title = title + (select"
              " coalesce(sum(n), 0) from temp.many_terms where not at), content = content +"
              " (select coalesce(sum(n), 0) from temp.many_terms where at)", (added,))
    mean = totals(c, prefix)[1]
    c.execute(f"insert into {prefix}_terms select term, doc, at, n, n * iif(at, :c / (1 - :b + :b *"
              f" d.content / :mc), :t / (1 - :b + :b * d.title / :mt)) from temp.many_terms join"
              f" {prefix}_docs d using (doc) order by doc, at, term",
              {"t": FIELDS["title"], "c": FIELDS["content"], "b": B,
               "mt": mean["title"], "mc": mean["content"]})
    c.execute(f"insert into {prefix}_df select term, count(distinct doc) from temp.many_terms where"
              " true group by term on conflict (term) do update set docs = docs + excluded.docs")


def remove(c, prefix, doc):
    """A document out of the index: its row of `<prefix>_docs` and its terms' rows, its words off
    the totals and off each term's count, a term none holds then gone."""
    title, content = c.execute(f"delete from {prefix}_docs where doc = ? returning title, content",
                               (doc,)).fetchone()
    held = f"select term from {prefix}_terms where doc = ?"
    c.execute(f"update {prefix}_df set docs = docs - 1 where term in ({held})", (doc,))
    c.execute(f"delete from {prefix}_df where term in ({held}) and docs = 0", (doc,))
    c.execute(f"delete from {prefix}_terms where doc = ?", (doc,))
    c.execute(f"update {prefix}_totals set docs = docs - 1, title = title - ?, content = content - ?",
              (title, content))


def clear(c, prefix):
    """An index emptied, to be made again."""
    for table in ("docs", "terms", "df"):
        c.execute(f"delete from {prefix}_{table}")
    c.execute(f"update {prefix}_totals set docs = 0, title = 0, content = 0")


def read(c, prefix, said, share):
    """(tf, held, docs, mean, df) of an ask's stems said in an index: each of them its share of
    rows (-1 all of them), best impact first, all of a rarer word's, the documents those rows are of (champion
    lists: Manning et al., Introduction to Information Retrieval, 7.1.3), held as the JSON of
    their numbers; tf, each of them a term to column to count of the ask's stems it holds; and
    what BM25F needs of the index: how many documents it holds, the mean words in each column,
    and each term's count of documents. So an ask reads as many rows whatever the index's size."""
    best = {d for t in said for (d,) in c.execute(
        f"select doc from {prefix}_terms where term = ? order by impact desc limit ?", (t, share))}
    held, terms = json.dumps(sorted(best)), ",".join("?" * len(said))
    tf = {}
    for term, doc, col, n in c.execute(
            f"select term, doc, col, n from {prefix}_terms where doc in (select value from"
            f" json_each(?)) and +term in ({terms})", (held, *said)):
        tf.setdefault(doc, {}).setdefault(term, {})[COLUMNS[col]] = n
    docs, mean = totals(c, prefix)
    df = dict(c.execute(f"select term, docs from {prefix}_df where term in ({terms})", said))
    return tf, held, docs, mean, df


def totals(c, prefix):
    """(docs, mean) of an index: how many documents it holds and the mean words in each column,
    1 where it holds none, as BM25F weighs a document's length against it."""
    docs, *words = c.execute(f"select docs, title, content from {prefix}_totals").fetchone()
    return docs, {col: n / (docs or 1) or 1 for col, n in zip(COLUMNS, words)}


def rank(tf, lengths, said, docs, mean, df):
    """[(score, doc)] best first of the documents in tf that fit the ask's stems said (fits),
    scored by bm25f; lengths is each document's words in each column, a tie going to the lower
    number."""
    return sorted(((bm25f(t, lengths[d], docs, mean, df), d) for d, t in tf.items()
                   if d in lengths and fits(t, said)), key=lambda s: (-s[0], s[1]))


def fits(terms, said):
    """Whether what holds terms (term -> column -> count) answers an ask of the stems said: COVER
    of them, and HALF of them or one in what it says it is (kb.match)."""
    return len(terms) >= min(COVER, len(said)) and (
        len(terms) >= HALF * len(said) or any("title" in t for t in terms.values()))


def idf(docs, n):
    """How rare a word n of docs documents hold is: Lucene's inverse document frequency, which
    stays above zero for one in over half of them, where FTS5's own bm25 sets it to nearly
    nothing (kb.match)."""
    return math.log(1 + (docs - n + 0.5) / (n + 0.5))


def bm25f(terms, words, docs, mean, df):
    """BM25F's score of what holds terms, its words in each column words, among docs whose mean
    words in each column is mean, df each term's count of them (idf)."""
    score = 0.0
    for t, cols in terms.items():
        weighted = sum(w * cols.get(col, 0) / (1 - B + B * words[col] / mean[col])
                       for col, w in FIELDS.items())
        score += idf(docs, df[t]) * weighted * (K1 + 1) / (weighted + K1)
    return score
