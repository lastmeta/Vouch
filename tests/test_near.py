"""An ask matched by meaning (vouch/near.py): of the topics whose words match, the relay names
those near the ask in meaning, nearest first. Proved on tests/data/asks.json: the live knowledge
base's five topics as Vouch signed them (2026-12-07) and 74 asks labeled by hand, each with the
topics that answer it, none for an ask of something else. Half were written after the measure of
nearness was set on the other half. The model runs on this box; its files download once."""
import asyncio
import json
import time
from pathlib import Path

import anyio
import pytest
from starlette.testclient import TestClient

from vouch import db, kb, near, relay, server, store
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
    with TestClient(server.app(tmp_path / "events.db", VOUCH.secret, near=near)) as http:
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


def test_the_model_reads_an_asks_first_tokens_whatever_it_holds(topics):
    """The model's time grows with the tokens it reads, a second for 512 where an honest ask
    takes 0.03: it reads an ask's start (near.start), an honest one whole."""
    tokens = near.model().model.tokenizer
    assert all(near.start(ask) == ask for ask, _ in DATA["asks"])
    assert max(len(tokens.encode(ask).ids) for ask, _ in DATA["asks"]) == 29
    for long in ("a " * 63_500, " ".join(f"{n:x}" for n in range(21_000)), "." * 127_000,
                 "a" * 127_000, "What should I use to send email? " * 500):
        assert len(tokens.encode(near.start(long)).ids) <= near.ASK
    ask = "How do I get free daily stock prices? " + "It is for a trading model. " * 30
    assert len(tokens.encode(ask).ids) > near.ASK
    versions = [store.get(topics, e["id"]) for e in DATA["topics"]]
    got = near.named(topics, ask + "Or the weather in Paris.", versions)
    assert got and got == near.named(topics, ask + "Or a recipe for bread.", versions)


def test_asks_at_once_are_matched_one_at_a_time_and_hold_no_thread_of_the_relays(
        tmp_path, monkeypatch, ann, bob):
    """ONNX runs each call it is given on its caller's thread beside its own, so 40 asks at
    once took 40 threads' CPU, each its own memory, and every thread the relay answers on: a
    note waited on them all. Each ask, signed or not, now waits its turn on no thread."""
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret, near=near)
    real, running, most, done = near.model().query_embed, [], [], []

    def counted(text):
        running.append(text)
        most.append(len(running))
        time.sleep(0.05)
        made = list(real(text))
        running.remove(text)
        return made
    monkeypatch.setattr(near.model(), "query_embed", counted)

    async def then(name, call):
        await call
        done.append(name)

    async def at_once():
        anyio.to_thread.current_default_thread_limiter().total_tokens = 2
        for e in DATA["topics"]:
            assert (await served.publish(e))[0]
        asks = [then("ask", served.match(f"free daily stock prices, {n}?")) for n in range(6)]
        signed = [then("ask", served.publish(ann.ask(f"daily macro data for a model, {n}?")))
                  for n in range(2)]
        note = then("note", served.publish(bob.sign(1, "a note sent after them")))
        await asyncio.gather(*asks, *signed, note)
    asyncio.run(at_once())
    assert len(most) == 8 and max(most) == 1
    assert done[0] == "note" and len(done) == 9


def test_an_ask_is_matched_under_no_lock_and_the_vectors_made_for_it_kept_after(
        tmp_path, monkeypatch, ann, bob):
    """Both ways an ask comes, the model reads for about a second a version no ask weighed
    before: no write waits on it, a signed ask's own among them, where the relay kept the ask
    and matched it under its one write lock; and an event kept meanwhile refuses the ask
    nothing, where an ask by its text alone wrote the vector in its read, which SQLite
    refuses, database is locked, a read that has seen another's write."""
    path = tmp_path / "events.db"
    served = relay.Relay(path, VOUCH.secret, near=near)
    for e in DATA["topics"]:
        assert asyncio.run(served.publish(e))[0]
    real, held = near.model().passage_embed, []

    def meanwhile(texts):
        held.append(served.lock.locked())
        if not held[-1]:  # a note kept as the model reads
            assert served._accept(bob.sign(1, f"a note, {len(held)}"))[0]
        return real(texts)
    monkeypatch.setattr(near.model(), "passage_embed", meanwhile)
    stocks, macro = "How do I get free daily stock prices?", "daily macro data for a model"
    assert asyncio.run(served.match(stocks))[0]["topic"] == "yahoo-finance-chart-api"
    signed = ann.ask(macro)
    ok, why = asyncio.run(served.publish(signed))
    assert ok, why
    assert held and not any(held)
    with db.connect(path) as c:
        assert kb.answer_of(c, signed["id"])["topics"][0]["topic"] == (
            "daily-macro-data-for-a-trading-model")
        assert c.execute("select count(*) from vectors").fetchone()[0] == len(held)
    monkeypatch.setattr(near.model(), "passage_embed", None)  # each was kept: none is made again
    assert asyncio.run(served.match(stocks)) and asyncio.run(served.match(macro))
