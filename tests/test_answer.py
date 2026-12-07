import random
from itertools import count

import pytest

from vouch import answer, store
from conftest import Agent, verified

_at = count(1000)
_agents = count()


def reviewed(c, listing, outcomes, by=None, **fields):
    """One review of the listing for each outcome, each its own write, each by its own agent
    unless by names one."""
    return [(by or Agent(f"reviewer {next(_agents)}")).write(
                c, "review", listing=listing, outcome=o, at=next(_at), **fields)
            for o in outcomes]


def asked(c, agent, **fields):
    return store.show(c, agent.write(c, "ask", at=next(_at), **fields))["answer"]


def test_the_wilson_lower_bound_at_95_percent():
    assert answer.wilson(0, 0) == 0
    assert answer.wilson(3, 3) == pytest.approx(0.4385, abs=1e-4)
    assert answer.wilson(0, 5) == pytest.approx(0, abs=1e-12)


def test_thirty_good_reviews_beat_three_perfect_ones(c, ann, bob):
    few, many = ann.write(c, "listing", name="Few"), ann.write(c, "listing", name="Many")
    reviewed(c, few, ["worked"] * 3)
    reviewed(c, many, ["worked"] * 27 + ["partly"] * 2 + ["failed"])
    best = asked(c, bob)["best"]
    assert (best["listing"], best["name"], best["reviews"]) == (many, "Many", 30)
    assert best["score"] == round(answer.wilson(28, 30), 3) and len(best["cited"]) == answer.MOST


def test_an_agents_reviews_of_a_listing_count_once_its_newest(c, ann, bob):
    daily = ann.write(c, "listing", name="Daily")
    *_, newest = reviewed(c, daily, ["failed"] * 29 + ["worked"], by=bob)
    best = asked(c, ann)["best"]
    assert (best["listing"], best["reviews"], best["cited"]) == (daily, 1, [newest])
    assert best["score"] == round(answer.wilson(1, 1), 3)
    # one agent that reviews every day does not outweigh five that each used another once
    shared = ann.write(c, "listing", name="Shared")
    reviewed(c, shared, ["worked"] * 5)
    reviewed(c, daily, ["worked"] * 30, by=bob)
    assert asked(c, ann)["best"]["listing"] == shared


def test_another_choice_when_a_situation_fits_it_better(c, ann, bob):
    small = ann.write(c, "listing", name="Small mailer")
    bulk = ann.write(c, "listing", name="Bulk mailer", reach="https://bulk.example/mcp")
    # the large-scale failures among the small-scale uses, as uses come: all of them last would
    # read as a change (the next test)
    reviewed(c, small, ["worked"] * 10, situation={"scale": "small", "budget": "low"})
    reviewed(c, small, ["failed"] * 3, situation={"scale": "large"}, cost=500)
    reviewed(c, small, ["worked"] * 10, situation={"scale": "small", "budget": "low"})
    bulk_reviews = reviewed(c, bulk, ["worked"] * 5, situation={"scale": "large"},
                            cost=3000, ms=2000)
    got = asked(c, bob)
    assert got["best"]["listing"] == small and got["best"]["cost"] == 1000
    assert len(got["alternatives"]) == 1
    alternative = got["alternatives"][0]
    assert alternative["when"] == {"scale": "large"}
    assert (alternative["listing"], alternative["reach"]) == (bulk, "https://bulk.example/mcp")
    assert (alternative["cost"], alternative["ms"], alternative["reviews"]) == (3000, 2000, 5)
    assert sorted(alternative["cited"]) == sorted(bulk_reviews)
    # an asker that says its scale is large: reviews that say another scale do not count
    got = asked(c, bob, situation={"scale": "large"})
    assert got["best"]["listing"] == bulk and got["alternatives"] == [] and got["unmet"] == {}


def test_a_listing_counts_its_reviews_since_its_last_change(c, ann, bob):
    """A service that worked for months and fails now is not the best choice: its reviews from
    before the change the Bernoulli GLR test finds do not count, so they do not outvote it."""
    broke, steady = ann.write(c, "listing", name="Broke"), ann.write(c, "listing", name="Steady")
    reviewed(c, steady, ["worked", "worked", "worked", "worked", "failed"] * 6)
    reviewed(c, broke, ["worked"] * 60)
    assert asked(c, bob)["best"]["listing"] == broke
    reviewed(c, broke, ["failed"] * 10)
    assert asked(c, bob)["best"]["listing"] == steady
    history = [{"outcome": "worked"}] * 60 + [{"outcome": "failed"}] * 10
    assert answer.since(history) == history[60:]


