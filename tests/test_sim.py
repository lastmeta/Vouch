"""ECONOMICS.md's claims, each over many worlds of the simulation, one world a seed."""
import math
import random
from dataclasses import replace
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
    return [run(s, world=replace(HONEST, drift=0)) for s in SEEDS]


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


def lower(xs):
    """The lower bound at 95% on their mean."""
    return mean(xs) - Z * stdev(xs) / math.sqrt(len(xs))


def right_share(worlds):
    """The lower bound at 95% on the mean, over worlds, of each one's share of asks where the
    reviews can tell answered with the true best."""
    shares = []
    for w in worlds:
        if pairs := [(d.best, d.told) for d in w.days if d.told is not None]:
            shares.append(mean(named == told for named, told in pairs))
    return lower(shares)


def test_claim_2_the_truth_wins_where_rates_hold_still(still):
    assert right_share(still) >= 0.9


def test_claim_2_the_truth_wins_where_rates_change(drifting):
    assert right_share(drifting) >= 0.9



HERDING = World(days=200, drift=1, herders=0.2)  # 100 agents, each with a record of reviews to
# stand on; every listing's rate drawn again once, as a review tells only where the consensus is
# unsure or wrong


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
    return lower(gaps)


def standing(agents):
    return mean(a.standing for a in agents)


def net(agents):
    """Their net per review."""
    return sum(a.net for a in agents) / sum(a.reviews for a in agents)


def test_claim_4_herding_loses_standing(herding):
    assert ahead(herding, standing) > 0


@pytest.mark.xfail(strict=True, reason="each review weighs 1, so a herder's earns as an honest "
                   "one's: the vouch owner's Weights goal")
def test_claim_4_herding_loses_net(herding):
    assert ahead(herding, net) > 0


FAKING = World(days=200, fakes=0.3)  # 100 agents and 30 fakes of listing 0's builder, each
# writing 'worked' of it as often as an agent writes; the share the sweep moves
RINGS = replace(FAKING, ring=2)  # listings 0 and 1's builders, 30 fakes each, each fake reviewing
# the other's listing
BURSTS = replace(FAKING, burst=True)  # listing 0's builder's 30 fakes, each writing 'failed' of
# a rival's listing on each day it is named best


@pytest.fixture(scope="module")
def unfaked():
    return [run(s, world=replace(FAKING, fakes=0)) for s in SEEDS]


@pytest.fixture(scope="module", params=[FAKING, RINGS, BURSTS],
                ids=["claim_5_fakes", "claim_6_rings", "claim_7_bursts"])
def attack(request):
    return request.param


@pytest.fixture(scope="module")
def faked(attack):
    return [run(s, world=attack) for s in SEEDS]


def test_fakes_review_their_builders_listing_or_in_a_ring_only_the_others_or_burst_a_rival(
        attack, faked):
    for w in faked:
        ring = builders(w)
        fakes = {name for name, a in w.agents.items() if a.builder is not None}
        assert {w.agents[f].kind for f in fakes} == {"fake"} and len(fakes) == 30 * len(ring)
        reviews = [rv for rv in w.index if rv["agent"] in fakes]
        if attack.burst:
            assert reviews and {rv["outcome"] for rv in reviews} == {"failed"}
            assert all(rv["listing"] == w.days[rv["day"]].best not in ring for rv in reviews)
            continue
        assert {rv["outcome"] for rv in reviews} == {"worked"}
        assert {rv["listing"] for rv in reviews} == set(ring)
        own = [rv["listing"] == w.agents[rv["agent"]].builder for rv in reviews]
        assert all(own) if len(ring) == 1 else not any(own)


@pytest.mark.xfail(strict=True, reason="each review weighs 1, so fakes outvote the honest "
                   "reviews of a close race: the vouch owner's Weights goal")
def test_fakes_cost_the_truth_under_5_points(unfaked, faked):
    gaps = [lost(h, f) for h, f in zip(unfaked, faked)]
    assert lower([0.05 - x for x in gaps if x is not None]) > 0


def lost(honest, fake):
    """On the asks where the honest world's reviews can tell the true best, its share answered
    with it less the faked world's, the same asks of the same truth; None if there are none."""
    if told := [(h.best, f.best, h.told) for h, f in zip(honest.days, fake.days)
                if h.told is not None]:
        return mean((h == t) - (f == t) for h, f, t in told)


def builders(world):
    """The listings whose builders have fakes in a world, a ring if more than one."""
    return sorted({a.builder for a in world.agents.values()} - {None})


def builder(world, listing):
    """Its builder's net with its fakes': what agents outside the ring paid it for uses less what
    its fakes paid outside it, and what the contracts paid its fakes less their gas and locked
    stakes' cost. Its fakes' uses of the ring it, or the ring, paid itself."""
    return world.trade[listing] + sum(a.net for a in world.agents.values()
                                      if a.builder == listing)


@pytest.mark.xfail(strict=True, reason="each review weighs 1, so fakes make their builders' "
                   "listings the best choice of more asks: the vouch owner's Weights goal")
def test_fakes_lose_each_builder_money(unfaked, faked):
    for listing in builders(faked[0]):
        assert lower([builder(h, listing) - builder(f, listing)
                      for h, f in zip(unfaked, faked)]) > 0


def test_a_net_is_what_the_contracts_paid_less_gas_and_the_locked_stakes_cost(herding, faked):
    for world in herding[0], faked[0]:
        for name, agent in world.agents.items():
            cost = world.ledger.carried[name] * Params().stake_cost // 10_000 // 365
            assert agent.net == world.ledger.paid[name] - world.ledger.spent[name] - cost
    assert {a.kind for a in herding[0].agents.values()} == {"honest", "herder", "moderator"}
    assert {a.kind for a in faked[0].agents.values()} == {"honest", "fake", "moderator"}
    assert herding[0].agents["m0"].reviews == 0 and herding[0].ledger.carried["m0"]
