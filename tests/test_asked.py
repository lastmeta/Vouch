"""The asks by text alone, kept as the relay's own record (OVERVIEW.md, "Free asks kept"): a row
for a text and its UTC day with a count and the topics it named, never who asked, bounded as a
write is, read by the asked call a page at a time."""
import re
import time

import pytest

from conftest import stored
from test_server import Served
from vouch import asked, cli, db, ledger, relay, store

DAY = 20_000 * ledger.DAY  # a UTC day's start, a day number's (2024-10-04)


@pytest.fixture
def api(tmp_path):
    s = Served(tmp_path / "events.db")
    with s.http:
        yield s


def test_an_ask_by_text_is_kept_by_its_day_and_text_with_a_count_and_the_topics_it_named(api, ann):
    api.ok("publish", event=ann.topic("fred-api", "US macro series: CPI, unemployment, rates.",
                                      title="FRED API", summary="US macro series"))
    first = api.ok("ask", text="where do I get US macro series?")
    api.ok("ask", text="where do I get   US macro series?\n")  # the same text, its spaces aside
    api.ok("ask", text="what is a good hinge pin for a gate")
    assert [t["topic"] for t in first["topics"]] == ["fred-api"]
    named = api.ok("asked", topic="FRED API")  # a topic by its name, normalized
    assert [(r["text"], r["count"], r["topics"]) for r in named["asks"]] == [
        ("where do I get US macro series?", 2, ["fred-api"])]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", named["asks"][0]["day"]) and named["topic"] == "fred-api"
    none = api.ok("asked")
    assert [(r["text"], r["count"], r["topics"]) for r in none["asks"]] == [
        ("what is a good hinge pin for a gate", 1, [])]
    assert "next" not in none and none["topic"] is None


