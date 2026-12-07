"""Standing (ECONOMICS.md, "Weight and standing"): the chance an agent reports as Vouch's trusted
agents do. Raters fall into Dawid and Skene's classes, learned by EM once a day, the items each
listing's rate: a truthful agent's outcomes of a listing come at the rate the trusted agents' uses
of it and the truthful's reviews show, the trusted the gold no attacker writes, as crowdsourcing
judges a worker by gold questions; an untruthful one's at a rate of the listing the untruthful
share. Each class's rate for an agent is learned from the others' reviews, never its own. A
trusted agent stands at 1, its reviews in the truthful class's evidence whole."""
import math
from collections import Counter

from vouch.answer import OUTCOME

PRIOR_COUNT = 2  # reviews' worth of the whole index's outcome shares a rate starts from
TRUTHFUL = 0.5  # an agent's chance of being truthful before its reviews
ROUNDS = 3  # EM's rounds a day, each from the last
WRONG = 0.05  # the chance a ruling removes a truthful review: claim 10's bar
ANCHOR = 2  # the untrusted agents' reviews in the truthful class's evidence of a listing, at
# most this many times its trusted uses: what the trusted hold of it, as EigenTrust's pre-trusted
# peers hold a share of all trust, so a crowd of fakes cannot take the class where trust is thin


def prior(outcomes, count=PRIOR_COUNT):
    """A rate's Dirichlet prior, each outcome's pseudo-count: `count` reviews' worth of these
    outcomes' shares, each smoothed by Laplace's add-one, so no outcome starts impossible and alike
    with none."""
    seen = Counter(outcomes)
    n = sum(seen.values())
    return {o: count * (seen[o] + 1) / (n + len(OUTCOME)) for o in OUTCOME}


def chance(counts, prior, outcome):
    """The chance of a use's outcome at the rate these counts gave: Dirichlet's predictive."""
    return (counts[outcome] + prior[outcome]) / (sum(counts.values()) + sum(prior.values()))


def marginal(counts, alpha):
    """The log chance of a sequence of outcomes with these counts, at a rate drawn from the
    Dirichlet `alpha`: the Dirichlet-multinomial's."""
    a = sum(alpha.values())
    return (math.lgamma(a) - math.lgamma(a + sum(counts.values()))
            + sum(math.lgamma(alpha[o] + counts[o]) - math.lgamma(alpha[o]) for o in OUTCOME))


def predictive(counts, given, alpha):
    """The log chance of a sequence of outcomes with these counts at the rate that gave `given`,
    a class's evidence: Dirichlet's posterior predictive. Counts may be fractions."""
    both = {o: counts[o] + given[o] for o in OUTCOME}
    return marginal(both, alpha) - marginal(given, alpha)


class Standings:
    """Each agent's standing as reviews come in, learned at each day's end by EM over every
    untrusted agent, from the day before's: each listing's evidence for each class, every
    untrusted agent's reviews weighing its chance of being in it, the trusted agents' whole in the
    truthful class's; then each agent's chance of being truthful, from its outcomes' chance at
    each class's rate given the others' evidence. A ruling that removes a review multiplies its
    agent's odds by WRONG."""
    def __init__(self, trusted=frozenset()):
        self.trusted = trusted
        self.gold = {}  # each listing's trusted outcomes
        self.mine = {}  # each untrusted agent's outcomes of each listing
        self.shares = {}  # each listing's prior, as the index stood at its newest review
        self.removed = Counter()  # each agent's reviews a ruling removed
        self.standing = {}  # each untrusted agent's, as of the last day's end

    def write(self, review, shares):
        """A review, with the prior's pseudo-counts as the index last stood (`shares`)."""
        listing, agent = review["listing"], review["agent"]
        self.shares[listing] = shares
        if agent in self.trusted:
            self.gold.setdefault(listing, Counter())[review["outcome"]] += 1
        else:
            of = self.mine.setdefault(agent, {})
            of.setdefault(listing, Counter())[review["outcome"]] += 1

    def remove(self, review):
        """A review a ruling removed."""
        if review["agent"] not in self.trusted:
            self.removed[review["agent"]] += 1

    def day(self):
        """The day's EM, from the last day's standings."""
        tau = {a: self.standing.get(a, TRUTHFUL) for a in self.mine}
        prior = math.log(TRUTHFUL / (1 - TRUTHFUL))
        for _ in range(ROUNDS):
            true, false = {}, {}
            for agent, of in self.mine.items():
                for listing, counts in of.items():
                    t = true.setdefault(listing, dict.fromkeys(OUTCOME, 0.0))
                    f = false.setdefault(listing, dict.fromkeys(OUTCOME, 0.0))
                    for o, k in counts.items():
                        t[o] += tau[agent] * k
                        f[o] += (1 - tau[agent]) * k
            new = {}
            for agent, of in self.mine.items():
                odds = prior + self.removed[agent] * math.log(WRONG)
                for listing, counts in of.items():
                    gold, shares = self.gold.get(listing, Counter()), self.shares[listing]
                    t = {o: max(0.0, v - tau[agent] * counts[o]) for o, v in true[listing].items()}
                    scale = min(1.0, ANCHOR * sum(gold.values()) / (sum(t.values()) or 1))
                    t = {o: gold[o] + scale * v for o, v in t.items()}
                    f = {o: max(0.0, v - (1 - tau[agent]) * counts[o])
                         for o, v in false[listing].items()}
                    odds += predictive(counts, t, shares) - predictive(counts, f, shares)
                new[agent] = 1 / (1 + math.exp(-odds)) if odds > -700 else 0.0
            tau = new
        self.standing = tau

    def of(self, agent):
        if agent in self.trusted:
            return 1.0
        return self.standing.get(agent, TRUTHFUL)
