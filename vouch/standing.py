"""Standing (ECONOMICS.md, "Weight and standing"): how much an agent's reviews improved Vouch's
prediction of later uses. A review scores the log score's gain over the consensus on the uses that
follow it, in units of one review's share of the consensus; an agent's standing is Satori's
Bayesian posterior over its reviews' scores (central src/scripts/skills.py, its two functions
ported as is, names, defaults, smoothing and floors), as a weight: the posterior chance its mean
score is above zero. A review is scored on trusted agents' uses alone, Vouch's own, whose
standing is 1 (ECONOMICS.md, "Trusted agents")."""
import math
from collections import Counter
from dataclasses import dataclass, replace
from statistics import variance

from vouch.answer import OUTCOME

PEERS = 5  # the uses of a listing written after a review's day, by trusted agents, it is scored on
PRIOR_COUNT = 2  # reviews' worth of the whole index's outcome shares the consensus starts from


def prior(outcomes, count=PRIOR_COUNT):
    """The consensus's Dirichlet prior, each outcome's pseudo-count: `count` reviews' worth of
    these outcomes' shares, each smoothed by Laplace's add-one, so no outcome starts impossible
    and alike with none."""
    seen = Counter(outcomes)
    n = sum(seen.values())
    return {o: count * (seen[o] + 1) / (n + len(OUTCOME)) for o in OUTCOME}


def chance(counts, prior, outcome):
    """The consensus's chance of a use's outcome, from its reviews' counts and the prior's:
    Dirichlet's predictive."""
    return (counts[outcome] + prior[outcome]) / (sum(counts.values()) + sum(prior.values()))


def gain(without, with_, peers, prior):
    """A review's score: the mean, over its peers' outcomes, of the log of the chance the consensus
    with it gave each, less the log of the chance the consensus without it gave it. The
    logarithmic scoring rule's gain, as a market scoring rule pays a trader who moves the price."""
    return sum(math.log(chance(with_, prior, o) / chance(without, prior, o))
               for o in peers) / len(peers)


def score(without, with_, peers, prior):
    """A review's score: its gain times the count of the consensus without it, its reviews and the
    prior's pseudo-counts, so each score has about the same spread whatever that count, as
    Satori's one variance for every score assumes; the gain alone is a hundred times noisier on a
    listing of a few reviews than on one of a hundred. As the count grows it nears the Peer Truth
    Serum's: for each peer, 1 over the consensus's chance of the review's outcome if the peer's
    matches, less 1."""
    return gain(without, with_, peers, prior) * (sum(without.values()) + sum(prior.values()))


@dataclass(frozen=True)
class BayesianScorerConfig:
    """Satori's hyperparameters, at its defaults: the variance of agents' true mean scores and of a
    score around its agent's, learned from the scores by empirical Bayes."""
    prior_var: float = 1.0
    obs_var: float = 1.0
    min_forecasters_for_update: int = 3
    min_prior_var: float = 0.01
    min_obs_var: float = 0.01
    hyperparam_learning_rate: float = 0.05


def compute_bayesian_posterior(skill_sum, n_obs, config):
    """An agent's mean score's posterior mean and standard deviation, from its scores' sum and
    count."""
    if n_obs == 0:
        return 0.0, math.sqrt(config.prior_var)
    post_var = 1.0 / (1.0 / config.prior_var + n_obs / config.obs_var)
    return skill_sum / config.obs_var * post_var, math.sqrt(post_var)


def estimate_hyperparameters(agents, config):
    """Empirical Bayes over each agent's (skill_sum, skill_sum_sq, n_obs): the scores' variance
    pooled within agents, the prior's between their means less the sampling variance, each floored
    and blended in at the learning rate; nothing learned till enough agents have two scores."""
    valid = [(s, sq, n) for s, sq, n in agents if n >= 2]
    if len(valid) < config.min_forecasters_for_update:
        return config
    obs_var = max(sum(sq - s * s / n for s, sq, n in valid) / sum(n - 1 for *_, n in valid),
                  config.min_obs_var)
    prior_var = max(variance([s / n for s, _, n in valid])
                    - sum(obs_var / n for *_, n in valid) / len(valid), config.min_prior_var)
    lr = config.hyperparam_learning_rate
    return replace(config, prior_var=lr * prior_var + (1 - lr) * config.prior_var,
                   obs_var=lr * obs_var + (1 - lr) * config.obs_var)


