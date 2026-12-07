"""ECONOMICS.md's claims, each over many worlds of the simulation, one world a seed."""
import math
from statistics import mean, stdev

import pytest

from vouch.answer import Z
from sim.ledger import Ledger, Unbalanced
from sim.params import Params, World
from sim.run import run

SEEDS = range(20)
HONEST = World(days=200, agents=1000)  # a review an agent's only one of a listing, mostly


@pytest.fixture(scope="module")
def still():
    return [run(s, world=World(**{**HONEST.__dict__, "drift": 0})) for s in SEEDS]


@pytest.fixture(scope="module")
def drifting():
    return [run(s, world=HONEST) for s in SEEDS]


def test_the_contracts_never_pay_what_they_do_not_hold():
    ledger = Ledger(Params())
    ledger.move(("wallet", "a"), ("fees",), 5)
    with pytest.raises(Unbalanced):
        ledger.move(("fees",), ("vouch",), 6)


def test_claim_1_the_ledger_balances(still, drifting):
    """Each run checked it at every step; once the last window closed, all that was earned or
    bonded was paid out or freed, and the contracts hold only stakes and the pool's rounding."""
    for world in still + drifting:
        ledger = world.ledger
        assert not ledger.live and not +ledger.locked
        assert not any(n for (kind, *_), n in ledger.accounts.items() if kind in ("held", "fees"))
        assert ledger.accounts["pool",] < len(ledger.moderators)


def told_apart(day):
    """The true best, where the evidence can tell it: its rate leads each other listing's by Z
    standard errors of the difference, counting the reviews that counted since each rate last
    changed; else None."""
    rates, n = day.rates, day.evidence
    best = max(range(len(rates)), key=rates.__getitem__)
    if not all(n.get(i) for i in range(len(rates))):
        return None
    var = [p * (1 - p) / n[i] for i, p in enumerate(rates)]
    if all(rates[best] - rates[i] >= Z * math.sqrt(var[best] + var[i])
           for i in range(len(rates)) if i != best):
        return best
    return None


def right_share(worlds):
    """The lower bound at 95% on the mean, over worlds, of each one's share of asks where the
    evidence can tell answered with the true best."""
    shares = []
    for w in worlds:
        if told := [(d.best, best) for d in w.days if (best := told_apart(d)) is not None]:
            shares.append(mean(named == best for named, best in told))
    return mean(shares) - Z * stdev(shares) / math.sqrt(len(shares))


def test_claim_2_the_truth_wins_where_rates_hold_still(still):
    assert right_share(still) >= 0.9


@pytest.mark.xfail(strict=True, reason="rank weighs a review written before a listing's rate "
                   "changed as one written after; recency is the vouch owner's next goal")
def test_claim_2_the_truth_wins_where_rates_change(drifting):
    assert right_share(drifting) >= 0.9
