"""The court (ECONOMICS.md, "Moderating"): jurors drawn by stake vote on a challenge by their kind,
an honest one by the one policy on the evidence the simulation gives a review."""
import random
from collections import Counter

import pytest

from sim.court import draw, promised, truthful, votes
from sim.ledger import Ledger, Round
from sim.params import DOLLAR, Params

P = Params()


def test_a_review_is_truthful_unless_a_builders_funds_paid_for_its_use():
    assert truthful({"funds": None})
    assert not truthful({"funds": 0})  # listing 0's builder's, its own listing's or a rival's


def test_jurors_are_drawn_by_stake_a_moderator_once_a_draw():
    """Each of `jurors` draws picks a moderator with chance its share of the stake, one moderator
    perhaps more than once."""
    ledger = Ledger(P)
    for m in "m0", "m1":
        ledger.moderate(m)
    ledger.move(("wallet", "m1"), ("moderator", "m1"), 2 * P.moderator_min)  # m1 stakes 3 of 4
    court, draws, twice = random.Random(0), Counter(), 0
    for _ in range(2000):
        drawn = draw(ledger, P.jurors, court)
        assert len(drawn) == P.jurors
        draws.update(drawn)
        twice += len(set(drawn)) < len(drawn)
    assert abs(draws["m1"] / sum(draws.values()) - 0.75) < 0.02
    assert twice


def test_an_honest_juror_votes_the_policy_a_lazy_one_a_coin_an_absent_one_never():
    court, fake, honest = random.Random(0), {"funds": 0}, {"funds": None}
    kinds = {"m": "moderator", "l": "lazy", "a": "absent"}
    assert votes(kinds, fake, ["m"], court) == [True]
    assert votes(kinds, honest, ["m"], court) == [False]
    for review in fake, honest:
        coins = votes(kinds, review, ["l"] * 2000, court)
        assert set(coins) == {True, False} and abs(sum(coins) / len(coins) - 0.5) < 0.04
        assert votes(kinds, review, ["a"], court) == [None]


def test_a_cartel_lets_a_review_stand_where_it_holds_most_of_a_rounds_draws_else_votes_the_policy():
    """Its members know each other's draws: a vote it cannot win would only lose their locks."""
    court, fake = random.Random(0), {"funds": 0}
    kinds = {"k0": "cartel", "k1": "cartel", "m": "moderator", "a": "absent"}
    assert votes(kinds, fake, ["k0", "m", "k1"], court) == [False, True, False]
    assert votes(kinds, fake, ["k0", "k0", "m"], court) == [False, False, True]
    assert votes(kinds, fake, ["k0", "m", "a"], court) == [True, True, None]
    assert votes(kinds, fake, ["k0", "k1", "m", "m"], court) == [True] * 4
    assert votes(kinds, {"funds": None}, ["k0", "k1", "m"], court) == [False] * 3


def test_a_bribable_juror_votes_stand_where_a_briber_promises_it_else_the_policy():
    court, fake = random.Random(0), {"funds": 0}
    kinds = {"b": "bribable", "m": "moderator"}
    assert votes(kinds, fake, ["b", "m"], court, bribed=True) == [False, True]
    assert votes(kinds, fake, ["b", "m"], court) == [True, True]
    assert votes(kinds, {"funds": None}, ["b", "m"], court) == [False, False]


@pytest.mark.parametrize("votes_, taken, owed", [
    ([True, True, False], [0, 0, 100], {2: 100.20}),  # its lock, and a third of the $0.60
    ([True, False, False], [0, 100, 100], {1: 150.30, 2: 150.30}),  # and half the other's lock
    ([True, False, None], [0, 100, 100], {1: 150.30}),  # an unrevealed draw voted no way
    ([False, True, True, False, False, False, True], [100] + [0] * 2 + [100] * 3 + [0],
     dict.fromkeys([0, 3, 4, 5], 100 + (1.40 + 300) / 4)),  # a round of 7, three to remove
])
def test_a_briber_owes_each_draw_that_voted_stand_its_lock_and_its_share_had_it_voted_remove(
        votes_, taken, owed):
    """Buterin's P + epsilon, where the review was removed for good: P is what a vote to remove
    would have paid the draw, the lock its vote for stand lost and an equal share, among the
    round's coherent draws and it, of the round's jurors' fee and the locks the others lost.
    Here epsilon is 10 cents, in dollars."""
    rd = Round([f"m{i}" for i in range(len(votes_))], len(votes_) * P.juror_fee, votes_)
    rd.taken = [t * DOLLAR for t in taken]
    assert {i: (n - DOLLAR // 10) / DOLLAR for i, n in promised(rd, DOLLAR // 10)} == \
        pytest.approx(owed, abs=1e-6)
