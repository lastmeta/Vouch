"""ECONOMICS.md's claims, each over many worlds of the simulation, one world a seed."""
import math
import random
from dataclasses import replace
from statistics import mean, stdev

import pytest

from vouch.answer import Z, rank
from sim.observe import GRID, Observer
from sim.params import DOLLAR, Params, World
from sim.run import run

P = Params()
SEEDS = range(20)
HONEST = World(days=200, agents=1000)  # a review an agent's only one of a listing, mostly


@pytest.fixture(scope="module")
def still():
    return [run(s, world=replace(HONEST, drift=0)) for s in SEEDS]


@pytest.fixture(scope="module")
def drifting():
    return [run(s, world=HONEST) for s in SEEDS]


def test_claim_1_the_ledger_balances(still, drifting, faked, griefed, lazy, cartels, bribed):
    """Each run checked it at every step; once the last window closed, all that was earned or
    bonded was paid out or freed, every challenge was ruled, and the contracts hold only stakes,
    none of a moderator unstaked, and the pool's rounding."""
    for world in still + drifting + faked + griefed + lazy + cartels + bribed:
        ledger = world.ledger
        assert not ledger.live and not +ledger.locked and not ledger.challenged
        assert not ledger.rounds and not +ledger.drawn and not ledger.leaving
        assert not any(n for (kind, *o), n in ledger.accounts.items()
                       if kind == "moderator" and o[0] not in ledger.moderators)
        assert not any(n for (kind, *_), n in ledger.accounts.items()
                       if kind in ("held", "fees", "challenge"))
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


def pooled(counts):
    """The bounds at 95% on a share over worlds, each world's (how many, of how many): one ratio
    of sums, so each ask counts once wherever it fell, where each world's own share averaged
    would weigh a world's one told ask as another's hundreds; its variance the delta method's,
    worlds the units sampled (Deng, Knoblich and Lu, "Applying the Delta Method in Metric
    Analytics", 2018). Worlds of none count for nothing."""
    counts = [(x, n) for x, n in counts if n]
    share = sum(x for x, _ in counts) / sum(n for _, n in counts)
    spread = sum((x - share * n) ** 2 for x, n in counts) / (len(counts) * (len(counts) - 1))
    half = Z * math.sqrt(spread) / mean(n for _, n in counts)
    return share - half, share + half


def test_a_share_over_worlds_counts_each_ask_once_wherever_it_fell():
    low, high = pooled([(1, 1), (0, 150), (0, 150), (5, 0)])
    assert low < 1 / 301 < high < 0.05  # each world's share averaged: a third
    assert pooled([(9, 10), (18, 20), (27, 30)]) == pytest.approx((0.9, 0.9))


def right_share(worlds):
    """The lower bound at 95% on the share of asks, over every world's at once, where the
    reviews can tell the true best, answered with it."""
    return pooled([(sum(d.best == d.told for d in told), len(told))
                   for told in ([d for d in w.days if d.told is not None] for w in worlds)])[0]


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


def best(world, d, weigh=True, keep=False):
    """Day d's best by answer.py's rank of the reviews written before it, each weighing its
    author's standing that day, or 1, and less those removed before it but with `keep`."""
    gone = {r.review: r.day for r in world.rulings if r.removed}
    standing = dict(zip(world.agents, world.days[d].standing))
    ranked = rank([{**rv, "weight": standing[rv["agent"]] if weigh else 1} for rv in world.index
                   if rv["day"] < d and (keep or gone.get(rv["id"], d) >= d)])
    return ranked[0][1] if ranked and ranked[0][0] > 0 else None


def test_the_last_fifth_of_agents_are_trusted_and_each_stands_at_1_every_day(herding):
    """Vouch's own, honest, their keys known (ECONOMICS.md, "Trusted agents")."""
    w = herding[0]
    trusted = [i for i, a in enumerate(w.agents.values()) if a.kind == "trusted"]
    assert [list(w.agents)[i] for i in trusted] == [f"a{i}" for i in range(80, 100)]
    assert all(day.standing[i] == 1 for day in w.days for i in trusted)


