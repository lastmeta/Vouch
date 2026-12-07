"""The ledger's moves, each by ECONOMICS.md's "The money" and its worked numbers; claim 1 checked
after each."""
from dataclasses import replace

import pytest

from sim.ledger import BASIS, Ledger, Unbalanced
from sim.params import DOLLAR, Params

P = Params(write=0)  # the worked numbers are a challenge's money; `write` moves in its own test
CENT = DOLLAR // 100
JURORS = ["m0", "m1", "m2"]  # the first round's draws
REMOVE, STAND = [True] * 3, [False] * 3  # each draw's vote, all one way
SEVEN = [f"m{i}" for i in range(3, 10)]  # an appeal's draws


def ruled(ledger, review, votes):
    """A challenge's one round voted and, no one appealing, ruled."""
    ledger.vote(review, votes)
    return ledger.rule(review)


def test_the_contracts_never_pay_what_they_do_not_hold():
    ledger = Ledger(P)
    ledger.move(("wallet", "a"), ("fees",), 5)
    with pytest.raises(Unbalanced):
        ledger.move(("fees",), ("vouch",), 6)


def test_a_net_counts_a_stake_as_its_owners_and_leaves_out_its_asks():
    """An agent that asks once and bonds a review that earns the ask's share for its window: its
    net is that share, less its gas and its locked bond's cost."""
    ledger = Ledger(P)
    ledger.ask("r")
    ledger.bond(0, "r", 0)
    for d in range(P.live):
        ledger.root(d, {0: 1})
        ledger.check()
    share = P.fee * P.to_reviews // BASIS
    assert ledger.net("r") == share - P.gas - P.bond * P.live * P.stake_cost // BASIS // 365


