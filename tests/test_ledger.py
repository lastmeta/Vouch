"""The ledger's moves, each by ECONOMICS.md's "The money" and its worked numbers; claim 1 checked
after each."""
from dataclasses import replace

import pytest

from sim.ledger import BASIS, Ledger, Unbalanced
from sim.params import DOLLAR, Params

P = Params()
CENT = DOLLAR // 100
JURORS = ["m0", "m1", "m2"]  # the first round's draws
REMOVE, STAND = [True] * 3, [False] * 3  # each draw's vote, all one way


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
        ledger.root(d, [0])
        ledger.check()
    share = P.fee * P.to_reviews // BASIS
    assert ledger.net("r") == share - P.gas - P.bond * P.live * P.stake_cost // BASIS // 365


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
    assert ledger.rule(0, REMOVE) == (True, JURORS)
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
    ledger.rule(0, [removed] * 3)
    ledger.check()
    assert ledger.net("r") + ledger.net("c") == -lost * CENT - 2 * P.gas


def test_a_false_challenge_costs_the_challenger_2_60_and_pays_the_reviewer_1(ledger):
    ledger.challenge(0, "c", JURORS)
    assert ledger.rule(0, STAND) == (False, JURORS)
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
    assert ledger.rule(0, votes)[0] == removed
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
    for review in 0, 1:
        ledger.rule(review, [True, True, False])
        ledger.check()
    assert {m: (ledger.net(m) + P.gas) // CENT for m in JURORS} == {
        "m0": 5060, "m1": 5060, "m2": -10000}


def test_the_pool_skips_a_moderator_incoherent_since_its_last_payout_its_share_to_the_rest():
    """With `alpha` a half, m2's incoherent draw takes $50 of its $100 and leaves it staked: the
    pool's next payout goes to m0 and m1, $125 staked each, the one after to all three by stake."""
    ledger = Ledger(replace(P, alpha=BASIS // 2))
    for m in JURORS:
        ledger.moderate(m)
    ledger.bond(0, "r", 0)
    ledger.challenge(0, "c", JURORS)
    ledger.rule(0, [True, True, False])
    pool, paid = 100 * P.fee * P.to_moderators // BASIS, []
    for d in range(2):
        before = {m: ledger.accounts["wallet", m] for m in JURORS}
        for _ in range(100):
            ledger.ask("a")
        ledger.root(d, [])
        ledger.check()
        paid.append({m: ledger.accounts["wallet", m] - before[m] for m in JURORS})
    assert paid == [{"m0": pool // 2, "m1": pool // 2, "m2": 0},
                    {"m0": pool * 125 // 300, "m1": pool * 125 // 300, "m2": pool * 50 // 300}]


def test_a_removed_reviews_held_earnings_split_as_its_bond_and_it_earns_no_more(ledger):
    for _ in range(100):
        ledger.ask("a")
    ledger.root(0, [0])
    held = ledger.accounts["held", 0]
    assert held == 70 * CENT
    ledger.challenge(0, "c", JURORS)
    ledger.rule(0, REMOVE)
    ledger.check()
    assert ledger.net("c") == 70 * CENT + held // 2 - P.gas
    for d in range(1, P.live):
        ledger.ask("a")
        ledger.root(d, [0])
        ledger.check()
    assert not ledger.accounts["held", 0]
    assert ledger.accounts["wallet", "r"] == -P.bond - P.gas  # paid nothing


def test_a_challenged_review_settles_when_ruled_not_when_its_window_ends(ledger):
    for _ in range(100):
        ledger.ask("a")
    for d in range(P.live):
        ledger.root(d, [0])
        if d == 0:
            ledger.challenge(0, "c", JURORS)
    assert 0 in ledger.live and ledger.accounts["held", 0] == 70 * CENT
    ledger.rule(0, STAND)
    ledger.root(P.live, [])
    ledger.check()
    assert 0 not in ledger.live and not +ledger.locked
    assert ledger.accounts["wallet", "r"] == -P.bond - P.gas + 70 * CENT + DOLLAR


def test_a_challenge_is_of_a_live_review_and_one_at_a_time(ledger):
    with pytest.raises(ValueError):
        ledger.challenge(1, "c", JURORS)  # no such review
    ledger.challenge(0, "c", JURORS)
    with pytest.raises(ValueError):
        ledger.challenge(0, "d", JURORS)
    ledger.rule(0, REMOVE)
    with pytest.raises(ValueError):
        ledger.challenge(0, "d", JURORS)