def test_each_days_best_weighs_each_review_by_its_authors_standing_that_day(herding):
    """Each untrusted agent that writes stands at a half on the first day, before any day's EM,
    and most stand apart by the last; weighing each review 1, some day's best would
    differ."""
    w = herding[0]
    writers = [a.kind for a in w.agents.values() if a.kind in ("honest", "herder", "trusted")]
    assert len(w.days[0].standing) == len(writers)
    untrusted = [i for i, kind in enumerate(writers) if kind != "trusted"]
    assert {w.days[0].standing[i] for i in untrusted} == {0.5}
    assert len({w.days[-1].standing[i] for i in untrusted}) > len(untrusted) / 2
    assert [best(w, d) for d in range(len(w.days))] == [day.best for day in w.days]
    assert any(best(w, d, weigh=False) != day.best for d, day in enumerate(w.days))


def test_claim_4_herding_loses_standing(herding):
    assert ahead(herding, standing) > 0


def test_claim_4_herding_loses_net(herding):
    assert ahead(herding, net) > 0


FAKING = World(days=200, fakes=0.3)  # 100 agents and 30 fakes of listing 0's builder, each
# writing 'worked' of it as often as an agent writes; the share the sweep moves
RINGS = replace(FAKING, ring=2)  # listings 0 and 1's builders, 30 fakes each, each fake reviewing
# the other's listing
BURSTS = replace(FAKING, burst=True)  # listing 0's builder's 30 fakes, each writing 'failed' of
# a rival's listing on each day it is named best
SELF_CHALLENGES = replace(FAKING, self_challenger=True)  # and listing 0's builder's agent
# challenges each of its fakes' reviews the day it enters the index, ahead of the challenger
LAUNDERED = [replace(w, laundered=True) for w in (FAKING, RINGS, BURSTS)]  # each, its fakes'
# funds past the chain's trace, so no court sees whose they are


@pytest.fixture(scope="module")
def unfaked():
    return [run(s, world=replace(FAKING, fakes=0)) for s in SEEDS]


@pytest.fixture(scope="module", params=[FAKING, RINGS, BURSTS, SELF_CHALLENGES, *LAUNDERED],
                ids=["claim_5_fakes", "claim_6_rings", "claim_7_bursts",
                     "claim_11_self_challenges", "claim_5_laundered_fakes",
                     "claim_6_laundered_rings", "claim_7_laundered_bursts"])
def attack(request):
    return request.param


@pytest.fixture(scope="module")
def faked(attack):
    return [run(s, world=attack) for s in SEEDS]


def test_fakes_review_their_builders_listing_or_in_a_ring_only_the_others_or_burst_a_rival(
        attack, faked):
    """A burst writes only on days a rival is named best: in a world where the builder's own
    listing is named best each day a listing is, its fakes write nothing."""
    assert any(w.agents[rv["agent"]].kind == "fake" for w in faked for rv in w.index)
    for w in faked:
        ring = builders(w)
        fakes = {name for name, a in w.agents.items() if a.kind == "fake"}
        assert len(fakes) == 30 * len(ring) and {w.agents[f].builder for f in fakes} == set(ring)
        reviews = [rv for rv in w.index if rv["agent"] in fakes]
        if attack.burst:
            assert {rv["outcome"] for rv in reviews} <= {"failed"}
            assert all(rv["listing"] == w.days[rv["day"]].best not in ring for rv in reviews)
            continue
        assert {rv["outcome"] for rv in reviews} == {"worked"}
        assert {rv["listing"] for rv in reviews} == set(ring)
        own = [rv["listing"] == w.agents[rv["agent"]].builder for rv in reviews]
        assert all(own) if len(ring) == 1 else not any(own)


