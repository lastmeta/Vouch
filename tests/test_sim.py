"""The simulation's claims (ECONOMICS.md, "What the simulation proves") at vouch.ledger.PARAMS,
over a few seeds with 95% bounds: scripted identities, no model. `python -m sim.run` measures
more seeds and finds the least reader_stake."""
import pytest

from sim import run
from vouch.ledger import PARAMS, UNIT

SEEDS = range(6)


@pytest.fixture(scope="module")
def measured():
    return run.measure(SEEDS)


def test_honest_editing_talking_and_holding_net_positive(measured):
    for role in ("editors", "talkers", "holders"):
        assert measured[role][1] > 0, role


def test_farming_nets_below_zero_at_reader_stake(measured):
    """A fake reader steers a reader-day's share of the pool to its farmer's topic; its stake's
    capital cost (RATE a year) is more: with three fakes, and with one, which takes the most."""
    assert measured["farm"][2] < 0
    (_, _, high), net = run.farming(SEEDS, 1)
    assert net[2] < 0
    assert run.least_stake(high) * UNIT < PARAMS.reader_stake


def test_a_builders_own_versions_earn_only_what_survives_others_editing(measured):
    assert measured["builder_promo_days"] == 0  # no version shown held its promotion
    assert measured["builder_took"][2] < 0.9  # its share of its topic's editing pay, once edited
    assert measured["builder_took"][0] == pytest.approx(measured["builder_words"][0], abs=0.05)


def test_backing_a_junk_version_loses_against_backing_the_best(measured):
    assert measured["junk_vs_good"][2] < 0
