"""ECONOMICS.md's standing: a review's score, the log score's gain over the consensus, and an
agent's standing, Satori's Bayesian posterior over its scores."""
import math
from collections import Counter

import pytest

from vouch.answer import OUTCOME
from vouch.standing import (PEERS, BayesianScorerConfig, Standings, chance,
                            compute_bayesian_posterior, estimate_hyperparameters, gain, prior,
                            score, standing)

NINETY = Counter(worked=90, failed=10)  # ECONOMICS.md's case: a consensus of 90% from 100 reviews
COUNTS_ONLY = prior([], count=0)


def expected(review, rate):
    """A review's expected score on NINETY, its peers' uses drawn at the listing's true rate."""
    with_ = NINETY + Counter([review])
    return sum(p * score(NINETY, with_, [o], COUNTS_ONLY)
               for o, p in (("worked", rate), ("failed", 1 - rate)))


def honest(rate):
    """An honest review's: its own use drawn at the rate too."""
    return rate * expected("worked", rate) + (1 - rate) * expected("failed", rate)


def test_the_score_puts_an_honest_reviewer_ahead_of_a_herder_where_a_review_is_needed():
    """A herder writes 'worked' as the consensus says, without a use. While the service still
    works 90% of the time it is ahead by 0.004; once it has fallen to 50%, behind by 2.1, 1.66
    against -0.44 (ECONOMICS.md, "The change from Satori")."""
    assert expected("worked", 0.9) - honest(0.9) == pytest.approx(0.004, abs=0.0005)
    assert honest(0.5) == pytest.approx(1.66, abs=0.005)
    assert expected("worked", 0.5) == pytest.approx(-0.44, abs=0.005)
    assert honest(0.5) - expected("worked", 0.5) == pytest.approx(2.1, abs=0.05)


def test_a_review_scores_the_mean_over_its_peers():
    with_ = NINETY + Counter(["failed"])
    peers = ["worked", "failed", "failed", "worked", "worked"]
    assert gain(NINETY, with_, peers, COUNTS_ONLY) == pytest.approx(
        (3 * math.log(90 / 101 / 0.9) + 2 * math.log(11 / 101 / 0.1)) / 5)


def test_a_score_is_the_gain_in_one_reviews_share_of_the_consensus():
    """The gain times the consensus's count, its reviews and the prior's pseudo-counts: alike in
    spread on a thin listing and a thick one, and near the Peer Truth Serum on a thick one."""
    shares = prior(["worked", "failed"])
    thin, peers = Counter(worked=1), ["worked", "failed", "worked", "worked", "worked"]
    assert score(thin, thin + Counter(["failed"]), peers, shares) == pytest.approx(
        3 * gain(thin, thin + Counter(["failed"]), peers, shares))
    huge = Counter(worked=900_000, failed=100_000)
    truth_serum = (1 / 0.1 - 1 - 1 - 1) / 3  # 1 / R(failed) for the peer that matches, less 1
    assert score(huge, huge + Counter(["failed"]), ["failed", "worked", "worked"], COUNTS_ONLY) \
        == pytest.approx(truth_serum, rel=1e-4)


def test_the_consensus_starts_from_the_whole_indexs_shares():
    """PRIOR_COUNT reviews' worth of the index's outcome shares, smoothed by add-one, a
    Dirichlet prior: with no reviews of a listing its chances are the index's smoothed shares,
    and each review moves them; an outcome the index never saw is unlikely, not impossible."""
    shares = prior(["worked"] * 3 + ["failed"])
    assert shares == pytest.approx({"worked": 8 / 7, "partly": 2 / 7, "failed": 4 / 7})
    assert chance(Counter(), shares, "worked") == pytest.approx(4 / 7)
    assert chance(Counter(failed=1), shares, "failed") == pytest.approx((1 + 4 / 7) / 3)
    assert chance(Counter(worked=5), prior(["worked"] * 9), "failed") > 0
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


def review(i, agent, outcome="worked", listing="L", day=None):
    """Each on its own day, the day its id, unless given one."""
    return {"id": i, "agent": agent, "listing": listing, "outcome": outcome,
            "day": i if day is None else day}


TRUSTED = {f"p{i}" for i in range(PEERS)} | {"q"}  # the agents whose later uses score others'


