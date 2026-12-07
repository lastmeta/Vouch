"""The ledger's moves, each by ECONOMICS.md's "The money" and its worked numbers; claim 1 checked
after each."""
import pytest

from sim.ledger import BASIS, Ledger, Unbalanced
from sim.params import DOLLAR, Params

P = Params()
CENT = DOLLAR // 100
JURORS = ["m0", "m1", "m2"]  # the first round's draws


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
    ledger.challenge(0, "c")
    ledger.rule(0, removed=True, coherent=JURORS)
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
    ledger.challenge(0, "c")
    ledger.rule(0, removed=removed, coherent=JURORS)
    ledger.check()
    assert ledger.net("r") + ledger.net("c") == -lost * CENT - 2 * P.gas


def test_a_false_challenge_costs_the_challenger_2_60_and_pays_the_reviewer_1(ledger):
    ledger.challenge(0, "c")
    ledger.rule(0, removed=False, coherent=JURORS)
    ledger.check()
    assert ledger.net("c") == -260 * CENT - P.gas
    assert ledger.net("r") == DOLLAR - P.gas
    assert ledger.accounts["vouch",] == DOLLAR
    assert 0 in ledger.live and ledger.locked["r"] == P.bond


@pytest.mark.parametrize("coherent, paid", [
    (JURORS, {"m0": 20, "m1": 20, "m2": 20}),
    (["m0", "m0", "m1"], {"m0": 40, "m1": 20, "m2": 0}),  # m0 drawn twice
    (["m2"], {"m0": 0, "m1": 0, "m2": 60}),
    ([], {"m0": 0, "m1": 0, "m2": 0}),
])
def test_the_jurors_fee_goes_to_the_coherent_alike_by_draw_and_with_none_to_vouch(
        ledger, coherent, paid):
    ledger.challenge(0, "c")
    ledger.rule(0, removed=False, coherent=coherent)
    ledger.check()
    assert {m: (ledger.net(m) + P.gas) // CENT for m in JURORS} == paid
    assert ledger.accounts["vouch",] == DOLLAR + (60 - sum(paid.values())) * CENT


def test_a_removed_reviews_held_earnings_split_as_its_bond_and_it_earns_no_more(ledger):
    for _ in range(100):
        ledger.ask("a")
    ledger.root(0, [0])
    held = ledger.accounts["held", 0]
    assert held == 70 * CENT
    ledger.challenge(0, "c")
    ledger.rule(0, removed=True, coherent=JURORS)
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
            ledger.challenge(0, "c")
    assert 0 in ledger.live and ledger.accounts["held", 0] == 70 * CENT
    ledger.rule(0, removed=False, coherent=JURORS)
    ledger.root(P.live, [])
    ledger.check()
    assert 0 not in ledger.live and not +ledger.locked
    assert ledger.accounts["wallet", "r"] == -P.bond - P.gas + 70 * CENT + DOLLAR


def test_a_challenge_is_of_a_live_review_and_one_at_a_time(ledger):
    with pytest.raises(ValueError):
        ledger.challenge(1, "c")  # no such review
    ledger.challenge(0, "c")
    with pytest.raises(ValueError):
        ledger.challenge(0, "d")
    ledger.rule(0, removed=True, coherent=JURORS)
    with pytest.raises(ValueError):
        ledger.challenge(0, "d")
