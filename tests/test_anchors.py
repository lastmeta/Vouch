"""The reviews' index (anchors.py): a thing reviewed is found by its weighed reviews' words when no
topic or listing of its own matches, as the listings' index finds a listing (kb.by_reviews)."""
import json
import time

import pytest

from conftest import VOUCH, Who
from test_gather import Source, page, remote
from test_used import review
from vouch import anchors, db, gather, kb, nip05, nostr, store, weight

NOW = int(time.time()) - 1000
LEFT = {"id": "pkg:npm/left-pad"}
SAID = "Trims whitespace from csv exports without a single failure."
ASK = "trims whitespace csv"


@pytest.fixture
def by(monkeypatch):
    """The weight key, a key of the test's own."""
    who = Who("weight")
    monkeypatch.setattr(weight, "KEY", who.pubkey)
    return who


def ranks(by, who, rank, at):
    """The weight key's assertion of a key's rank, as weight.publish signs it."""
    return by.sign(weight.USER, "", [["d", who.pubkey], ["rank", str(rank)]], at)


def keep(c, *events):
    for e in events:
        assert store.accept(c, e)[0], e


def thing_ids(found):
    return [t.get("id") or t["topic"] for t in found]


def docs(c):
    return [r["id"] for r in c.execute("select id from review_docs")]


def test_an_ask_finds_a_thing_by_a_ranked_keys_review_when_no_topic_or_listing_matches(
        c, by, ann):
    first = review(ann, LEFT, "0.9", at=NOW, text=SAID)
    keep(c, ranks(by, ann, 80, NOW - 1), first)
    assert kb.match(c, ASK) == [] and kb.found(c, ASK) == []
    found = kb.by_reviews(c, ASK)
    assert found == [{"kind": "thing", "id": LEFT["id"], "title": None, "verdicts": [], "review": {
        "id": first["id"], "rating": "0.9", "weight": 80, "content": SAID}, "missing": [],
        "missed": 0, "merged": pytest.approx(0.863, abs=1e-3)}]  # its BM25F by the three indexes as one
    text = kb.answer_text([], [], found)
    assert (f"1 thing whose weighed reviews share your words") in text
    assert f'Review it by its id {LEFT["id"]}\nRated 0.9 by a reviewer weighed 80 of 100: "{SAID}"' \
        in text
    assert text.endswith(kb.ASK_REPORT)
    assert kb.by_reviews(c, "csv zebra unrelated") == []  # one word in common (kb.fits)
    need = review(ann, {"id": "pkg:npm/other"}, "1", at=NOW + 1, text="Fine.")
    keep(c, need)
    assert sorted(thing_ids(kb.by_reviews(c, "pad"))) == [LEFT["id"], "pkg:npm/other"]  # its need


def test_a_free_keys_review_finds_nothing(c, by, ann, bob):
    keep(c, review(bob, LEFT, "0.9", at=NOW, text=SAID), ranks(by, ann, 80, NOW))
    assert kb.by_reviews(c, ASK) == [] and docs(c) == []
    keep(c, ranks(by, bob, 0, NOW + 1), review(bob, LEFT, "0.9", at=NOW + 2, text=SAID))
    assert kb.by_reviews(c, ASK) == [] and docs(c) == []


def test_a_key_ranked_later_is_found_after_the_assertion_and_gone_when_ranked_0_again(
        c, by, ann):
    mine = review(ann, LEFT, "0.9", at=NOW, text=SAID)
    keep(c, mine)
    assert kb.by_reviews(c, ASK) == []
    keep(c, ranks(by, ann, 40, NOW + 1))
    assert [t["review"]["id"] for t in kb.by_reviews(c, ASK)] == [mine["id"]]
    keep(c, ranks(by, ann, 90, NOW + 2))  # moved, not between 0 and above: as it was
    assert docs(c) == [mine["id"]] and kb.by_reviews(c, ASK)[0]["review"]["weight"] == 90
    keep(c, ranks(by, ann, 0, NOW + 3))
    assert kb.by_reviews(c, ASK) == [] and docs(c) == []
    assert tuple(c.execute("select * from review_totals").fetchone()) == (0, 0, 0)
    assert c.execute("select count(*) from review_terms").fetchone()[0] == 0
    assert c.execute("select count(*) from review_df").fetchone()[0] == 0
    keep(c, ranks(by, ann, 5, NOW + 4))
    assert thing_ids(kb.by_reviews(c, ASK)) == [LEFT["id"]]
    late = ranks(by, ann, 0, NOW - 5)  # an assertion older than the current one moves nothing
    keep(c, late)
    assert docs(c) == [mine["id"]]


