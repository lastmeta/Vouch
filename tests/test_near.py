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


def weighed(c):
    """c, each version waiting for its vector given it, made by the model, as the relay's own
    line in the asks' turn makes them (relay.Relay.weigh)."""
    while waits := near.waiting(c):
        id, version = waits
        near.keep(c, id, version and near.vector(version))
    return c


@pytest.fixture
def topics(c):
    for e in DATA["topics"]:
        ok, why, _ = store.accept(c, e)
        assert ok, why
    return weighed(c)


def seeded(path):
    """A store at path that keeps the topics, as a backup holds them: a relay keeps none new
    that is dated over 15 minutes back."""
    db.init(path)
    with db.connect(path) as c:
        for e in DATA["topics"]:
            assert store.accept(c, e)[2]
    return path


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


def test_a_shown_versions_vector_is_made_once_and_an_ask_makes_none(c, monkeypatch):
    """Each version a topic shows waits for its vector till the model makes it, once; an ask
    weighs the vectors kept and embeds itself alone, nothing when none is kept."""
    for e in DATA["topics"]:
        assert store.accept(c, e)[2]
    monkeypatch.setattr(near.model(), "query_embed", None)
    assert kb.match(c, "daily macro data for a trading model", near=near.named) == []
    monkeypatch.undo()
    kept = weighed(c).execute("select event, model from vectors").fetchall()
    assert {r["event"] for r in kept} == {e["id"] for e in DATA["topics"]}
    assert {r["model"] for r in kept} == {near.MODEL} and near.waiting(c) is None
    monkeypatch.setattr(near.model(), "passage_embed", None)
    assert kb.match(c, "daily macro data for a trading model", near=near.named)


def test_the_relay_answers_by_meaning_when_given_the_measure(tmp_path, ann):
    """Both ways an ask comes: its text alone, answered and not kept, and signed, kept with
    Vouch's answer."""
    email = "What should I use to send transactional email from an agent?"
    path = seeded(tmp_path / "events.db")
    with TestClient(server.app(path, VOUCH.secret, near=near)) as http:
        for _ in range(600):  # the relay makes the five vectors as it starts, a second or so each
            with db.connect(path) as c:
                if not near.waiting(c):
                    break
            time.sleep(0.1)
        def call(name, **body):
            r = http.post(f"/api/{name}", json=body)
            assert r.status_code == 200, r.text
            return r.json()
        assert call("ask", text=email)["topics"] == []
        kept = call("ask", event=ann.ask(email))
        assert kept["topics"] == [] and "has no topic for this yet" in kept["text"]
        stocks = call("ask", event=ann.ask("How do I get free daily stock prices?"))
        assert stocks["topics"][0]["topic"] == "yahoo-finance-chart-api"
        assert stocks["answer"]["pubkey"] == VOUCH.pubkey
    with TestClient(server.app(seeded(tmp_path / "words.db"), VOUCH.secret)) as http:  # by words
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
    served = relay.Relay(seeded(tmp_path / "events.db"), VOUCH.secret, near=near)
    asyncio.run(served.weigh())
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
        asks = [then("ask", served.match(f"free daily stock prices, {n}?")) for n in range(6)]
        signed = [then("ask", served.publish(ann.ask(f"daily macro data for a model, {n}?")))
                  for n in range(2)]
        note = then("note", served.publish(bob.sign(1, "a note sent after them")))
        await asyncio.gather(*asks, *signed, note)
    asyncio.run(at_once())
    assert len(most) == 8 and max(most) == 1
    assert done[0] == "note" and len(done) == 9


def test_the_model_holds_no_write_and_a_vector_made_is_kept_after(tmp_path, monkeypatch, ann,
                                                                  bob):
    """The model reads a version for about a second, an ask for a tenth: no write waits on
    either, a signed ask's own among them, where the relay kept the ask and matched it under its
    one write lock; and an event kept meanwhile refuses a vector nothing, where one written in
    the read that made it SQLite refuses, database is locked, a read that has seen another's
    write."""
    path = seeded(tmp_path / "events.db")
    served = relay.Relay(path, VOUCH.secret, near=near)
    held = []

    def meanwhile(real):
        def embed(texts):
            held.append(served.lock.locked())
            if not held[-1]:  # a note kept as the model reads
                assert served._accept(bob.sign(1, f"a note, {len(held)}"))[0]
            return real(texts)
        return embed
    for read in ("passage_embed", "query_embed"):
        monkeypatch.setattr(near.model(), read, meanwhile(getattr(near.model(), read)))
    asyncio.run(served.weigh())
    with db.connect(path) as c:
        assert c.execute("select count(*) from vectors").fetchone()[0] == len(held) == len(
            DATA["topics"])
    stocks, macro = "How do I get free daily stock prices?", "daily macro data for a model"
    assert asyncio.run(served.match(stocks))[0]["topic"] == "yahoo-finance-chart-api"
    signed = ann.ask(macro)
    ok, why = asyncio.run(served.publish(signed))
    assert ok, why
    assert len(held) == len(DATA["topics"]) + 2 and not any(held)
    with db.connect(path) as c:
        assert kb.answer_of(c, signed["id"])["topics"][0]["topic"] == (
            "daily-macro-data-for-a-trading-model")