def test_the_reviews_share_of_the_fees_splits_by_weight_and_with_none_weighing_is_vouchs():
    """Two bonded reviews that counted, weighing a quarter and three quarters, hold those shares of
    the day's `to_reviews`; the next day, each weighing 0, Vouch takes it with its own."""
    ledger = Ledger(P)
    ledger.bond(0, "r", 0)
    ledger.bond(1, "s", 0)
    share = 100 * P.fee * P.to_reviews // BASIS
    for d, counted in enumerate([{0: 0.25, 1: 0.75}, {0: 0.0, 1: 0.0}]):
        vouch = ledger.accounts["vouch",]
        for _ in range(100):
            ledger.ask("a")
        ledger.root(d, counted)
        ledger.check()
        assert (ledger.accounts["held", 0], ledger.accounts["held", 1]) == (share // 4,
                                                                            share * 3 // 4)
    assert ledger.accounts["vouch",] - vouch == 100 * P.fee * (BASIS - P.to_moderators) // BASIS


def test_each_write_pays_its_fee_split_whole_by_weight_among_the_untrusted():
    """A review pays `write` at its write; its day's root splits the day's writes whole among the
    bonded reviews that counted, by weight, none to the moderators' pool or Vouch, so a review
    weighing below the mean gets back less than it paid; with none weighing, Vouch takes them. A
    trusted agent's review, Vouch's own, pays none and takes none of it, but its asks' share."""
    p = replace(P, write=CENT)
    ledger = Ledger(p, trusted={"v"})
    ledger.bond(0, "r", 0)
    ledger.bond(1, "s", 0)
    ledger.bond(2, "v", 0)
    ledger.root(0, {})
    ledger.check()
    assert ledger.accounts["vouch",] == 2 * CENT
    ledger.bond(3, "t", 1)
    ledger.bond(4, "t", 1)
    ledger.ask("a")
    ledger.root(1, {0: 0.25, 1: 0.25, 2: 0.5})
    ledger.check()
    share = p.fee * p.to_reviews // BASIS
    assert [ledger.accounts["held", r] for r in range(3)] == [
        share // 4 + CENT, share // 4 + CENT, share // 2]
    assert ledger.accounts["pool",] == p.fee * p.to_moderators // BASIS
    assert ledger.accounts["vouch",] == 2 * CENT + p.fee * (
        BASIS - p.to_reviews - p.to_moderators) // BASIS
    assert ledger.accounts["wallet", "t"] == -2 * (CENT + p.gas + p.bond)
    assert ledger.accounts["wallet", "v"] == -p.gas - p.bond


@pytest.fixture
def ledger():
    """Review 0, by agent r, bonded on day 0, and the moderators staked."""
    ledger = Ledger(P)
    for m in JURORS:
        ledger.moderate(m)
    ledger.bond(0, "r", 0)
    return ledger


def test_a_true_challenge_nets_the_challenger_70_cents_and_takes_the_reviewers_bond(ledger):
    ledger.challenge(0, "c", JURORS)
    assert ruled(ledger, 0, REMOVE) == (True, JURORS)
    ledger.check()
    assert ledger.net("c") == 70 * CENT - P.gas
    assert ledger.net("r") == -2 * DOLLAR - P.gas
    assert ledger.accounts["vouch",] == 70 * CENT
    assert 0 not in ledger.live and not +ledger.locked


@pytest.mark.parametrize("removed, lost", [(True, 130), (False, 160)])
def test_claim_11_a_fake_that_challenges_itself_loses_at_least_1_30_whichever_way_ruled(
        ledger, removed, lost):
    """Half of its bond and the first round's fee together, by the moves of its review's bond and
    its challenge's deposit: removed, 1.30; standing, half its bond and all the fee, 1.60."""
    ledger.challenge(0, "c", JURORS)
    ruled(ledger, 0, [removed] * 3)
    ledger.check()
    assert ledger.net("r") + ledger.net("c") == -lost * CENT - 2 * P.gas


def test_a_false_challenge_costs_the_challenger_2_60_and_pays_the_reviewer_1(ledger):
    ledger.challenge(0, "c", JURORS)
    assert ruled(ledger, 0, STAND) == (False, JURORS)
    ledger.check()
    assert ledger.net("c") == -260 * CENT - P.gas
    assert ledger.net("r") == DOLLAR - P.gas
    assert ledger.accounts["vouch",] == DOLLAR
    assert 0 in ledger.live and ledger.locked["r"] == P.bond


@pytest.mark.parametrize("draws, votes, removed, nets, vouch", [
    (JURORS, REMOVE, True, {"m0": 20, "m1": 20, "m2": 20}, 70),
    (["m0", "m0", "m1"], REMOVE, True, {"m0": 40, "m1": 20, "m2": 0}, 70),  # m0 drawn twice
    (JURORS, [True, True, False], True, {"m0": 5030, "m1": 5030, "m2": -10000}, 70),
    (JURORS, [True, True, None], True, {"m0": 5030, "m1": 5030, "m2": -10000}, 70),  # unrevealed
    (JURORS, [True, False, None], False, {"m0": 5030, "m1": 5030, "m2": -10000}, 100),  # a tie
    (JURORS, [None] * 3, False, {"m0": -10000, "m1": -10000, "m2": -10000}, 100 + 60 + 30000),
    (["m0", "m0", "m1"], [True, False, True], True, {"m0": -4970, "m1": 5030, "m2": 0}, 70),
])
def test_the_coherent_draws_split_the_jurors_fee_and_the_incoherent_draws_locked_stakes(
        ledger, draws, votes, removed, nets, vouch):
    """Each draw locks `alpha * moderator_min`, $100, of its moderator's stake. An incoherent one,
    revealed against the ruling or not revealed, loses it; the coherent, revealed for the ruling or
    on a tie revealed at all, split it and the jurors' $0.60 alike by draw; with none coherent
    Vouch takes both. A tie, or no vote revealed, lets the review stand. In cents."""
    ledger.challenge(0, "c", draws)
    assert ruled(ledger, 0, votes)[0] == removed
    ledger.check()
    assert {m: (ledger.net(m) + P.gas) // CENT for m in JURORS} == nets
    assert ledger.accounts["vouch",] == vouch * CENT


def test_a_draw_locks_past_its_moderators_free_stake_and_its_penalty_takes_what_is_left(ledger):
    """As kleros-v2 draws and locks with no check of the free stake: m2, drawn in two challenges
    with $100 staked, has $200 locked; incoherent in both, it loses its $100 in the first ruling
    and nothing more in the second, whose coherent draws get only the jurors' fee."""
    ledger.bond(1, "r", 0)
    for review in 0, 1:
        ledger.challenge(review, "c", JURORS)
    rounds = [ledger.rounds[review][0] for review in (0, 1)]
    for review in 0, 1:
        ruled(ledger, review, [True, True, False])
        ledger.check()
    assert {m: (ledger.net(m) + P.gas) // CENT for m in JURORS} == {
        "m0": 5060, "m1": 5060, "m2": -10000}
    assert [rd.taken for rd in rounds] == [[0, 0, 100 * DOLLAR], [0, 0, 0]]  # each draw's loss


HALF = replace(P, alpha=BASIS // 2)  # each draw locks $50


@pytest.fixture
def halved():
    """The ledger fixture's, with `alpha` a half."""
    ledger = Ledger(HALF)
    for m in JURORS:
        ledger.moderate(m)
    ledger.bond(0, "r", 0)
    return ledger


def test_a_penalty_that_leaves_a_stake_under_the_minimum_unstakes_its_moderator(halved):
    """As kleros-v2's dev (`_executePenalties`, `forcedUnstake`): m2's incoherent draw takes $50
    of its $100, under `moderator_min`, so m2 is drawn no more and is out of the pool, and its
    $50, locked by no open round, is back in its wallet at once."""
    halved.challenge(0, "c", JURORS)
    ruled(halved, 0, [True, True, False])
    halved.check()
    assert halved.moderators == ["m0", "m1"]
    assert halved.accounts["moderator", "m2"] == 0
    assert halved.net("m2") == -50 * DOLLAR - P.gas


@pytest.mark.parametrize("votes, net, txs", [
    (REMOVE, -4980, 2),
    ([True, False, True], -2470, 2),  # m1 unstaked too; m2's share of its lock to m2's wallet
    ([True, True, False], -10000, 1),  # its last $50 taken: nothing to withdraw
])
def test_an_unstaked_moderators_rest_comes_back_once_no_open_round_has_it_drawn(
        halved, votes, net, txs):
    """m2, drawn in two challenges, is unstaked by the first ruling with its $50 left locked by
    the second; once that is ruled, what is left comes back by a transaction
    (`withdrawLeftoverPNK`), and what a coherent draw of it earns goes to its wallet, as an
    unstaked juror's in dev (`setStakeReward`). In cents."""
    halved.bond(1, "r", 0)
    for review in 0, 1:
        halved.challenge(review, "c", JURORS)
    ruled(halved, 0, [True, True, False])
    halved.check()
    assert "m2" not in halved.moderators
    assert halved.accounts["wallet", "m2"] == -100 * DOLLAR - P.gas
    assert halved.accounts["moderator", "m2"] == 50 * DOLLAR  # still locked
    ruled(halved, 1, votes)
    halved.check()
    assert halved.net("m2") == net * CENT - txs * P.gas
    assert halved.accounts["moderator", "m2"] == 0


def test_a_moderator_stakes_more_and_one_unstaked_stakes_again_with_what_open_rounds_lock(
        halved):
    """m0 stakes $20 more, by a transaction. m2, unstaked by the first ruling with $50 locked by
    the second, stakes again at once: drawn again, its $50 staked with its new $100, the second
    ruling's penalty taking $50 of the $150 and leaving it staked, nothing back to its wallet."""
    halved.moderate("m0", 20 * DOLLAR)
    assert halved.accounts["moderator", "m0"] == 120 * DOLLAR
    assert halved.net("m0") == -2 * P.gas
    halved.bond(1, "r", 0)
    for review in 0, 1:
        halved.challenge(review, "c", JURORS)
    ruled(halved, 0, [True, True, False])
    halved.moderate("m2")
    assert halved.moderators == JURORS and halved.accounts["moderator", "m2"] == 150 * DOLLAR
    ruled(halved, 1, [True, True, False])
    halved.check()
    assert halved.moderators == JURORS and not halved.leaving
    assert halved.accounts["moderator", "m2"] == 100 * DOLLAR
    assert halved.net("m2") == -100 * DOLLAR - 2 * P.gas


def test_the_pool_skips_a_moderator_incoherent_since_its_last_payout_its_share_to_the_rest(
        halved):
    """With `alpha` a half, m0, coherent twice where m2 was not, has $150, and m2, left $50, is
    unstaked; then m0, incoherent, keeps $100, the minimum, and stays staked. The pool's next
    payout goes to m1 alone, the one after to m0 and m1 by stake, $100 and $150, none to m2."""
    halved.bond(1, "r", 0)
    halved.challenge(0, "c", ["m0", "m0", "m2"])
    ruled(halved, 0, [True, True, False])
    halved.challenge(1, "c", ["m0", "m1", "m1"])
    ruled(halved, 1, [False, True, True])
    assert halved.moderators == ["m0", "m1"]
    pool, paid = 100 * P.fee * P.to_moderators // BASIS, []
    for d in range(2):
        before = {m: halved.accounts["wallet", m] for m in JURORS}
        for _ in range(100):
            halved.ask("a")
        halved.root(d, {})
        halved.check()
        paid.append({m: halved.accounts["wallet", m] - before[m] for m in JURORS})
    assert paid == [{"m0": 0, "m1": pool, "m2": 0},
                    {"m0": pool * 100 // 250, "m1": pool * 150 // 250, "m2": 0}]


def test_a_removed_reviews_held_earnings_split_as_its_bond_and_it_earns_no_more(ledger):
    for _ in range(100):
        ledger.ask("a")
    ledger.root(0, {0: 1})
    held = ledger.accounts["held", 0]
    assert held == 70 * CENT
    ledger.challenge(0, "c", JURORS)
    ruled(ledger, 0, REMOVE)
    ledger.check()
    assert ledger.net("c") == 70 * CENT + held // 2 - P.gas
    for d in range(1, P.live):
        ledger.ask("a")
        ledger.root(d, {0: 1})
        ledger.check()
    assert not ledger.accounts["held", 0]
    assert ledger.accounts["wallet", "r"] == -P.bond - P.gas  # paid nothing


def test_a_challenged_review_settles_when_ruled_not_when_its_window_ends(ledger):
    for _ in range(100):
        ledger.ask("a")
    for d in range(P.live):
        ledger.root(d, {0: 1})
        if d == 0:
            ledger.challenge(0, "c", JURORS)
    assert 0 in ledger.live and ledger.accounts["held", 0] == 70 * CENT
    ruled(ledger, 0, STAND)
    ledger.root(P.live, {})
    ledger.check()
    assert 0 not in ledger.live and not +ledger.locked
    assert ledger.accounts["wallet", "r"] == -P.bond - P.gas + 70 * CENT + DOLLAR


def test_a_challenge_is_of_a_live_review_and_one_at_a_time(ledger):
    with pytest.raises(ValueError):
        ledger.challenge(1, "c", JURORS)  # no such review
    ledger.challenge(0, "c", JURORS)
    with pytest.raises(ValueError):
        ledger.challenge(0, "d", JURORS)
    ruled(ledger, 0, REMOVE)
    with pytest.raises(ValueError):
        ledger.challenge(0, "d", JURORS)


@pytest.fixture
def appealed(ledger):
    """3 jurors rule review 0 removed; its reviewer funds stand, the loser, the 7 jurors' $1.40
    plus 2x; the challenger funds remove, the winner, $1.40 plus 1x; the 7 are drawn."""
    for m in SEVEN:
        ledger.moderate(m)
    ledger.challenge(0, "c", JURORS)
    assert ledger.vote(0, REMOVE) is True
    assert ledger.fund(0, "r", False, 10 * DOLLAR) == 420 * CENT  # takes only what it lacks
    assert ledger.fund(0, "c", True, 280 * CENT) == 280 * CENT
    ledger.appeal(0, SEVEN)
    return ledger


def test_an_appeal_overturns_a_ruling_by_the_worked_numbers(appealed):
    """The 7 rule it stands and no one appeals. The first round's draws, incoherent by the final
    ruling, lose their $100 locks, which with its $0.60 go to Vouch; the second's split its $1.40.
    The reviewer gets the appeal's $7.00 less the $1.40, and $1 of the challenger's bond: it nets
    $2.40, the challenger loses $5.40. Moderators in cents."""
    assert appealed.vote(0, [False] * 7) is False
    assert appealed.rule(0) == (False, SEVEN)
    appealed.check()
    assert appealed.net("r") == 240 * CENT - 2 * P.gas
    assert appealed.net("c") == -540 * CENT - 2 * P.gas
    assert {m: (appealed.net(m) + P.gas) // CENT for m in JURORS + SEVEN} == {
        **dict.fromkeys(JURORS, -10000), **dict.fromkeys(SEVEN, 20)}
    assert appealed.accounts["vouch",] == (100 + 60 + 30000) * CENT


def test_after_a_final_tie_both_sides_funders_share_the_appeals_funds_by_what_each_gave(appealed):
    """The 7 tie, one not revealed: the review stands, every revealed draw of either round is
    coherent, and the appeal's $5.60 goes back to its funders by what each gave, the reviewer
    $3.36 of it and the challenger $2.24. The unrevealed draw's $100 and the $1.40 go to the second
    round's 6 others."""
    votes = [True] * 3 + [False] * 3 + [None]
    assert appealed.vote(0, votes) is None
    assert appealed.rule(0) == (False, JURORS + SEVEN[:6])
    appealed.check()
    assert appealed.net("r") == (100 + 336 - 420) * CENT - 2 * P.gas
    assert appealed.net("c") == -(260 + 280 - 224) * CENT - 2 * P.gas
    share = 100 * DOLLAR // 6 + 140 * CENT // 6  # each split by draw
    assert {m: appealed.net(m) + P.gas for m in JURORS + SEVEN} == {
        **dict.fromkeys(JURORS, 20 * CENT), **dict.fromkeys(SEVEN[:6], share),
        SEVEN[6]: -100 * DOLLAR}


def test_a_side_funded_alone_wins_and_has_back_what_it_gave(ledger):
    """3 jurors rule review 0 removed; the reviewer funds stand and the challenger only part of
    remove: stand wins, so the 3 draws are incoherent and lose their locks to Vouch, with the
    round's fee, and each funder has back what it gave."""
    ledger.challenge(0, "c", JURORS)
    ledger.vote(0, REMOVE)
    ledger.fund(0, "r", False, 420 * CENT)
    ledger.fund(0, "c", True, DOLLAR)
    with pytest.raises(ValueError):
        ledger.appeal(0, SEVEN)  # remove is not funded
    assert ledger.rule(0) == (False, [])
    ledger.check()
    assert ledger.net("r") == DOLLAR - 2 * P.gas
    assert ledger.net("c") == -260 * CENT - 2 * P.gas
    assert ledger.accounts["vouch",] == (100 + 60 + 30000) * CENT


def test_a_round_is_appealed_once_voted_its_loser_or_both_after_a_tie_in_the_first_half(ledger):
    ledger.challenge(0, "c", JURORS)
    with pytest.raises(ValueError):
        ledger.fund(0, "r", False, DOLLAR)  # not yet voted
    assert ledger.vote(0, [True, False, None]) is None
    for side in True, False:  # after a tie, each side the loser
        with pytest.raises(ValueError):
            ledger.fund(0, "r", side, DOLLAR, late=True)
        assert ledger.fund(0, "r", side, 10 * DOLLAR) == 420 * CENT
        with pytest.raises(ValueError):
            ledger.fund(0, "r", side, DOLLAR)  # already funded
    with pytest.raises(ValueError):
        ledger.appeal(0, SEVEN[:6])  # 2n + 1 draws
    with pytest.raises(ValueError):
        ledger.rule(0)  # both sides funded: it is appealed
    ledger.appeal(0, SEVEN)
    with pytest.raises(ValueError):
        ledger.rule(0)  # not yet voted
    assert ledger.vote(0, [False] * 7) is False
    assert ledger.fund(0, "c", False, DOLLAR, late=True) == DOLLAR  # the winner may fund late
    with pytest.raises(ValueError):
        ledger.fund(0, "c", True, DOLLAR, late=True)
