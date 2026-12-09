"""How near in meaning an ask is to a topic's version: the cosine of their embeddings by a small
sentence-embedding model run on this box (fastembed's default, BAAI/bge-small-en-v1.5, over ONNX
on the CPU). It is the second stage search engines put after BM25: words find the candidates
(kb.match), meaning says which of them the ask is about, since no count of shared words tells an
ask a page answers from one that only shares its common words. A version's vector is made once,
by the first ask that weighs it (about a second), and kept in the store by its id and the
model's name; the model's files, 67 MB downloaded once, are kept in /shared/vouch/models
(VOUCH_MODELS when set), whatever store is served, so a throwaway one downloads none. What an
ask takes of the model is bounded (OVERVIEW.md, "What the relay takes"): it reads an ask's
first ASK tokens, and the relay matches one ask at a time (relay.match)."""
import os
import threading
from pathlib import Path

import numpy as np

from vouch import nostr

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


def vector(c, version, made):
    """A version's vector: its title, summary and content as one passage; as the store keeps
    it, else made here and put in made by the version's id, to be kept (keep)."""
    row = c.execute("select vector from vectors where event = ? and model = ?",
                    (version["id"], MODEL)).fetchone()
    if row:
        return np.frombuffer(row["vector"], dtype=np.float32)
    made[version["id"]] = embed(
        f"{nostr.tag(version, 'title') or nostr.tag(version, 'd') or ''}:"
        f" {nostr.tag(version, 'summary') or ''}\n\n{version['content']}")
    return made[version["id"]]


def keep(c, made):
    """Vectors made (named's), kept in the store, each by its version's id and the model's
    name."""
    c.executemany("insert or ignore into vectors values (?, ?, ?)",
                  [(id, MODEL, v.tobytes()) for id, v in made.items()])


def named(c, text, versions, made=None):
    """Of the versions, those near enough to the ask's text in meaning, nearest first, each
    (its nearness, the version). A vector made for it is kept on c; or, given made, a dict,
    put there by its version's id, for a caller whose c only reads to keep after (keep)."""
    if not versions:
        return []
    new = {} if made is None else made
    ask = embed(text, ask=True)
    by = sorted(((float(ask @ vector(c, v, new)), v) for v in versions), key=lambda n: -n[0])
    if made is None:
        keep(c, new)
    return [(n, v) for n, v in by if n >= NEAR]
