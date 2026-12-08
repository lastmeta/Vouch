"""How near in meaning an ask is to a topic's version: the cosine of their embeddings by a small
sentence-embedding model run on this box (fastembed's default, BAAI/bge-small-en-v1.5, over ONNX
on the CPU). It is the second stage search engines put after BM25: words find the candidates
(kb.match), meaning says which of them the ask is about, since no count of shared words tells an
ask a page answers from one that only shares its common words. A version's vector is made once,
by the first ask that weighs it (under a second), and kept in the store by its id and the
model's name; the model's files, 67 MB downloaded once, are kept in /shared/vouch/models
(VOUCH_MODELS when set), whatever store is served, so a throwaway one downloads none."""
import os
import threading
from pathlib import Path

import numpy as np

from vouch import nostr

MODEL = "BAAI/bge-small-en-v1.5"
NEAR = 0.64  # a topic is named when its nearness to the ask is at least this, of this model's
# cosines: set on 36 labeled asks (the most an ask of something else reached was 0.62, the least
# but one an answered ask's topic 0.66) and held on 38 written after (tests/data/asks.json)
THREADS = 2  # of this box's shared CPUs, for one ask at a time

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


def vector(c, version):
    """A version's vector, unit length: its title, summary and content as one passage (the model
    reads its first 512 tokens), kept in the store once made."""
    row = c.execute("select vector from vectors where event = ? and model = ?",
                    (version["id"], MODEL)).fetchone()
    if row:
        return np.frombuffer(row["vector"], dtype=np.float32)
    passage = (f"{nostr.tag(version, 'title') or nostr.tag(version, 'd') or ''}:"
               f" {nostr.tag(version, 'summary') or ''}\n\n{version['content']}")
    made = next(iter(model().passage_embed([passage]))).astype(np.float32)
    c.execute("insert or ignore into vectors values (?, ?, ?)",
              (version["id"], MODEL, made.tobytes()))
    return made


def named(c, text, versions):
    """Of the versions, those near enough to the ask's text in meaning, nearest first, each
    (its nearness, the version)."""
    if not versions:
        return []
    ask = next(iter(model().query_embed(text))).astype(np.float32)
    by = sorted(((float(ask @ vector(c, v)), v) for v in versions), key=lambda n: -n[0])
    return [(n, v) for n, v in by if n >= NEAR]
