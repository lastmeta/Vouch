"""ECONOMICS.md's standing: the chance an agent reports as Vouch's trusted agents do, Dawid and
Skene's classes learned by EM, the trusted agents' uses the gold."""
import math
import random
from collections import Counter

import pytest

from vouch.answer import OUTCOME
from vouch.standing import TRUTHFUL, WRONG, Standings, chance, marginal, predictive, prior

SHARES = prior(["worked", "failed"])


def sequence(outcomes, given=Counter()):
    """The log chance of these outcomes one by one, each at the rate those before it and `given`
    gave."""
    seen, total = Counter(given), 0.0
    for o in outcomes:
        total += math.log(chance(seen, SHARES, o))
        seen[o] += 1
    return total


def test_a_rate_starts_from_the_whole_indexs_shares():
    """PRIOR_COUNT reviews' worth of the index's outcome shares, smoothed by add-one, a
    Dirichlet prior: with no reviews of a listing its chances are the index's smoothed shares,
    and each review moves them; an outcome the index never saw is unlikely, not impossible."""
    shares = prior(["worked"] * 3 + ["failed"])
    assert shares == pytest.approx({"worked": 8 / 7, "partly": 2 / 7, "failed": 4 / 7})
    assert chance(Counter(), shares, "worked") == pytest.approx(4 / 7)
    assert chance(Counter(failed=1), shares, "failed") == pytest.approx((1 + 4 / 7) / 3)
    assert chance(Counter(worked=5), prior(["worked"] * 9), "failed") > 0
    assert prior([]) == {o: pytest.approx(2 / 3) for o in OUTCOME}


def test_a_class_predicts_an_agents_outcomes_at_the_rate_its_evidence_gave():
    """The Dirichlet-multinomial: the chance of the outcomes one by one, in any order, each at the
    rate the evidence and those before it gave."""
    outcomes = ["worked", "failed", "worked", "worked"]
    assert marginal(Counter(outcomes), SHARES) == pytest.approx(sequence(outcomes))
    assert marginal(Counter(outcomes), SHARES) == pytest.approx(sequence(sorted(outcomes)))
    gold = Counter(worked=7, failed=3)
    assert predictive(Counter(outcomes), gold, SHARES) == pytest.approx(sequence(outcomes, gold))
    half = {o: k / 2 for o, k in gold.items()} | {"partly": 0}
    assert predictive(Counter(outcomes), half, SHARES) > predictive(Counter(outcomes), Counter(),
                                                                    SHARES)


def review(i, agent, outcome="worked", listing="L", day=None):
    """Each on its own day, the day its id, unless given one."""
    return {"id": i, "agent": agent, "listing": listing, "outcome": outcome,
            "day": i if day is None else day}


TRUSTED = {f"p{i}" for i in range(20)}  # Vouch's own


def standing(truthful, untruthful, removed=0):
    """An agent's standing from its outcomes' log chance in each class."""
    odds = math.log(TRUTHFUL / (1 - TRUTHFUL)) + removed * math.log(WRONG) + truthful - untruthful
    return 1 / (1 + math.exp(-odds))


def test_a_trusted_agent_stands_at_1_and_a_new_one_at_the_prior_till_a_days_end():
    standings = Standings(TRUSTED)
    standings.write(review(0, "p0", "failed"), SHARES)
    standings.write(review(1, "a", "worked"), SHARES)
    assert standings.of("p0") == 1.0 and standings.of("a") == TRUTHFUL
    assert set(standings.mine) == {"a"}
    standings.day()
    assert standings.of("a") != TRUTHFUL and standings.of("p0") == 1.0


def test_an_agent_alone_is_judged_by_the_gold_against_the_prior_never_its_own_rate():
    """With no other untrusted agent, the truthful class's evidence is the trusted agents' uses of
    each listing, the untruthful class's none but the prior: an agent's own reviews never fit its
    own class (leave-one-out). Its listings' chances multiply."""
    standings = Standings(TRUSTED)
    for i in range(20):
        standings.write(review(i, f"p{i}", "worked" if i % 5 else "failed"), SHARES)
    standings.write(review(20, "p0", "failed", listing="M"), SHARES)
    mine = ["worked", "worked", "failed", "worked"]
    for i, o in enumerate(mine):
        standings.write(review(30 + i, "a", o), SHARES)
    standings.write(review(40, "a", "worked", listing="M"), SHARES)
    standings.day()
    truthful = (predictive(Counter(mine), Counter(worked=16, failed=4), SHARES)
                + predictive(Counter(worked=1), Counter(failed=1), SHARES))
    untruthful = marginal(Counter(mine), SHARES) + marginal(Counter(worked=1), SHARES)
    assert standings.of("a") == pytest.approx(standing(truthful, untruthful))