def test_an_ask_by_text_with_keep_false_is_answered_and_not_kept(api, ann):
    """keep false: an ask of our own checks, or of an agent that would leave nothing, answered
    alone; a signed ask is an event, kept, so it refuses keep false."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    said = api.ok("ask", text="where do I get US macro series?", keep=False)
    assert [t["topic"] for t in said["topics"]] == ["fred-api"]
    assert api.api("ask", {"text": "what sends email for an agent", "keep": False})[0] == 200
    assert api.ok("asked")["asks"] == [] and api.ok("asked", topic="fred-api")["asks"] == []
    code, said = api.api("ask", {"event": ann.ask("where do I get US macro series?"),
                                 "keep": False})
    assert code == 400 and "keep" in said["error"]


def test_what_is_kept_of_an_ask_by_the_api_is_its_day_and_text_and_nothing_else(tmp_path):
    s = Served(tmp_path / "events.db")
    with s.http:
        s.ok("ask", text="what sends email for an agent")
        s.ok("ask", text="what sends email for an agent")
    with db.connect(tmp_path / "events.db") as c:
        (row,) = [dict(r) for r in c.execute("select * from asked")]
    assert row == {"id": 1, "day": int(time.time()) // ledger.DAY, "text":
                   "what sends email for an agent", "n": 2, "topics": "[]"}


def test_the_rows_columns_hold_no_one_and_no_time(tmp_path):
    c = stored([])
    cols = {t: [r[1] for r in c.execute(f"pragma table_info({t})")] for t in
            ("asked", "asked_topics")}
    assert cols == {"asked": ["id", "day", "text", "n", "topics"],
                    "asked_topics": ["topic", "day", "ask"]}


def test_the_same_text_on_another_day_is_another_row_and_its_topics_those_any_ask_named():
    c = stored([])
    assert asked.keep(c, "a  b", [], DAY + 5)  # new
    assert asked.keep(c, "a b", ["x", "y"], DAY + 80_000)  # the same day's, a count
    assert asked.keep(c, "a b", ["y"], DAY + ledger.DAY + 1)  # the next day's, new
    assert asked.read(c, 0, "", "", 10_000) == ([], None)  # one named a topic, each
    got, more = asked.read(c, 0, "y", "", 10_000)
    assert more is None and [(r["day"], r["text"], r["count"], r["topics"]) for r in got] == [
        (ledger.date(20_000), "a b", 2, ["x", "y"]), (ledger.date(20_001), "a b", 1, ["y"])]
    assert asked.keep(c, "c", [], DAY, room=lambda: False) is False  # a row refused room
    assert asked.keep(c, "a b", [], DAY, room=lambda: False) is True  # a count needs none
    assert asked.read(c, 0, "y", "", 10_000)[0][0]["count"] == 3


def test_what_is_kept_of_an_ask_is_its_first_text_characters():
    c = stored([])
    asked.keep(c, "x" * 5000, [], DAY)
    assert asked.keep(c, "   ", [], DAY) is False  # nothing to keep
    (row,), _ = asked.read(c, 0, "", "", 10_000)
    assert len(row["text"]) == asked.TEXT


def test_asked_reads_since_a_day_the_asks_naming_no_topic_or_a_topic_a_page_at_a_time(
        monkeypatch):
    c = stored([])
    for n in range(5):
        asked.keep(c, f"ask {n}", [] if n % 2 == 0 else ["t"], DAY + n * ledger.DAY)
    day = lambda n: ledger.date(20_000 + n)
    got, more = asked.read(c, 0, "", "", 10_000)
    assert [r["text"] for r in got] == ["ask 0", "ask 2", "ask 4"] and more is None
    got, more = asked.read(c, 20_002, "", "", 10_000)
    assert [r["text"] for r in got] == ["ask 2", "ask 4"]
    got, more = asked.read(c, 0, "t", "", 10_000)
    assert [r["text"] for r in got] == ["ask 1", "ask 3"]
    monkeypatch.setattr(store, "MAX_LIMIT", 2)
    got, more = asked.read(c, 0, "", "", 10_000)
    assert [r["text"] for r in got] == ["ask 0", "ask 2"] and more
    got, more = asked.read(c, 0, "", more, 10_000)
    assert [r["text"] for r in got] == ["ask 4"] and more is None
    monkeypatch.undo()
    got, more = asked.read(c, 0, "", "", 1)  # a page holds the bytes it is given and the row past
    assert len(got) == 1 and more
    assert got[0]["day"] == day(0)


def test_a_cursor_that_is_none_is_refused_and_so_is_a_day_that_is_not_one(api):
    for body in ({"cursor": "x"}, {"since": "yesterday"}, {"since": "2026-13-45"}):
        status, said = api.api("asked", body)
        assert status == 400 and "asked:" in said["error"], body
    assert api.api("asked", {"since": "2999-01-01"})[1]["asks"] == []


def test_each_ask_is_asked_for_in_the_cli(monkeypatch):
    sent = []
    monkeypatch.setattr(cli, "post", lambda at, name, body, **kw: sent.append((name, body)) or {})
    assert cli.main(["asked"]) == 0
    assert cli.main(["asked", "--since", "2026-12-01", "--topic", "fred api", "--cursor", "1:2"]) == 0
    assert sent == [("asked", {"since": "", "topic": "", "cursor": ""}),
                    ("asked", {"since": "2026-12-01", "topic": "fred api", "cursor": "1:2"})]


def test_an_ask_that_cannot_be_kept_is_answered_all_the_same(tmp_path, monkeypatch, ann):
    """A new row takes one of its address's events, so with 2 and a topic published, one text is
    kept and the next two are answered, not kept, though one of them asks the kept text's count
    more; and with the relay's growth bucket holding no more than its reserve, a free key's, a
    row is not kept at all."""
    monkeypatch.setattr(relay, "WRITES", (2, 60))
    s = Served(tmp_path / "events.db")
    with s.http:
        s.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
        for text in ("macro series one", "macro series two", "macro series three"):
            said = s.ok("ask", text=text)
            assert [t["topic"] for t in said["topics"]] == ["fred-api"]  # answered
        s.ok("ask", text="macro series one")  # a count more takes no event
        assert [(r["text"], r["count"]) for r in s.ok("asked", topic="fred-api")["asks"]] == [
            ("macro series one", 2)]
    monkeypatch.undo()
    monkeypatch.setattr(relay, "GROWTH", (1000, 60))
    monkeypatch.setattr(relay, "RESERVE", 1000)
    s = Served(tmp_path / "other.db")
    with s.http:
        assert s.ok("ask", text="macro series")["text"]
        assert s.ok("asked")["asks"] == []
