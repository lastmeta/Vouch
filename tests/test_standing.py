"""ECONOMICS.md's standing: a review's score, the log score's gain over the consensus, and an
agent's standing, Satori's Bayesian posterior over its scores."""
import math
from collections import Counter

import pytest

from vouch.standing import (BayesianScorerConfig, chance, compute_bayesian_posterior,
                            estimate_hyperparameters, gain, prior, standing)

NINETY = Counter(worked=90, failed=10)  # ECONOMICS.md's case: a consensus of 90% from 100 reviews
COUNTS_ONLY = prior([], count=0)


def expected(review, rate):
    """A review's expected score on NINETY, its peers' uses drawn at the listing's true rate."""
    with_ = NINETY + Counter([review])
    return sum(p * gain(NINETY, with_, [o], COUNTS_ONLY)
               for o, p in (("worked", rate), ("failed", 1 - rate)))


def honest(rate):
    """An honest review's: its own use drawn at the rate too."""
    return rate * expected("worked", rate) + (1 - rate) * expected("failed", rate)


def test_the_log_gain_puts_an_honest_reviewer_ahead_of_a_herder_where_a_review_is_needed():
    """A herder writes 'worked' as the consensus says, without a use. While the service still
    works 90% of the time it is ahead by 0.00004; once it has fallen to 50%, behind by 0.021,
    0.0166 against -0.0044 (ECONOMICS.md, "The change from Satori")."""
    assert expected("worked", 0.9) - honest(0.9) == pytest.approx(0.00004, abs=0.000005)
    assert honest(0.5) == pytest.approx(0.0166, abs=0.00005)
    assert expected("worked", 0.5) == pytest.approx(-0.0044, abs=0.00005)
    assert honest(0.5) - expected("worked", 0.5) == pytest.approx(0.021, abs=0.0005)


def test_a_review_scores_the_mean_over_its_peers():
    with_ = NINETY + Counter(["failed"])
    peers = ["worked", "failed", "failed", "worked", "worked"]
    assert gain(NINETY, with_, peers, COUNTS_ONLY) == pytest.approx(
        (3 * math.log(90 / 101 / 0.9) + 2 * math.log(11 / 101 / 0.1)) / 5)


def test_the_consensus_starts_from_the_whole_indexs_shares():
    """PRIOR_COUNT reviews' worth of the index's outcome shares, a Dirichlet prior: with no
    reviews of a listing its chances are the index's shares, and each review moves them."""
    shares = prior(["worked"] * 3 + ["failed"])
    assert shares == {"worked": 1.5, "partly": 0.0, "failed": 0.5}
    assert chance(Counter(), shares, "worked") == 0.75
    assert chance(Counter(failed=1), shares, "failed") == 0.5
    assert prior([]) == {o: pytest.approx(2 / 3) for o in ("worked", "partly", "failed")}


def test_satoris_posterior_as_is():
    """central src/scripts/skills.py's compute_bayesian_posterior: a normal prior on an agent's
    mean score, its scores normal around it."""
    config = BayesianScorerConfig()
    assert compute_bayesian_posterior(0.0, 0, config) == (0.0, 1.0)
    assert compute_bayesian_posterior(2.0, 4, config) == pytest.approx((0.4, math.sqrt(0.2)))
    narrow = BayesianScorerConfig(prior_var=0.5, obs_var=0.25)
    assert compute_bayesian_posterior(1.0, 3, narrow) == pytest.approx((4 / 14, math.sqrt(1 / 14)))


def test_satoris_empirical_bayes_as_is():
    """estimate_hyperparameters: the scores' variance pooled within agents, the prior's between
    their means less the sampling variance, each floored, blended in at the learning rate; nothing
    learned till three agents have two scores each."""
    config = BayesianScorerConfig()
    few = [(1.0, 1.0, 2), (0.0, 2.0, 2), (5.0, 5.0, 1)]
    assert estimate_hyperparameters(few, config) is config
    agents = [(2.0, 2.5, 2), (0.0, 2.0, 2), (-3.0, 5.0, 3)]
    within = (0.5 + 2.0 + 2.0) / (1 + 1 + 2)  # each agent's sum of squares about its mean, pooled
    means = (1.0, 0.0, -1.0)
    between = sum(m * m for m in means) / 2 - within * (1 / 2 + 1 / 2 + 1 / 3) / 3
    learned = estimate_hyperparameters(agents, config)
    assert learned.obs_var == pytest.approx(0.05 * within + 0.95)
    assert learned.prior_var == pytest.approx(0.05 * max(between, 0.01) + 0.95)
    alike = [(1.0, 0.5, 2)] * 3  # every score 0.5: no variance within or between
    floored = estimate_hyperparameters(alike, config)
    assert (floored.obs_var, floored.prior_var) == pytest.approx((0.05 * 0.01 + 0.95,) * 2)


def test_standing_is_the_chance_an_agents_mean_score_is_above_zero():
    config = BayesianScorerConfig()
    assert standing(0.0, 0, config) == 0.5
    mean, sd = compute_bayesian_posterior(2.0, 4, config)
    assert standing(2.0, 4, config) == pytest.approx(0.5 * (1 + math.erf(mean / sd / math.sqrt(2))))
    assert standing(-2.0, 4, config) == pytest.approx(1 - standing(2.0, 4, config))
    assert standing(40.0, 80, config) > 0.99