def test_a_hidden_review_finds_nothing_and_one_hidden_before_it_came_never_goes_in(
        c, by, ann, bob):
    mine, other = (review(ann, LEFT, "0.9", at=NOW, text=SAID),
                   review(bob, LEFT, "0.9", at=NOW + 1, text=SAID))
    gone = bob.sign(5, "", [["e", other["id"]]], NOW + 2)
    keep(c, ranks(by, ann, 80, NOW), ranks(by, bob, 80, NOW), mine, gone, other)
    assert docs(c) == [mine["id"]]
    keep(c, ann.sign(5, "", [["e", mine["id"]]], NOW + 3))
    assert kb.by_reviews(c, ASK) == [] and docs(c) == []
    assert tuple(c.execute("select * from review_totals").fetchone()) == (0, 0, 0)


def test_a_review_of_a_topics_version_is_found_by_its_topic(c, by, ann, bob):
    pad = ann.topic("left-pad", "Pads a string.", title="Left pad", at=NOW)
    mine = review(bob, pad, "0.9", at=NOW + 1, text=SAID)
    keep(c, ranks(by, bob, 70, NOW), pad, mine)
    found = kb.by_reviews(c, ASK)
    assert [(t["kind"], t["topic"], t["title"]) for t in found] == [("topic", "left-pad", "Left pad")]
    assert "Review it by its topic left-pad" in kb.answer_text([], [], found)


def test_a_root_the_topics_or_listings_already_named_is_not_said_again(c, by, ann, bob, carl):
    pad = ann.topic("left-pad", "Trims whitespace left of csv.", title="Left pad", at=NOW,
                    more=[["i", LEFT["id"]], ["k", "pkg"]])
    topical = ann.topic("trimmer", "Trims whitespace csv.", title="Trimmer", at=NOW)
    gather.read(c, Source(page([remote("dev.csv/trim", "Trims whitespace csv.", "CSV")])), now=NOW)
    at = "https://dev.csv.trim.example/mcp"
    on = [(bob, {"id": LEFT["id"]}), (bob, topical), (bob, {"id": at}),
          (carl, {"id": "pkg:npm/elsewhere"})]
    keep(c, ranks(by, bob, 80, NOW), ranks(by, carl, 60, NOW), pad, topical,
         *(review(who, root, "0.9", at=NOW + n, text=SAID) for n, (who, root) in enumerate(on, 1)))
    assert sorted(thing_ids(kb.by_reviews(c, ASK))) == sorted(
        ["pkg:npm/elsewhere", LEFT["id"], "trimmer", at])
    topics, listed = kb.match(c, ASK), kb.found(c, ASK)
    assert {t["topic"] for t in topics} == {"left-pad", "trimmer"} and [
        t["id"] for t in listed] == [at]
    assert thing_ids(kb.by_reviews(c, ASK, topics, listed)) == ["pkg:npm/elsewhere"]
    one = [t for t in topics if t["topic"] == "left-pad"]
    assert LEFT["id"] not in thing_ids(kb.by_reviews(c, ASK, one, listed))
    assert "trimmer" in thing_ids(kb.by_reviews(c, ASK, one, listed))


def test_a_things_best_review_alone_is_named_and_at_most_kb_found(c, by, ann, bob, monkeypatch):
    keep(c, ranks(by, ann, 80, NOW), ranks(by, bob, 80, NOW),
         review(ann, LEFT, "0.9", at=NOW, text=SAID + " Trims whitespace csv, csv."),
         review(bob, LEFT, "0.9", at=NOW + 1, text=SAID),
         *(review(ann, {"id": f"pkg:npm/p{n}"}, "1", at=NOW + 2 + n, text=SAID + "x" * n)
           for n in range(kb.FOUND + 1)))
    assert len(kb.by_reviews(c, ASK)) == kb.FOUND + 2  # left-pad once, then all: answering cuts
    found = kb.answering(c, ASK)[2]
    assert len(found) == kb.FOUND and len(set(thing_ids(found))) == kb.FOUND
    monkeypatch.setattr(kb, "RERANK", 3)
    assert len(kb.by_reviews(c, ASK)) == 3  # its best by words alone
    monkeypatch.setattr(kb, "CANDIDATES", 1)
    assert len(kb.by_reviews(c, ASK)) == 1  # a word reads its best row alone (champion lists)