def standing(skill_sum, n_obs, config):
    """An agent's standing, a weight: Phi(mean / sd) of its posterior, the chance its mean score is
    above zero. A new agent's is a half; it is the same in any units."""
    mean, sd = compute_bayesian_posterior(skill_sum, n_obs, config)
    return 0.5 * (1 + math.erf(mean / sd / math.sqrt(2)))


class Standings:
    """Each agent's standing as reviews come in: a review waits till the next PEERS reviews of its
    listing by trusted agents, written on later days, are in, then scores, as the prediction with
    it is first in the index at its day's root; the hyperparameters are learned from the scores
    once a day, as Satori learns them. A trusted agent stands at 1, its reviews the labels the
    others' are scored on, never scored themselves. A review a challenge removes scores as if
    every later use had contradicted it, and from then on is no waiting review's peer."""
    def __init__(self, trusted=frozenset(), config=BayesianScorerConfig()):
        self.trusted = trusted
        self.config = config
        self.waiting = {}  # each listing's reviews not yet scored: each with its consensus, the
        # score it would have were every later use the outcome it did worst on, and its peers
        self.scored = {}  # each scored review's id: its score and that worst score
        self.skills = {}  # each agent's scores: their sum, their squares' sum, their count

    def write(self, review, counts, own, shares):
        """A review, with its consensus as the index last stood: its listing's counted reviews'
        outcomes (`counts`), the outcome of its agent's own counted one or None (`own`), which it
        takes the place of, and the prior's pseudo-counts (`shares`). A trusted agent's is a peer
        of each waiting review of its listing written on an earlier day; any other waits."""
        waiting = self.waiting.setdefault(review["listing"], [])
        if review["agent"] in self.trusted:
            for w in waiting:
                if w[0]["day"] < review["day"]:
                    w[-1].append(review)
            for r, without, with_, shares_then, worst, peers in waiting:
                if len(peers) == PEERS:
                    x = score(without, with_, [p["outcome"] for p in peers], shares_then)
                    self._add(r["agent"], x, x * x, 1)
                    self.scored[r["id"]] = x, worst
            waiting[:] = [w for w in waiting if len(w[-1]) < PEERS]
            return
        with_ = Counter(counts)
        if own is not None:
            with_[own] -= 1
        with_[review["outcome"]] += 1
        worst = min(score(counts, with_, [o], shares) for o in OUTCOME)
        waiting.append((review, counts, with_, shares, worst, []))

    def remove(self, review):
        """A review a challenge removed: its score, waiting or not, becomes its worst, and it
        leaves the peers of every review still waiting."""
        waiting = self.waiting.get(review["listing"], [])
        if review["id"] in self.scored:
            x, worst = self.scored[review["id"]]
            self._add(review["agent"], worst - x, worst * worst - x * x, 0)
        elif review["agent"] not in self.trusted:
            worst = next(w for r, *_, w, _ in waiting if r["id"] == review["id"])
            self._add(review["agent"], worst, worst * worst, 1)
        waiting[:] = [w for w in waiting if w[0]["id"] != review["id"]]
        for w in waiting:
            w[-1][:] = [p for p in w[-1] if p["id"] != review["id"]]

    def _add(self, agent, x, sq, n):
        """Add to an agent's scores' sum, their squares' sum and their count."""
        s, s2, count = self.skills.get(agent, (0.0, 0.0, 0))
        self.skills[agent] = s + x, s2 + sq, count + n

    def day(self):
        """The day's learning of the hyperparameters from every agent's scores so far."""
        self.config = estimate_hyperparameters(list(self.skills.values()), self.config)

    def of(self, agent):
        if agent in self.trusted:
            return 1.0
        s, _, n = self.skills.get(agent, (0.0, 0.0, 0))
        return standing(s, n, self.config)