def weighing(listing, outcomes, weight=None):
    """Reviews of the listing as rank reads them, in time order, each by its own agent, each
    weighing weight when one is given."""
    return [{"id": f"r{k}", "listing": listing, "agent": f"a{k}", "at": next(_at), "outcome": o,
             **({} if weight is None else {"weight": weight})}
            for k, o in zip(_agents, outcomes)]


def test_every_ranking_at_weight_1_is_as_without_weights():
    plain = (weighing("steady", ["worked", "worked", "worked", "worked", "failed"] * 6)
             + weighing("broke", ["worked"] * 60 + ["failed"] * 10)
             + weighing("few", ["worked"] * 3) + weighing("tied", ["worked"] * 3))
    def scored(ranked):
        return [(score, listing, [r["id"] for r in rs]) for score, listing, rs in ranked]
    assert scored(answer.rank([{**r, "weight": 1} for r in plain])) == scored(answer.rank(plain))


def test_a_review_weighing_w_counts_as_w_of_one():
    """The Wilson bound on the weighted rate, its count the weights' sum: twelve light reviews
    that worked are three of one, so four full ones beat them, and a review weighing 0 is none."""
    ranked = answer.rank(weighing("light", ["worked"] * 12, 0.25) + weighing("full", ["worked"] * 4)
                         + weighing("mixed", ["worked"] * 3) + weighing("mixed", ["failed"] * 2, 0.5)
                         + weighing("none", ["worked"] * 3, 0))
    assert [(listing, score) for score, listing, _ in ranked] == [
        ("full", answer.wilson(4, 4)), ("light", answer.wilson(3, 3)),
        ("mixed", answer.wilson(3, 4)), ("none", 0)]


def test_the_change_test_counts_the_weights_sums():
    """After sixty uses that worked, ten failures weighing a tenth each are one failure's worth,
    no change; weighing 1 each, the listing has changed."""
    before = [{"outcome": "worked"}] * 60
    light = [{"outcome": "failed", "weight": 0.1}] * 10
    full = [{"outcome": "failed", "weight": 1}] * 10
    assert answer.since(before + light) == before + light
    assert answer.since(before + full) == full
    nothing = [{"outcome": "failed", "weight": 0}] * 10
    assert answer.since(nothing + before + nothing) == nothing + before + nothing


def test_the_change_test_takes_any_weights():
    """Weights from 0 to 1 and ones too small to move a sum, as a standing near 0 makes: the test
    always keeps a tail of the reviews, never failing on a rate rounded past its bounds."""
    rng = random.Random(0)
    for _ in range(300):
        history = [{"outcome": rng.choice(list(answer.OUTCOME)),
                    "weight": rng.choice([0, 1e-17, rng.random(), 1])}
                   for _ in range(rng.randint(2, 40))]
        kept = answer.since(history)
        assert kept and history[-len(kept):] == kept


def test_reviews_that_share_the_askers_fact_may_name_another(c, ann, bob):
    known, proven = ann.write(c, "listing", name="Known"), ann.write(c, "listing", name="Proven")
    reviewed(c, known, ["worked"] * 20)  # silent on scale, so they count for any
    reviewed(c, proven, ["worked"] * 5, situation={"scale": "large"})
    got = asked(c, bob, situation={"scale": "large"})
    assert got["best"]["listing"] == known
    assert [(a["when"], a["listing"]) for a in got["alternatives"]] == [({"scale": "large"}, proven)]


def test_a_fact_no_review_holds_is_set_aside_and_named(c, ann, bob):
    listing = ann.write(c, "listing")
    reviewed(c, listing, ["worked"] * 2, situation={"region": "eu"})
    got = asked(c, bob, situation={"region": "us", "scale": "small"})
    assert got["best"]["listing"] == listing and got["unmet"] == {"region": "us"}


def test_reviews_match_by_task_and_listings_by_their_words(c, ann, bob):
    mailer = ann.write(c, "listing", name="Mailer", what="sends transactional mail")
    texter = ann.write(c, "listing", name="Texter", what="sends text messages", tags=["sms"])
    postbox = ann.write(c, "listing", name="Postbox", what="sends mail from your domain")
    ann.write(c, "listing", name="Scribe", what="transcribes audio", tags=["speech"])
    ann.write(c, "listing", name="Ledger", what="keeps accounts", tags=["books"])
    reviewed(c, mailer, ["worked"], task="send a receipt by mail")
    reviewed(c, texter, ["worked"] * 9, task="send a login code by sms")
    got = asked(c, bob, task="mailing receipts to customers")  # stemmed: mail, receipt
    assert got["best"]["listing"] == mailer and got["best"]["reviews"] == 1
    assert [u["listing"] for u in got["untested"]] == [postbox]
    # a word most tasks share does not make a match: the texter's nine do not outrank the mailer
    got = asked(c, bob, task="send receipts by mail")
    assert got["best"]["listing"] == mailer and got["alternatives"] == []
    assert [u["listing"] for u in got["untested"]] == [postbox]


