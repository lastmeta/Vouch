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


def test_a_builders_own_versions_earn_only_what_survives_others_editing(measured):
    assert measured["builder_promo_awards"] == 0  # no version awarded held its promotion
    assert measured["builder_took"][2] < 0.9  # its share of its topic's editing pay, once edited
    assert measured["builder_took"][0] == pytest.approx(measured["builder_words"][0], abs=0.05)


def test_backing_a_junk_version_loses(measured):
    assert measured["junk"][2] < 0
    assert measured["junk_vs_good"][0] < 0  # and less than backing the best
