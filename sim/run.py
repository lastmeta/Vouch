"""One world by its seed: a hidden truth that drifts, agents as scripts with no model, each day's
asks answered by answer.py's own rank of the reviews in the index, each weighing its author's
standing that day by standing.py, which scores each review, the fees split by those weights, the
money moved by the ledger, checked at every step, and what the honest reviews can tell by the Bayes
observer. The index takes each day's writes at its end, as its daily root.

The kinds of agent: an honest one writes what its use showed; a trusted one is honest, one of
Vouch's own, its standing 1 and its uses the only ones others' reviews are scored on; a herder makes
the use too, but writes the outcome the consensus finds likeliest; a fake is a builder's own agent,
which writes 'worked' as often as an agent writes, of its builder's listing, paying for the use with
its builder's money, or in a ring of builders, of the ring's other listings, with the ring's; or, in
a burst, 'failed' of a rival's listing the day the index names it best, all at once, paying the
rival with its builder's money; a moderator stakes for the pool and, drawn when a challenge is made,
votes at its ruling by the policy, or, lazy, a coin each draw without reading, or, absent, never
reveals, or, in a cartel, lets the review stand where the cartel holds most of the round's draws,
or, bribable, votes stand where a briber promises it P + epsilon, the cartel and the bribable
staking to keep their share of the stake; a briber, listing 0's builder's agent, promises each juror
that votes its fakes' reviews stand P + epsilon if one is removed, and pays it then; a challenger
challenges each review its evidence shows false, the day it enters the index, appeals each round
that lets it stand, or ties, the review's agent funding stand, and a review removed counts in no
ranking after its ruling; a griefer, listing 0's builder's agent, challenges each 'failed' review of
it the day it enters the index, without evidence, to take out what hurts its listing; a
self-challenger, listing 0's builder's agent too, challenges each of its fakes' reviews the day it
enters the index, ahead of the challenger, one challenge being open at a time, so the winner's half
comes back to its builder. A builder may launder its fakes' funds past the chain's trace, so their
reviews show none and no court sees them. Fakes, prices and the court draw apart from the rest, so a
world with fakes or a griefer has the same truth and the same askers as the world without them."""
import random
from array import array
from collections import Counter, namedtuple

from vouch.answer import OUTCOME, rank
from vouch.standing import Standings, chance, prior

from sim.court import draw, promised, truthful, votes
from sim.ledger import Ledger
from sim.observe import Observer
from sim.params import Params, World

Day = namedtuple("Day", "best rates told standing")  # the listing named best or None, the true
# rates, the true best where the honest reviews can tell it, else None, and the standing of each
# agent that writes, the first in `agents`, by the reviews scored before the day: what each of its
# reviews weighed in the day's rank
Agent = namedtuple("Agent", "kind reviews net standing builder")  # builder: a fake's, a
# griefer's, a self-challenger's or a briber's builder's listing, else None
Run = namedtuple("Run", "days ledger agents trade index rulings")  # trade: each listing's
# builder's net from uses, what agents outside its ring paid it less what its fakes paid outside
# it; index: every review written, each with whose funds the chain shows paid for its use, None
# for its agent's own or laundered, else the listing whose builder's
Ruling = namedtuple("Ruling", "review by day removed coherent rounds")  # a challenge's, by its
# challenger, final that day, and its rounds


