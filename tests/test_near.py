"""An ask matched by meaning (vouch/near.py): of the topics whose words match, the relay names
those near the ask in meaning, nearest first. Proved on tests/data/asks.json: the live knowledge
base's five topics as Vouch signed them (2026-12-07) and 74 asks labeled by hand, each with the
topics that answer it, none for an ask of something else. Half were written after the measure of
nearness was set on the other half. The model runs on this box; its files download once."""
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from vouch import kb, near, server, store
from conftest import VOUCH

DATA = json.loads((Path(__file__).parent / "data" / "asks.json").read_text())
ON = [(ask, set(topics)) for ask, topics in DATA["asks"] if topics]
OFF = [ask for ask, topics in DATA["asks"] if not topics]


@pytest.fixture
def topics(c):
    for e in DATA["topics"]:
        ok, why, _ = store.accept(c, e)
        assert ok, why
    return c


def first_right(c, by):
    return [ask for ask, right in ON if (named := kb.match(c, ask, near=by))
            and named[0]["topic"] in right]


def named(c, by):
    return [ask for ask in OFF if kb.match(c, ask, near=by)]


def test_words_alone_name_a_topic_for_half_the_asks_of_something_else(topics):
    """What the measure of nearness is for: an ask for an email API shares 'agent', 'send' and
    'email' with SEC EDGAR's page, and no count of words tells that from an ask EDGAR answers."""
    assert len(named(topics, None)) == 20 and len(OFF) == 37
    assert "What should I use to send transactional email from an agent?" in named(topics, None)
    assert len(first_right(topics, None)) == 31 and len(ON) == 37


def test_by_meaning_no_ask_of_something_else_is_named_a_topic(topics):
    assert named(topics, near.named) == []


def test_by_meaning_an_ask_the_knowledge_base_answers_is_named_its_topic_first(topics):
    right = first_right(topics, near.named)
    assert len(right) >= 34, sorted({ask for ask, _ in ON} - set(right))


def test_the_nearest_is_first_and_its_score_the_nearness(topics):
    got = kb.match(topics, "How do I get free daily stock prices?", near=near.named)
    assert got[0]["topic"] == "yahoo-finance-chart-api"  # by words alone, SEC EDGAR's came first
    assert [t["score"] for t in got] == sorted((t["score"] for t in got), reverse=True)
    assert all(near.NEAR <= t["score"] <= 1 for t in got)


def test_a_versions_vector_is_made_once_and_kept(topics, monkeypatch):
    kb.match(topics, "daily macro data for a trading model", near=near.named)
    kept = topics.execute("select event, model from vectors").fetchall()
    assert {r["event"] for r in kept} <= {e["id"] for e in DATA["topics"]} and kept
    assert {r["model"] for r in kept} == {near.MODEL}
    monkeypatch.setattr(near.model(), "passage_embed", None)  # a second ask embeds no version
    assert kb.match(topics, "daily macro data for a trading model", near=near.named)


def test_the_relay_answers_by_meaning_when_given_the_measure(tmp_path, ann):
    """Both ways an ask comes: its text alone, answered and not kept, and signed, kept with
    Vouch's answer."""
    email = "What should I use to send transactional email from an agent?"
    with TestClient(server.app(tmp_path / "events.db", VOUCH.secret, near=near.named)) as http:
        def call(name, **body):
            r = http.post(f"/api/{name}", json=body)
            assert r.status_code == 200, r.text
            return r.json()
        for e in DATA["topics"]:
            call("publish", event=e)
        assert call("ask", text=email)["topics"] == []
        kept = call("ask", event=ann.ask(email))
        assert kept["topics"] == [] and "has no topic for this yet" in kept["text"]
        stocks = call("ask", event=ann.ask("How do I get free daily stock prices?"))
        assert stocks["topics"][0]["topic"] == "yahoo-finance-chart-api"
        assert stocks["answer"]["pubkey"] == VOUCH.pubkey
    with TestClient(server.app(tmp_path / "words.db", VOUCH.secret)) as http:  # by words alone
        for e in DATA["topics"]:
            assert http.post("/api/publish", json={"event": e}).status_code == 200
        assert http.post("/api/ask", json={"text": email}).json()["topics"]
