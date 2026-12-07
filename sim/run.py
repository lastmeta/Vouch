"""One world by its seed: a hidden truth that drifts, agents as scripts with no model, each day's
asks answered by answer.py's own rank of the reviews in the index, the money moved by the ledger,
checked at every step, each review scored by standing.py, and what the reviews can tell by the
Bayes observer. The index takes each day's writes at its end, as its daily root.

The kinds of agent: an honest one writes what its use showed; a herder makes the use too, but
writes the outcome the consensus finds likeliest; a moderator stakes for the pool."""
import random
from collections import Counter, namedtuple

from vouch.answer import OUTCOME, rank
from vouch.standing import Standings, chance, prior

from sim.ledger import Ledger
from sim.observe import Observer
from sim.params import Params, World

Day = namedtuple("Day", "best rates told")  # the listing named best or None, the true rates, and
# the true best where the reviews can tell it, else None
Agent = namedtuple("Agent", "kind reviews net standing")
Run = namedtuple("Run", "days ledger agents")


def run(seed, params=Params(), world=World()):
    """The world's days, then `live` days more with no asks, so every window closes."""
    r = random.Random(seed)
    rates = [r.uniform(*world.rates) for _ in range(world.listings)]
    changes = {}
    for i in range(world.listings):
        if r.random() < world.drift:
            changes.setdefault(r.randrange(world.days), []).append((i, r.uniform(*world.rates)))
    kinds = {f"a{i}": "herder" if i < world.herders * world.agents else "honest"
             for i in range(world.agents)}
    ledger, index, days, observer = Ledger(params), [], [], Observer(world)
    standings, outcomes = Standings(), Counter()
    for m in range(world.moderators):
        kinds[f"m{m}"] = "moderator"
        ledger.moderate(f"m{m}")
    for d in range(world.days):
        for i, rate in changes.get(d, ()):
            rates[i] = rate
        ranked = rank(index)
        best = ranked[0][1] if ranked and ranked[0][0] > 0 else None
        days.append(Day(best, list(rates), observer.told(rates)))
        counts = {listing: Counter(rv["outcome"] for rv in rs) for _, listing, rs in ranked}
        own = {(rv["listing"], rv["agent"]): rv["outcome"] for _, _, rs in ranked for rv in rs}
        shares = prior(outcomes)
        written = []
        for _ in range(world.asks):
            agent = f"a{r.randrange(world.agents)}"
            if best is not None:
                ledger.ask(agent)
            used = best if best is not None and r.random() >= world.explore \
                else r.randrange(world.listings)
            outcome = "worked" if r.random() < rates[used] else "failed"
            consensus = counts.get(used, Counter())
            if kinds[agent] == "herder":
                outcome = max(OUTCOME, key=lambda o: chance(consensus, shares, o))
            if r.random() < world.review:
                review = len(index) + len(written)
                ledger.bond(review, agent, d)
                written.append({"id": review, "at": review, "listing": used, "agent": agent,
                                "outcome": outcome, "day": d})
                standings.write(written[-1], consensus, own.get((used, agent)), shares)
        ledger.root(d, [rv["id"] for _, _, rs in ranked for rv in rs])
        ledger.check()
        standings.day()
        index += written
        outcomes.update(rv["outcome"] for rv in written)
        observer.day([(sum(rv["outcome"] == "worked" for rv in written if rv["listing"] == i),
                       sum(rv["listing"] == i for rv in written)) for i in range(world.listings)])
    for d in range(world.days, world.days + params.live):
        ledger.root(d, [])
        ledger.check()
    reviews = Counter(rv["agent"] for rv in index)
    agents = {a: Agent(kind, reviews[a], ledger.net(a), standings.of(a))
              for a, kind in kinds.items()}
    return Run(days, ledger, agents)
