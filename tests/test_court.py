"""The court (ECONOMICS.md, "Moderating"): jurors drawn by stake vote on a challenge by their kind,
an honest one by the one policy on the evidence the simulation gives a review."""
import random
from collections import Counter

from sim.court import draw, truthful, vote
from sim.ledger import Ledger
from sim.params import Params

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
        drawn = draw(ledger, P, court)
        assert len(drawn) == P.jurors
        draws.update(drawn)
        twice += len(set(drawn)) < len(drawn)
    assert abs(draws["m1"] / sum(draws.values()) - 0.75) < 0.02
    assert twice


def test_an_honest_juror_votes_the_policy_a_lazy_one_a_coin_an_absent_one_never():
    court, fake, honest = random.Random(0), {"funds": 0}, {"funds": None}
    assert vote("moderator", fake, court) and not vote("moderator", honest, court)
    for review in fake, honest:
        coins = [vote("lazy", review, court) for _ in range(2000)]
        assert set(coins) == {True, False} and abs(sum(coins) / len(coins) - 0.5) < 0.04
        assert vote("absent", review, court) is None