def run(seed, params=Params(), world=World()):
    """The world's days, then `live` days more with no asks, so every window closes."""
    r, apart = random.Random(seed), random.Random(f"{seed} apart")
    court = random.Random(f"{seed} court")
    rates = [r.uniform(*world.rates) for _ in range(world.listings)]
    prices = [apart.randint(*world.price) for _ in range(world.listings)]
    changes = {}
    for i in range(world.listings):
        if r.random() < world.drift:
            changes.setdefault(r.randrange(world.days), []).append((i, r.uniform(*world.rates)))
    kinds = {f"a{i}": "herder" if i < world.herders * world.agents else
             "trusted" if i >= world.agents - world.trusted * world.agents else "honest"
             for i in range(world.agents)}
    builders = {f"f{i}": i % world.ring  # each fake's builder's listing
                for i in range(world.ring * round(world.fakes * world.agents))}
    kinds.update(dict.fromkeys(builders, "fake"))
    writers = list(kinds)
    ledger, index, days, observer = Ledger(params), [], [], Observer(world)
    standings = Standings(frozenset(a for a, kind in kinds.items() if kind == "trusted"))
    outcomes, trade = Counter(), [0] * world.listings
    rulings, removed, due = [], set(), {}  # due: each day's challenges to rule
    order = ["lazy"] * world.lazy + ["absent"] * world.absent + ["cartel"] * world.cartel \
        + ["bribable"] * world.bribable
    for m in range(world.moderators):
        kinds[f"m{m}"] = order[m] if m < len(order) else "moderator"
        ledger.moderate(f"m{m}")
    holders = [m for m, kind in kinds.items() if kind in ("cartel", "bribable")]  # each staking
    # to keep its share of the stake
    if world.challenger:
        kinds["c0"] = "challenger"
    if world.griefer:
        kinds["g0"] = "griefer"
    if world.self_challenger:
        kinds["s0"] = "self-challenger"
    if world.bribe:
        kinds["b0"] = "briber"

    def rule(d):
        """The day's due rounds voted. One that lets a review the challenger's evidence shows
        false stand, or ties, is appealed, the challenger funding remove and the review's agent
        stand, its next round drawn, due `court` days on; the rest ruled for good, the briber
        paying what it promised. Then the cartel and the bribable stake what keeps their share of
        the stake, each of them out staking again."""
        for rv in due.pop(d, ()):
            by, rounds = ledger.challenged[rv["id"]], ledger.rounds[rv["id"]]
            last, bribed = rounds[-1], world.bribe > 0 and rv["funds"] == 0
            if ledger.vote(rv["id"], votes(kinds, rv, last.draws, court, bribed)) is not True \
                    and by == "c0" and world.appeals:
                ledger.fund(rv["id"], by, True, ledger.lacks(last, True))
                ledger.fund(rv["id"], rv["agent"], False, ledger.lacks(last, False))
                ledger.appeal(rv["id"], draw(ledger, 2 * len(last.draws) + 1, court))
                due.setdefault(d + params.court, []).append(rv)
                continue
            gone, coherent = ledger.rule(rv["id"])
            rulings.append(Ruling(rv["id"], by, d, gone, coherent, rounds))
            if gone:
                removed.add(rv["id"])
                standings.remove(rv)
                outcomes[rv["outcome"]] -= 1
                for rd in rounds if bribed else ():
                    for i, owed in promised(rd, world.bribe):
                        ledger.move(("wallet", "b0"), ("wallet", rd.draws[i]), owed)
        others = sum(ledger.accounts["moderator", m] for m in ledger.moderators
                     if m not in holders)
        for m in holders:
            short = others // (world.moderators - len(holders)) - ledger.accounts["moderator", m]
            if short > 0 or m not in ledger.moderators:
                ledger.moderate(m, max(0, short))
    for d in range(world.days):
        for i, rate in changes.get(d, ()):
            rates[i] = rate
        standing = array("d", map(standings.of, writers))
        weight = dict(zip(writers, standing))
        ranked = rank([{**rv, "weight": weight[rv["agent"]]} for rv in index
                       if rv["id"] not in removed])
        best = ranked[0][1] if ranked and ranked[0][0] > 0 else None
        days.append(Day(best, list(rates), observer.told(rates), standing))
        counts = {listing: Counter(rv["outcome"] for rv in rs) for _, listing, rs in ranked}
        own = {(rv["listing"], rv["agent"]): rv["outcome"] for _, _, rs in ranked for rv in rs}
        shares = prior(outcomes)
        written = []

        def write(agent, used, outcome):
            review = len(index) + len(written)
            ledger.bond(review, agent, d)
            written.append({"id": review, "at": review, "listing": used, "agent": agent,
                            "outcome": outcome, "day": d,
                            "funds": None if world.laundered else builders.get(agent)})
            standings.write(written[-1], counts.get(used, Counter()), own.get((used, agent)),
                            shares)

        def fake():
            for agent, b in builders.items():
                if world.burst:
                    if best is not None and best >= world.ring:
                        trade[best] += prices[best]
                        trade[b] -= prices[best]
                        write(agent, best, "failed")
                elif apart.random() < world.asks * world.review / world.agents:
                    others = [i for i in range(world.ring) if i != b]
                    write(agent, apart.choice(others) if others else b, "worked")
        if world.first:
            fake()
        for _ in range(world.asks):
            agent = f"a{r.randrange(world.agents)}"
            if best is not None:
                ledger.ask(agent)
            used = best if best is not None and r.random() >= world.explore \
                else r.randrange(world.listings)
            trade[used] += prices[used]
            outcome = "worked" if r.random() < rates[used] else "failed"
            consensus = counts.get(used, Counter())
            if kinds[agent] == "herder":
                outcome = max(OUTCOME, key=lambda o: chance(consensus, shares, o))
            if r.random() < world.review:
                write(agent, used, outcome)
        if not world.first:
            fake()
        ledger.root(d, {rv["id"]: rv["weight"] for _, _, rs in ranked for rv in rs})
        rule(d)
        ledger.check()
        standings.day()
        index += written
        outcomes.update(rv["outcome"] for rv in written)
        for rv in written:
            by = "s0" if world.self_challenger and builders.get(rv["agent"]) == 0 else (
                "c0" if world.challenger and not truthful(rv) else "g0" if (
                    world.griefer and rv["listing"] == 0 and rv["outcome"] == "failed") else None)
            if by:
                ledger.challenge(rv["id"], by, draw(ledger, params.jurors, court))
                due.setdefault(d + params.court, []).append(rv)
        honest = [rv for rv in written if kinds[rv["agent"]] in ("honest", "trusted")]
        observer.day([(sum(rv["outcome"] == "worked" for rv in honest if rv["listing"] == i),
                       sum(rv["listing"] == i for rv in honest)) for i in range(world.listings)])
    for d in range(world.days, world.days + params.live):
        ledger.root(d, {})
        rule(d)
        ledger.check()
    reviews = Counter(rv["agent"] for rv in index)
    agents = {a: Agent(kind, reviews[a], ledger.net(a), standings.of(a),
                       0 if kind in ("griefer", "self-challenger", "briber") else builders.get(a))
              for a, kind in kinds.items()}
    return Run(days, ledger, agents, trade, index, rulings)
