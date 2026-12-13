"""Vouch is a registry (OVERVIEW.md, "What it is"): an ask is a lookup the topics' index alone
answers, by words, no model run by the relay. The labeled asks (tests/data/asks.json: 74 of the
five seeded topics as Vouch signed them on 2026-12-07, and 20 by concept, which never name the
product) measure what words alone do."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from vouch import db, kb, relay, server, store
from conftest import VOUCH

DATA = json.loads((Path(__file__).parent / "data" / "asks.json").read_text())
ON = [(ask, set(topics)) for ask, topics in DATA["asks"] if topics]
OFF = [ask for ask, topics in DATA["asks"] if not topics]
CONCEPTS = [(ask, set(topics)) for ask, topics in DATA["concepts"]]


@pytest.fixture
def topics(c):
    for e in DATA["topics"]:
        ok, why, _ = store.accept(c, e)
        assert ok, why
    return c


def named(c, ask):
    return [t["topic"] for t in kb.match(c, ask)]


def test_by_words_the_right_topic_is_among_those_named_and_mostly_first(topics):
    assert len(ON) == 37
    assert sum(bool(named(topics, a)) and set(named(topics, a)) & r != set() for a, r in ON) == 37
    assert sum(bool(named(topics, a)) and named(topics, a)[0] in r for a, r in ON) >= 32


def test_by_words_some_asks_of_something_else_are_named_a_topic(topics):
    """A wrong candidate costs its reader a summary to dismiss."""
    assert len(OFF) == 37
    assert sum(bool(named(topics, a)) for a in OFF) == 15


def test_a_topic_that_holds_few_of_an_asks_words_and_none_in_what_it_is_is_not_named(topics):
    """SEC EDGAR's body holds call and text (an API call, full-text search), two of this ask's
    five words, its name, title and summary none: it is not what the ask looks for."""
    assert named(topics, "which speech to text service for phone calls") == []
    assert named(topics, "SEC filings full text search") == ["sec-edgar-apis"]


def test_an_ask_by_concept_finds_its_product_without_its_name(topics):
    assert len(CONCEPTS) == 20 and {t for _, r in CONCEPTS for t in r} == {
        e["tags"][0][1] for e in DATA["topics"]}
    found = [a for a, r in CONCEPTS if set(named(topics, a)) & r]
    assert len(found) >= 16, sorted({a for a, _ in CONCEPTS} - set(found))


def test_the_answer_says_to_judge_by_summaries_and_ask_again_in_other_words(topics):
    said = " ".join(kb.answer_text(kb.match(topics, "daily stock prices history")).split())
    assert "share your words" in said and "judge by their summaries" in said
    assert "ask again in other words if none fits" in said
    assert "ask again in other words" in kb.answer_text([]).lower()


def test_no_model_is_in_the_relay():
    assert not (Path(relay.__file__).parent / "near.py").exists()
    assert not hasattr(relay, "Turn") and not hasattr(relay, "ASKS")
    assert "near" not in server.app.__code__.co_varnames[:server.app.__code__.co_argcount]


def test_an_ask_is_answered_with_no_model_file_and_none_loaded(tmp_path, monkeypatch):
    monkeypatch.setenv("VOUCH_MODELS", str(tmp_path / "none"))
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        for e in DATA["topics"]:
            assert store.accept(c, e)[2]
    with TestClient(server.app(path, VOUCH.secret)) as http:
        got = http.post("/api/ask", json={"text": "free daily stock prices with dividends",
                                          "keep": False}).json()
    assert got["topics"][0]["topic"] == "yahoo-finance-chart-api"
    assert not (tmp_path / "none").exists()
    assert not {"fastembed", "onnxruntime"} & set(sys.modules)


def test_a_store_from_before_loses_its_vectors(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        c.execute("create table vectors (event text, model text, vector blob)")
        c.execute("create table unweighed (event text primary key)")
    db.init(path)
    with db.connect(path) as c:
        assert not c.execute("select 1 from sqlite_master where name in ('vectors', 'unweighed')"
                             ).fetchall()