def test_a_removed_review_multiplies_its_agents_odds_of_being_truthful_by_wrong():
    """WRONG, the chance a ruling removes a truthful review."""
    def odds(removed):
        standings = Standings(TRUSTED)
        r = review(0, "a", "worked")
        standings.write(r, SHARES)
        if removed:
            standings.remove(r)
        standings.day()
        return standings.of("a") / (1 - standings.of("a"))
    assert odds(True) == pytest.approx(WRONG * odds(False))


def gold(standings, worked):
    """20 trusted uses of listing L, `worked` of every 4 working."""
    for i in range(20):
        standings.write(review(i, f"p{i}", "worked" if i % 4 < worked else "failed", day=0),
                        SHARES)


def test_the_untruthful_share_a_rate_of_each_listing_learned_from_the_others():
    """Two agents that write 'worked' of a listing whose gold says 'failed' most often each make
    the other's outcomes likelier in the untruthful class than one alone does, so each stands
    lower than it would alone: Dawid and Skene's EM, each agent's reviews weighing its chance of
    being untruthful in that class's evidence and the rest in the truthful's."""
    def of(fakes):
        standings = Standings(TRUSTED)
        gold(standings, 1)
        for f in range(fakes):
            for d in range(3):
                standings.write(review(100 + 10 * f + d, f"f{f}", "worked", day=1 + d), SHARES)
        standings.day()
        return standings.of("f0")
    assert of(2) < of(1) < TRUTHFUL


def test_where_no_agent_lies_standings_stay_near_the_prior_whatever_each_wrote():
    """Both classes learn the same rate, so one review's outcome, a success or a failure, moves
    its agent little: no review weighs more for agreeing with the gold's noise."""
    rng = random.Random(0)
    standings = Standings(TRUSTED)
    gold(standings, 3)
    for i in range(200):
        standings.write(review(100 + i, f"h{i}", "worked" if rng.random() < 0.75 else "failed",
                               day=1), SHARES)
    for _ in range(10):
        standings.day()
    assert all(abs(standings.of(f"h{i}") - TRUTHFUL) < 0.05 for i in range(200))


def test_a_truthful_agent_nears_1_whatever_its_reviews_tell_and_a_liar_nears_0():
    """Over 200 days of a listing that works 60% of the time: trusted agents, untrusted honest
    ones and fakes that write 'worked' each day one of them writes."""
    rng = random.Random(0)
    trusted = {f"p{i}" for i in range(10)}
    standings = Standings(trusted)
    honest, fakes = [f"h{i}" for i in range(20)], [f"f{i}" for i in range(10)]
    i = 0
    for d in range(200):
        for agent in rng.sample(sorted(trusted) + honest + fakes, 8):
            outcome = "worked" if agent in fakes or rng.random() < 0.6 else "failed"
            standings.write(review(i, agent, outcome, day=d), SHARES)
            i += 1
        standings.day()
    assert min(standings.of(a) for a in honest) > 0.6
    assert sorted(standings.of(a) for a in honest)[len(honest) // 2] > 0.9
    assert max(standings.of(a) for a in fakes) < 0.05


def test_a_crowd_of_fakes_cannot_take_the_truthful_class_where_few_trusted_uses_are_in(
        monkeypatch):
    """Thirty fakes write 'failed' of a listing, three days running, that one trusted use says
    works: the untrusted count in the truthful class's evidence at most ANCHOR times the trusted
    uses, so the fakes fall well below the prior; with no cap their reviews are most of the
    truthful class's evidence too, and they stay near it."""
    def fake():
        standings = Standings(TRUSTED)
        standings.write(review(0, "p0", "worked", day=0), SHARES)
        for d in range(1, 4):
            for f in range(30):
                standings.write(review(100 * d + f, f"f{f}", "failed", day=d), SHARES)
            standings.day()
        return standings.of("f0")
    assert fake() < 0.25
    monkeypatch.setattr("vouch.standing.ANCHOR", math.inf)
    assert fake() > 0.4