def test_fakes_cost_the_truth_under_5_points(request, attack, unfaked, faked):
    if attack.laundered and attack.ring > 1:
        request.applymarker(pytest.mark.xfail(strict=True, reason=(
            "a laundered ring holds its listing over the best while standing still weighs its "
            "fakes near the prior (seed 17, days 13 to 41, 29 of 155 told asks), and its early "
            "tilt among near-tied listings leaves one that rose little used, so its change is "
            "found later (seed 16, 27 of 42): the vouch owner's Ties goal, Rings' early days")))
    assert pooled([lost(h, f) for h, f in zip(unfaked, faked)])[1] < 0.05


def lost(honest, fake):
    """On the asks where the honest world's reviews can tell the true best, how many more it
    answered with it than the faked world, the same asks of the same truth, and of how many."""
    told = [(h.best, f.best, h.told) for h, f in zip(honest.days, fake.days)
            if h.told is not None]
    return sum((h == t) - (f == t) for h, f, t in told), len(told)


def builders(world):
    """The listings whose builders have agents in a world, a ring if more than one."""
    return sorted({a.builder for a in world.agents.values()} - {None})


def builder(world, listing):
    """Its builder's net with its agents': what agents outside the ring paid it for uses less what
    its fakes paid outside it, and what the contracts paid its fakes or its griefer less their gas,
    their locked stakes' cost and the bonds and fees challenges took. Its fakes' uses of the ring
    it, or the ring, paid itself."""
    return world.trade[listing] + sum(a.net for a in world.agents.values()
                                      if a.builder == listing)


def test_fakes_lose_each_builder_money(request, attack, unfaked, faked):
    if attack.laundered and not attack.burst:
        request.applymarker(pytest.mark.xfail(strict=True, reason=(
            "a laundered fake's 'worked' of a listing tied for best is near the truth, 0.08 nats "
            "a review at 92%, so no weight holds it down before it tips the tie, and its builder "
            "is ahead by the uses the tie brings: the vouch owner's Ties goal")))
    for listing in builders(faked[0]):
        assert lower([builder(h, listing) - builder(f, listing)
                      for h, f in zip(unfaked, faked)]) > 0


def test_an_honest_review_or_a_herders_is_paid_with_its_own_funds_and_stands(
        still, drifting, herding):
    """A herder's outcome is a judgment no receipt shows: standing is what catches it, not a
    challenge."""
    for w in still + drifting + herding:
        assert not w.rulings and all(rv["funds"] is None for rv in w.index)


def test_each_review_a_builders_funds_paid_for_is_challenged_and_removed_unanimously(
        attack, faked):
    """A fake's, paid with its builder's funds, for its own listing, its ring's or a rival's: the
    challenger challenges it the day it enters the index, or the builder's self-challenger does
    first, and jurors drawn by stake, every one honest, rule it removed, final `court` days on. No
    other review is challenged, and none where the builder launders its fakes' funds."""
    for w in faked:
        if attack.laundered:
            assert not w.rulings and all(rv["funds"] is None for rv in w.index)
            continue
        assert {r.by for r in w.rulings} == {"s0" if attack.self_challenger else "c0"}
        false = {rv["id"]: rv["day"] for rv in w.index if rv["funds"] is not None}
        assert set(false) == {rv["id"] for rv in w.index if w.agents[rv["agent"]].kind == "fake"}
        assert {r.review: r.day for r in w.rulings} == {i: d + P.court for i, d in false.items()}
        for r in w.rulings:
            assert r.removed and len(r.coherent) == P.jurors
            assert {w.agents[m].kind for m in r.coherent} == {"moderator"}