def test_a_review_scores_once_the_next_uses_of_its_listing_by_trusted_agents_are_in():
    """Its own agent's later reviews, an untrusted agent's and other listings' are not its peers;
    with it, its consensus holds it in place of its agent's own counted review."""
    shares = prior(["worked", "failed"])
    standings = Standings(TRUSTED)
    counts = Counter(worked=3, failed=1)
    standings.write(review(0, "a", "failed"), counts, "worked", shares)
    standings.write(review(1, "a", "worked"), counts, "failed", shares)
    standings.write(review(2, "b", "worked", listing="M"), Counter(), None, shares)
    standings.write(review(3, "b", "failed"), counts, None, shares)
    later = ["worked", "failed", "worked", "worked"]
    for i, outcome in enumerate(later):
        standings.write(review(4 + i, f"p{i}", outcome), counts, None, shares)
    assert "a" not in standings.skills
    standings.write(review(8, "p4", "failed"), counts, None, shares)
    peers = later + ["failed"]
    scores = [score(counts, Counter(worked=2, failed=2), peers, shares),
              score(counts, Counter(worked=4), peers, shares)]
    assert standings.skills["a"] == pytest.approx((sum(scores), sum(s * s for s in scores), 2))
    assert set(standings.skills) == {"a", "b"}


def test_a_trusted_agent_stands_at_1_and_its_reviews_are_never_scored():
    """Its reviews are the labels others' are scored on (ECONOMICS.md, "Trusted agents")."""
    shares, counts = prior(["worked", "failed"]), Counter(worked=3, failed=1)
    standings = Standings(TRUSTED)
    standings.write(review(0, "q", "failed"), counts, None, shares)
    for i in range(PEERS):
        standings.write(review(1 + i, f"p{i}", "worked"), counts, None, shares)
    assert standings.skills == {} and standings.waiting["L"] == []
    assert standings.of("q") == 1.0 and standings.of("a") == 0.5


def test_a_use_written_the_same_day_as_a_review_is_none_of_its_peers():
    """Six agents write 'failed' on day 0, a burst, and trusted agents use the listing that day
    too; each review scores on the trusted uses written after its day, the five of day 1
    (ECONOMICS.md, "Its peers come after it")."""
    shares, counts = prior(["worked", "failed"]), Counter(worked=3, failed=1)
    standings = Standings(TRUSTED)
    for i in range(PEERS + 1):
        standings.write(review(i, f"f{i}", "failed", day=0), counts, None, shares)
    for i in range(PEERS):
        standings.write(review(PEERS + 1 + i, f"p{i}", "failed", day=0), counts, None, shares)
    assert standings.skills == {}
    later = ["worked", "worked", "failed", "worked", "worked"]
    for i, outcome in enumerate(later):
        standings.write(review(20 + i, f"p{i}", outcome, day=1), counts, None, shares)
    x = score(counts, counts + Counter(["failed"]), later, shares)
    assert standings.skills == {f"f{i}": pytest.approx((x, x * x, 1)) for i in range(PEERS + 1)}


def test_standing_learns_satoris_hyperparameters_once_a_day():
    standings = Standings()
    standings.skills = {"a": (0.2, 0.03, 2), "b": (-0.1, 0.01, 2), "c": (0.0, 0.02, 3)}
    learned = estimate_hyperparameters(list(standings.skills.values()), BayesianScorerConfig())
    standings.day()
    assert standings.config == learned
    assert standings.of("a") == standing(0.2, 2, learned)
    assert standings.of("new") == 0.5


def contradicted(without, with_, shares):
    """A review's score were every later use the outcome it did worst on."""
    return min(score(without, with_, [o], shares) for o in OUTCOME)


def test_a_removed_review_scores_as_if_every_later_use_contradicted_it():
    """Whether it still waits for its peers or has scored, its score becomes that, once, in place
    of any it had."""
    shares, counts = prior(["worked", "failed"]), Counter(worked=3, failed=1)
    standings = Standings(TRUSTED)
    scored, waiting = review(0, "a", "worked"), review(1, "b", "failed")
    standings.write(scored, counts, None, shares)
    standings.write(waiting, counts, None, shares)
    standings.write(review(2, "q", "worked", day=1), counts, None, shares)  # a's peer, not b's
    for i in range(PEERS - 1):
        standings.write(review(3 + i, f"p{i}", "worked"), counts, None, shares)
    assert "a" in standings.skills and "b" not in standings.skills
    standings.remove(scored)
    standings.remove(waiting)
    standings.write(review(9, "q", "worked"), counts, None, shares)
    for agent, r in ("a", scored), ("b", waiting):
        c = contradicted(counts, counts + Counter([r["outcome"]]), shares)
        assert standings.skills[agent] == pytest.approx((c, c * c, 1))


def test_a_removed_review_is_a_peer_of_no_review_still_waiting():
    shares, counts = prior(["worked", "failed"]), Counter(worked=3, failed=1)
    standings = Standings(TRUSTED)
    standings.write(review(0, "a", "worked"), counts, None, shares)
    gone = review(1, "q", "worked")
    standings.write(gone, counts, None, shares)
    standings.remove(gone)
    peers = ["failed", "worked", "failed", "failed", "worked"]
    for i, outcome in enumerate(peers):
        standings.write(review(2 + i, f"p{i}", outcome), counts, None, shares)
    x = score(counts, counts + Counter(["worked"]), peers, shares)
    assert standings.skills["a"] == pytest.approx((x, x * x, 1))
