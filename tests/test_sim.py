"""ECONOMICS.md's claims, each over many worlds of the simulation, one world a seed."""
import math
import random
from statistics import mean, stdev

import pytest

from vouch.answer import Z
from sim.ledger import Ledger, Unbalanced
from sim.observe import GRID, Observer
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


def test_the_observer_is_bayes_over_the_day_a_rate_was_last_drawn():
    """Its running sums give the posterior taken straight from the definition: each day the rate
    was last drawn on, or none, by its prior chance and the reviews' chance before and after it."""
    world = World(days=12)
    r = random.Random(0)
    observer, reviews = Observer(world), []
    for d in range(world.days):
        listing = observer.listings[0]
        once = world.drift / world.days
        lo, hi = world.rates
        rates = [lo + (g + 0.5) * (hi - lo) / GRID for g in range(GRID)]
        def chance(rs, p):
            return math.prod(p ** k * (1 - p) ** (n - k) for k, n in rs)
        f = [(1 - world.drift + once * (world.days - d)) * chance(reviews, p)
             + sum(once * mean(chance(reviews[:c], q) for q in rates) * chance(reviews[c:], p)
                   for c in range(1, d + 1))
             for p in rates]
        assert listing.posterior() == pytest.approx([x / sum(f) for x in f], rel=1e-9)
        n = r.choice([0, 1, 3])
        reviews.append((r.randint(0, n), n))
        observer.day([reviews[-1]] + [(0, 0)] * (world.listings - 1))


def right_share(worlds):
    """The lower bound at 95% on the mean, over worlds, of each one's share of asks where the
    reviews can tell answered with the true best."""
    shares = []
    for w in worlds:
        if pairs := [(d.best, d.told) for d in w.days if d.told is not None]:
            shares.append(mean(named == told for named, told in pairs))
    return mean(shares) - Z * stdev(shares) / math.sqrt(len(shares))


def test_claim_2_the_truth_wins_where_rates_hold_still(still):
    assert right_share(still) >= 0.9


def test_claim_2_the_truth_wins_where_rates_change(drifting):
    assert right_share(drifting) >= 0.9



HERDING = World(days=200, herders=0.2)  # 100 agents, each with a record of reviews to stand on


@pytest.fixture(scope="module")
def herding():
    return [run(s, world=HERDING) for s in SEEDS]


def ahead(worlds, measure):
    """The lower bound at 95% on the mean, over worlds, of how far honest reviewers are ahead of
    herders by a measure of each kind's agents that reviewed."""
    gaps = []
    for w in worlds:
        of = {k: [a for a in w.agents.values() if a.kind == k and a.reviews]
              for k in ("honest", "herder")}
        gaps.append(measure(of["honest"]) - measure(of["herder"]))
    return mean(gaps) - Z * stdev(gaps) / math.sqrt(len(gaps))


def standing(agents):
    return mean(a.standing for a in agents)


def net(agents):
    """Their net per review."""
    return sum(a.net for a in agents) / sum(a.reviews for a in agents)


@pytest.mark.xfail(strict=True, reason="a review's log gain over the consensus scores a herder's "
                   "as an honest one's here: the vouch owner's Score goal")
def test_claim_4_herding_loses_standing(herding):
    assert ahead(herding, standing) > 0


@pytest.mark.xfail(strict=True, reason="each review weighs 1, so a herder's earns as an honest "
                   "one's: the vouch owner's Weights goal")
def test_claim_4_herding_loses_net(herding):
    assert ahead(herding, net) > 0


def test_a_net_is_what_the_contracts_paid_less_gas_and_the_locked_stakes_cost(herding):
    world = herding[0]
    for name, agent in world.agents.items():
        cost = world.ledger.carried[name] * Params().stake_cost // 10_000 // 365
        assert agent.net == world.ledger.paid[name] - world.ledger.spent[name] - cost
    assert {a.kind for a in world.agents.values()} == {"honest", "herder", "moderator"}
    assert world.agents["m0"].reviews == 0 and world.ledger.carried["m0"]