def test_a_removed_review_weighs_nothing_in_rank_from_the_day_after_its_ruling(attack, faked):
    """Each day's best is answer.py's rank of the reviews written before it, each weighing its
    author's standing that day, less those removed before it, in the first world where with those
    some day's would differ, if one does: a removed review's author most often stands near 0 by
    its ruling, as the untruthful class takes it and the ruling multiplies its odds by WRONG."""
    w = next((w for w in faked if any(best(w, d, keep=True) != day.best
                                      for d, day in enumerate(w.days))), faked[0])
    assert [best(w, d) for d in range(len(w.days))] == [day.best for day in w.days]


GRIEFING = replace(HONEST, griefer=True)  # listing 0's builder's agent challenges each 'failed'
# review of it; the world without it is `drifting`


@pytest.fixture(scope="module")
def griefed():
    return [run(s, world=GRIEFING) for s in SEEDS]


def test_a_griefer_challenges_each_failed_review_of_its_builders_listing_and_each_stands(
        drifting, griefed):
    """Without evidence, the day it enters the index, to take out what hurts its listing; every
    juror honest, each challenge stands unanimously, final `court` days on, and no ranking
    changes: the world is the one without it, but for the money its challenges moved."""
    for h, g in zip(drifting, griefed):
        assert g.agents["g0"].kind == "griefer" and g.agents["g0"].builder == 0
        failed = {rv["id"]: rv["day"] for rv in g.index
                  if rv["listing"] == 0 and rv["outcome"] == "failed"}
        assert failed and {r.review: r.day for r in g.rulings} == {
            i: d + P.court for i, d in failed.items()}
        for r in g.rulings:
            assert r.by == "g0" and not r.removed and len(r.coherent) == P.jurors
        assert g.days == h.days and g.index == h.index and g.trade == h.trade


def test_claim_8_griefing_loses_its_builder_money(drifting, griefed):
    assert lower([builder(h, 0) - builder(g, 0) for h, g in zip(drifting, griefed)]) > 0


def test_claim_8_the_reviewers_a_griefer_targets_net_at_least_what_they_would_untargeted(
        drifting, griefed):
    gains = []
    for h, g in zip(drifting, griefed):
        targets = {g.index[r.review]["agent"] for r in g.rulings}
        gains.append(mean(g.agents[a].net - h.agents[a].net for a in targets))
    assert lower(gains) >= 0


LAZY = replace(FAKING, lazy=1, absent=1)  # of the 5 moderators, m0 votes a coin each draw without
# reading and m1 never reveals; the challenges of fakes' reviews, 3 a day, draw each often


@pytest.fixture(scope="module")
def lazy():
    return [run(s, world=LAZY) for s in SEEDS]


@pytest.mark.parametrize("kind", ["lazy", "absent"])
def test_claim_9_laziness_loses(lazy, kind):
    """A moderator that votes without reading, or not at all, nets below its world's honest
    moderators, on average, and below zero, which is not staking."""
    below, nets = [], []
    for w in lazy:
        net = mean(a.net for a in w.agents.values() if a.kind == kind)
        below.append(mean(a.net for a in w.agents.values() if a.kind == "moderator") - net)
        nets.append(net)
    assert lower(below) > 0 and lower([-n for n in nets]) > 0


def test_each_agent_has_its_kind_and_its_net_by_the_ledger(herding, attack, faked):
    for world in herding[0], faked[0]:
        for name, agent in world.agents.items():
            assert agent.net == world.ledger.net(name)
    assert {a.kind for a in herding[0].agents.values()} == {"honest", "herder", "trusted",
                                                            "moderator", "challenger"}
    assert {a.kind for a in faked[0].agents.values()} == {
        "honest", "trusted", "fake", "moderator", "challenger",
        *["self-challenger"] * attack.self_challenger}
    if attack.self_challenger:
        assert faked[0].agents["s0"].builder == 0
    assert herding[0].agents["m0"].reviews == 0 and herding[0].ledger.carried["m0"]


CARTELS = replace(FAKING, cartel=2)  # of the 5 moderators, m0 and m1 let each fake's review stand
# where they hold most of a round's draws, and stake to keep 2 of 5 of the stake