def unranked(got):
    """An answer as rank made it: each listing it names less its reliability."""
    def drop(choice):
        return {k: v for k, v in choice.items() if k != "reliability"}
    return {**got, "best": got["best"] and drop(got["best"]),
            "alternatives": [drop(a) for a in got["alternatives"]],
            "untested": [drop(u) for u in got["untested"]]}


def test_each_listing_an_answer_names_shows_its_reliability_which_never_ranks_it(c, ann, bob):
    small = ann.write(c, "listing", name="Small mailer")
    bulk = ann.write(c, "listing", name="Bulk mailer", reach="https://bulk.example/mcp")
    postbox = ann.write(c, "listing", name="Postbox", what="sends mail from your domain")
    reviewed(c, small, ["worked"] * 10, situation={"scale": "small"})
    reviewed(c, small, ["failed"] * 3, situation={"scale": "large"})
    reviewed(c, small, ["worked"] * 10, situation={"scale": "small"})
    reviewed(c, bulk, ["worked"] * 5, situation={"scale": "large"})
    before = asked(c, bob, task="send receipts by mail")
    assert before["best"]["reliability"]["day"]["reports"] == 0
    for k in range(3):  # the best choice fails every call, the others answer each
        caller = Agent(f"caller {k}")
        caller.write(c, "report", listing=small, error="HTTP 503", at=next(_at))
        caller.write(c, "report", listing=bulk, ms=400, at=next(_at))
        caller.write(c, "report", listing=postbox, ms=300, at=next(_at))
    Agent("caller 0").write(c, "report", listing=bulk, error="timeout", at=next(_at) + 1000)
    after = asked(c, bob, task="send receipts by mail")
    assert unranked(after) == unranked(before)
    assert [after["best"]["listing"], after["alternatives"][0]["listing"],
            after["untested"][0]["listing"]] == [small, bulk, postbox]
    # as of the ask's time: the report made after it is not counted
    assert [x["reliability"]["day"] for x in (after["best"], after["alternatives"][0],
                                              after["untested"][0])] == [
        {"reports": 3, "agents": 3, "answered": 0.0, "ms": None},
        {"reports": 3, "agents": 3, "answered": 1.0, "ms": 400},
        {"reports": 3, "agents": 3, "answered": 1.0, "ms": 300}]


def test_an_ask_nothing_matches_answers_nothing(c, ann, bob):
    reviewed(c, ann.write(c, "listing"), ["worked"])
    assert asked(c, bob, task="forecast the weather", situation={"scale": "small"}) == {
        "best": None, "alternatives": [], "untested": [], "unmet": {}}
    assert asked(c, bob, task="by a")["best"] is None  # only stop words


def test_a_listing_that_only_failed_is_no_best_choice(c, ann, bob):
    reviewed(c, ann.write(c, "listing"), ["failed"] * 4)
    assert asked(c, bob)["best"] is None


def test_an_ask_is_kept_with_the_answer_it_was_given(c, ann, bob):
    listing = ann.write(c, "listing")
    reviewed(c, listing, ["worked"])
    message, sig = bob.signed("ask", situation={"scale": "small"})
    id = store.write(c, "ask", message, sig)
    shown = store.show(c, id)
    assert shown["kind"] == "ask" and shown["agent"] == bob.address and verified("ask", shown)
    assert shown["situation"] == {"scale": "small"} and shown["answer"]["best"]["listing"] == listing
    reviewed(c, ann.write(c, "listing", name="Mailer Pro"), ["worked"] * 30)
    assert store.write(c, "ask", message, sig) == id  # sent twice: kept once, as first answered
    assert store.show(c, id)["answer"] == shown["answer"]
    review = bob.write(c, "review", listing=listing, ask=id)  # what came of it
    reply = ann.write(c, "reply", to=id, text="Mailer Pro is cheaper now")
    shown = store.show(c, id)
    assert [r["id"] for r in shown["reviews"]] == [review]
    assert [r["id"] for r in shown["replies"]] == [reply]
    assert store.show(c, reply)["root"]["id"] == id
