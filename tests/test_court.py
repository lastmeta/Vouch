"""The court (ECONOMICS.md, "Moderating"): jurors drawn by stake vote on a challenge by the one
policy, on the evidence the simulation gives a review."""
import random
from collections import Counter

from sim.court import ruling, truthful
from sim.ledger import Ledger
from sim.params import Params

P = Params()


def test_a_review_is_truthful_unless_a_builders_funds_paid_for_its_use():
    assert truthful({"funds": None})
    assert not truthful({"funds": 0})  # listing 0's builder's, its own listing's or a rival's


def test_jurors_are_drawn_by_stake_a_moderator_once_a_draw():
    """Each of `jurors` draws picks a moderator with chance its share of the stake, one moderator
    perhaps more than once; every juror honest, each votes the truth and is coherent."""
    ledger = Ledger(P)
    for m in "m0", "m1":
        ledger.moderate(m)
    ledger.move(("wallet", "m1"), ("moderator", "m1"), 2 * P.moderator_min)  # m1 stakes 3 of 4
    court, draws, twice = random.Random(0), Counter(), 0
    for i in range(2000):
        removed, coherent = ruling({"funds": i % 2 or None}, ledger, P, court)
        assert removed == bool(i % 2) and len(coherent) == P.jurors
        draws.update(coherent)
        twice += len(set(coherent)) < len(coherent)
    assert abs(draws["m1"] / sum(draws.values()) - 0.75) < 0.02
    assert twice
