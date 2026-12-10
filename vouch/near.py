"""How near in meaning an ask is to a topic's version: the cosine of their embeddings by a small
sentence-embedding model run on this box (fastembed's default, BAAI/bge-small-en-v1.5, over ONNX
on the CPU). It is the second stage search engines put after BM25: words find the candidates
(kb.match), meaning says which of them the ask is about, since no count of shared words tells an
ask a page answers from one that only shares its common words. A version's vector is made once,
as its topic comes to show it, in a line of the relay's own in the asks' turn
(relay.Relay.weigh), and kept in the store by its id and the model's name; an ask weighs the
versions whose vector is kept alone, so its turn is its own embedding, and one still waiting is
named by meaning once its vector is made, as a search engine's new page is found once its index
is next refreshed (Lucene's near-real-time reader). The model's files, 67 MB downloaded once,
are kept in /shared/vouch/models (VOUCH_MODELS when set), whatever store is served, so a
throwaway one downloads none. What an ask takes of the model is bounded (OVERVIEW.md, "What the
relay takes"): it reads an ask's first ASK tokens, and the relay matches one ask at a time
(relay.match)."""
import os
import threading
from pathlib import Path

import numpy as np

from vouch import nostr, store

MODEL = "BAAI/bge-small-en-v1.5"
NEAR = 0.64  # a topic is named when its nearness to the ask is at least this, of this model's
# cosines: set on 36 labeled asks (the most an ask of something else reached was 0.62, the least
# but one an answered ask's topic 0.66) and held on 38 written after (tests/data/asks.json)
THREADS = 2  # of this box's shared CPUs, for the one ask the relay matches at a time
ASK = 128  # tokens of an ask the model reads, its first, of the 512 it reads of a version: its
# time grows with them (on this box, under its load, 0.03 s for 30, 0.16 for 128, 0.74 to 1 for
# 512), and the longest of the 74 labeled asks is 29 (tests/data/asks.json)
SPAN = 16  # characters: an ask's first ASK tokens are sought in its first ASK times this many,
# so one of 127 KB is not tokenized whole (a quarter second); the labeled asks run 4.4 a token

_loading = threading.Lock()
_model = None


def folder():
    """Where the model's files are kept, VOUCH_MODELS when set."""
    return Path(os.environ.get("VOUCH_MODELS") or "/shared/vouch/models")


def model():
    """The model, loaded once a process (about a second), downloaded when its files are not
    kept yet."""
    global _model
    with _loading:
        if _model is None:
            from fastembed import TextEmbedding  # here, so only a process that asks loads it
            _model = TextEmbedding(MODEL, cache_dir=str(folder()), threads=THREADS)
    return _model


def start(text):
    """What the model reads of an ask: the text of its first ASK tokens, [CLS] and [SEP] among
    them, sought in its first ASK * SPAN characters."""
    text = text[:ASK * SPAN]
    read = model().model.tokenizer.encode(text)
    return text if len(read.ids) <= ASK else text[:read.offsets[ASK - 1][0]]


def embed(text, ask=False):
    """A text's vector by the model, unit length: an ask's, of its start, or a passage's, of its
    first 512 tokens."""
    made = model().query_embed(start(text)) if ask else model().passage_embed([text])
    return next(iter(made)).astype(np.float32)


def vector(version):
    """A version's vector: its title, summary and content as one passage."""
    return embed(f"{nostr.tag(version, 'title') or nostr.tag(version, 'd') or ''}:"
                 f" {nostr.tag(version, 'summary') or ''}\n\n{version['content']}")


def waits(c):
    """Each version a topic shows whose vector by MODEL is not kept put to wait for it (db.py,
    unweighed), as the relay starts: a store's from before, or of another model. A version
    waits from as its topic comes to show it (store.index) till it shows it no more or its
    vector is kept."""
    c.execute("insert or ignore into unweighed select shown from topics t where shown is not"
              " null and not exists (select 1 from vectors where event = t.shown and model = ?)",
              (MODEL,))


def waiting(c):
    """The version that has waited longest for its vector, (its id, it whole, or None when its
    vector is kept already, as one shown again); None when none waits."""
    row = c.execute("select event, exists (select 1 from vectors v where v.event = u.event and"
                    " model = ?) as kept from unweighed u order by rowid limit 1",
                    (MODEL,)).fetchone()
    return row and (row["event"], None if row["kept"] else store.get(c, row["event"]))


def keep(c, id, vector):
    """A version's vector kept by its id and the model's name, when one is made, and the
    version waits for it no more."""
    if vector is not None:
        c.execute("insert or ignore into vectors values (?, ?, ?)", (id, MODEL, vector.tobytes()))
    c.execute("delete from unweighed where event = ?", (id,))


def named(c, text, versions):
    """Of the versions, those whose vector is kept and near enough to the ask's text in
    meaning, nearest first, each (its nearness, the version): the model embeds the ask alone,
    and not even it when none of them has a vector yet."""
    kept = dict(c.execute(
        f"select event, vector from vectors where model = ? and event in"
        f" ({','.join('?' * len(versions))})", (MODEL, *(v["id"] for v in versions))))
    if not kept:
        return []
    ask = embed(text, ask=True)
    by = sorted(((float(ask @ np.frombuffer(kept[v["id"]], dtype=np.float32)), v)
                 for v in versions if v["id"] in kept), key=lambda n: -n[0])
    return [(n, v) for n, v in by if n >= NEAR]
