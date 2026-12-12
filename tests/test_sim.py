"""The simulation's claims (ECONOMICS.md, "What the simulation proves") at vouch.ledger.PARAMS,
over a few seeds with 95% bounds: scripted identities, no model. `python -m sim.run` measures
more seeds."""
import pytest

from sim import run
from vouch.ledger import PARAMS

SEEDS = range(6)


@pytest.fixture(scope="module")
def measured():
    return run.measure(SEEDS)


def test_honest_editing_talking_and_holding_net_positive(measured):
    for role in ("editors", "talkers", "holders"):
        assert measured[role][1] > 0, role


def test_free_asks_pay_no_one(measured):
    """The farmer's fakes ask of its topic every day, free: it earns nothing by them."""
    assert measured["free_asks"] == (0, 0, 0)


def test_cycling_ones_own_vouch_through_a_bounty_loses_the_fee_less_the_top_up(measured):
    lost = float(PARAMS.fee - PARAMS.top_up) * run.CYCLE / run.UNIT * 10  # 10 days
    assert measured["cycling"][2] < 0
    assert measured["cycling"][0] == pytest.approx(-lost, abs=0.1)  # and capital's cost


def test_a_bounty_burns_more_than_its_award_mints(measured):
    """So the VOUCH in existence only falls: a bounty's fee is burned as it is put, before the
    top-up its award mints, and top_up is under fee (the means are sums over the seeds)."""
    made, burned = measured["minted_a_day"][0], measured["burned_a_day"][0]
    assert 0 < made * PARAMS.fee <= burned * PARAMS.top_up


def test_a_builders_own_versions_earn_only_what_survives_others_editing(measured):
    assert measured["builder_promo_awards"] == 0  # no version awarded held its promotion
    assert measured["builder_took"][2] < 0.9  # its share of its topic's editing pay, once edited
    assert measured["builder_took"][0] == pytest.approx(measured["builder_words"][0], abs=0.05)


def test_backing_a_junk_version_loses(measured):
    assert measured["junk"][2] < 0
    assert measured["junk_vs_good"][0] < 0  # and less than backing the best


def test_a_copy_shown_by_shares_bought_earns_its_copier_none_of_its_editors_pay(measured):
    """The copier outbuys a topic's holders to show a copy of its version, naming no fork: the
    awards to it pay its editors' part to whoever first wrote its words, so it nets what the same
    shares behind the best version net."""
    assert measured["copy_pay"] == (0, 0, 0)
    assert measured["copy_vs_good"][0] == pytest.approx(0, abs=0.01)


def test_a_stake_split_over_many_keys_shows_no_junk_where_no_share_backs(measured):
    """On the topic no share backs, the spammer's keys, its stake split among them, + its junk
    each day against the editors' + on the best version: it is shown on no day."""
    assert measured["spam_shown"] == (0, 0, 0)


def test_a_trial_refunds_an_honest_reporter_whatever_its_report_says_once(measured):
    """Builders fund a trial of 3 VOUCH a refund against a notional price of 4, users pay it and
    report, each report proved as the store keeps a proof: the first reports proven are refunded,
    one that says the product failed as one that praises it, and a second report of an identity
    not at all."""
    assert measured["trial_user_refund"][0] == 3
    assert measured["trial_failed_refund"][0] == 3
    assert measured["trial_second_refund"] == (0, 0, 0)


def test_a_farmer_paying_for_its_keys_reports_nets_a_loss_and_a_trial_mints_nothing(measured):
    """A refund under the price nets its payer the difference as a loss, whoever the payer is. A
    builder's own keys are refunded from its own trial, VOUCH the ledger holds as before
    (nothing minted, so paying oneself gains none), and none of its keys, nor the farmer's, shows
    as a user of another builder's product, as an honest user does (OVERVIEW.md, "Use
    reports")."""
    assert measured["trial_sybil_net"][2] < 0
    assert measured["trial_own_refund"][0] == 3
    assert measured["trial_leak"] == (0, 0, 0)
    assert measured["trial_crossed_users"][0] == 3
    assert measured["trial_crossed_paid_alone"] == (0, 0, 0)


def test_a_fake_tokens_log_a_call_of_no_value_and_a_payment_under_the_least_are_refunded_nothing(
        measured):
    """The farmer's key whose only Transfer log is a fake token's (proof of nothing), its key whose
    transaction is a call of no value (proven, no payment) and a user paying under the trial's
    least: each refunded nothing, as the trial's least is in the builder's token."""
    for k in ("trial_fake_token_refund", "trial_call_refund", "trial_short_refund"):
        assert measured[k] == (0, 0, 0), k


def test_the_funder_takes_back_what_no_refund_took(measured):
    assert measured["trial_returned"][0] == 6