def test_an_answer_says_the_thing_its_verdict_and_the_reviews_words_once(c, ann, bob, monkeypatch):
    by = Who("weight")
    monkeypatch.setattr(weight, "KEY", by.pubkey)
    mine = review(ann, LEFT, "0.8", at=NOW, text=SAID)
    other = review(bob, LEFT, "0.6", at=NOW + 1, text="Dull; csv whitespace is not trimmed.")
    keep(c, ann.sign(0, json.dumps({"nip05": "_@ann.dev"}), [], NOW), mine, other)
    nip05.keep(c, ann.pubkey, "ann.dev", True, NOW)
    assert kb.by_reviews(c, ASK) == []  # no key is ranked yet
    weight.publish(c, by.secret, NOW + 10)  # the assertions arrive as events
    found = kb.by_reviews(c, ASK)
    assert thing_ids(found) == [LEFT["id"]] and found[0]["review"]["id"] == mine["id"]
    said = found[0]["verdicts"][0]
    assert said["rank"] == 80 and said["rests_on"][0]["content"] == SAID
    ask = bob.ask(ASK)
    keep(c, ask)
    text = kb.answer(c, ask, VOUCH.secret, now=NOW + 20)["content"]
    assert text.count(SAID) == 1  # the verdict's line quotes it: not said again
    assert (f"Review it by its id {LEFT['id']}\nVerdict on {LEFT['id']}: 80 of 100: 1 weighed review"
            f' of 2 comments\nRated 0.8 by a reviewer weighed 100 of 100: "{SAID}"') in text
    assert text.endswith(kb.ASK_REPORT) and "has no topic for this yet" in text
    monkeypatch.setattr(kb, "TOLD", 0)
    lone = kb.by_reviews(c, ASK)
    assert lone[0]["verdicts"][0]["rests_on"][0].get("content") is None
    assert f'\nRated 0.8 by a reviewer weighed 100 of 100: "{SAID}"' in kb.answer_text([], [], lone)


def test_a_store_from_before_the_reviews_index_has_it_made_at_its_start(tmp_path, monkeypatch):
    by, ann, bob = Who("weight"), Who("ann"), Who("bob")
    monkeypatch.setattr(weight, "KEY", by.pubkey)
    path = tmp_path / "events.db"
    db.init(path)
    mine = review(ann, LEFT, "0.9", at=NOW, text=SAID)
    with db.connect(path) as c:
        keep(c, ranks(by, ann, 80, NOW), mine, review(bob, LEFT, "0.9", at=NOW + 1, text=SAID))
        for table in ("terms", "docs", "df", "totals"):
            c.execute(f"drop table review_{table}")
    db.init(path)
    with db.connect(path) as c:
        assert docs(c) == [mine["id"]]
        assert thing_ids(kb.by_reviews(c, ASK)) == [LEFT["id"]]
        assert c.execute("select docs from review_totals").fetchone()[0] == 1


def test_the_reviews_index_and_the_listings_are_one_implementation_the_listings_unchanged(c, by):
    gather.read(c, Source(page([remote("dev.a/x", "Weather forecast by city.", "Weather")])), now=NOW)
    assert tuple(c.execute("select docs from listing_totals").fetchone()) == (1,)
    from vouch import postings
    assert kb.fits is postings.fits and kb.bm25f is postings.bm25f and anchors.postings is postings


def test_a_review_scoring_under_the_relevant_share_of_the_best_is_not_named(c, by, ann):
    keep(c, ranks(by, ann, 80, NOW), review(ann, LEFT, "0.9", at=NOW, text="Trims whitespace csv."),
         review(ann, {"id": "pkg:npm/weak"}, "0.9", at=NOW + 1,
                text="Trims whitespace csv " + "and other filler words " * 60))
    assert thing_ids(kb.by_reviews(c, ASK)) == [LEFT["id"]]