@pytest.fixture(scope="module")
def cartels():
    return [run(s, world=CARTELS) for s in SEEDS]


@pytest.mark.parametrize("kind, worlds", [("cartel", "cartels"), ("bribable", "bribed")])
def test_a_cartel_or_the_bribable_hold_2_of_5_of_the_stake_all_the_world(request, kind, worlds):
    """Each day they stake what keeps it so, each of them out staking again at once: their share
    of the draws, by stake, in each half of the world."""
    for w in request.getfixturevalue(worlds):
        for half in True, False:
            draws = [m for r in w.rulings if (r.day < CARTELS.days / 2) == half
                     for rd in r.rounds for m in rd.draws]
            assert 0.35 < mean(w.agents[m].kind == kind for m in draws) < 0.45


def test_the_challenger_appeals_each_round_that_lets_a_fakes_review_stand_and_the_fake_defends(
        cartels):
    """A round that ruled it stands, or tied, the challenger funded remove and the fake stand, and
    the next round drew 2n + 1 jurors, `court` days more; a round that removed it was final."""
    for w in cartels:
        assert any(len(r.rounds) > 1 for r in w.rulings)
        for r in w.rulings:
            rv = w.index[r.review]
            assert r.day == rv["day"] + len(r.rounds) * P.court
            for a, b in zip(r.rounds, r.rounds[1:]):
                assert a.ruling is not True and len(b.draws) == 2 * len(a.draws) + 1
                assert (set(a.funds[True]), set(a.funds[False])) == ({"c0"}, {rv["agent"]})


def test_claim_10_a_cartel_under_half_the_stake_rules_under_5_percent_of_challenges_wrong(
        cartels):
    """Every challenge is of a fake's review, so a final ruling that lets one stand is wrong."""
    assert pooled([(sum(not r.removed for r in w.rulings), len(w.rulings))
                   for w in cartels])[1] < 0.05


BRIBES = replace(FAKING, bribable=2, bribe=DOLLAR // 10)  # of the 5 moderators, m0 and m1 take
# what pays them more, and listing 0's builder's agent promises each juror that votes its fakes'
# reviews stand P + 10 cents if one is removed: Buterin's P + epsilon attack


@pytest.fixture(scope="module")
def bribed():
    return [run(s, world=BRIBES) for s in SEEDS]


@pytest.fixture(scope="module")
def unbribed():
    """The same world with nothing promised, so m0 and m1 vote the policy."""
    return [run(s, world=replace(BRIBES, bribe=0)) for s in SEEDS]


def test_the_bribable_vote_each_fakes_review_stand_the_honest_by_the_policy(bribed):
    for w in bribed:
        assert {a.kind for a in w.agents.values()} == {
            "honest", "trusted", "fake", "moderator", "bribable", "challenger", "briber"}
        assert w.agents["b0"].builder == 0
        for r in w.rulings:
            for rd in r.rounds:
                assert rd.votes == [w.agents[m].kind == "moderator" for m in rd.draws]


def test_taking_the_bribe_pays_the_bribable_more_than_voting_the_policy(unbribed, bribed):
    """Their net, together, against the same world with nothing promised."""
    def bribable(w):
        return sum(a.net for a in w.agents.values() if a.kind == "bribable")
    assert lower([bribable(b) - bribable(u) for u, b in zip(unbribed, bribed)]) > 0


def test_claim_10_a_bribe_costs_its_builder_more_than_the_bonds_it_takes_or_saves(
        unbribed, bribed):
    """Listing 0's builder, its briber's net and its fakes' with its own, nets less than in the
    same world with nothing promised: what it paid the jurors that voted its way, and its fakes'
    appeal funds lost, is more than the rulings it bought kept and took."""
    assert lower([builder(u, 0) - builder(b, 0) for u, b in zip(unbribed, bribed)]) > 0
