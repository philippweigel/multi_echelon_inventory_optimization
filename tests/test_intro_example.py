"""The one-DC intro network behind the app's first tab.

The tab makes four claims on screen. These tests pin each of them: the
defaults favour a central buffer, the answer flips when pooling is weak, the
pooled swing follows the textbook formula, and the cheapest promise always sits
at one of the two ends.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from scipy.stats import norm

from src import intro_example as ie


@pytest.fixture(scope="module")
def net() -> ie.IntroNetwork:
    return ie.IntroNetwork()


def test_defaults_favour_the_central_buffer(net):
    """The first thing a newcomer sees should be pooling winning, clearly."""
    best = ie.optimise(net, "cost")
    assert ie.strategy_name(net, best) == "Central buffer at the DC"
    assert ie.optimise(net, "units").dc_promise == 0
    assert ie.central(net).total_units < 0.9 * ie.at_the_stores(net).total_units


@pytest.mark.parametrize("change", [
    {"n_stores": 2},
    {"correlation": 1.0},
    {"supplier_lead_time": 2, "store_lead_time": 3},
])
def test_weak_pooling_flips_the_answer(net, change):
    """The lesson of the tab: no rule of thumb survives every network."""
    flipped = replace(net, **change)
    assert ie.strategy_name(flipped, ie.optimise(flipped, "cost")) == "Every store for itself"


def test_pooled_swing_matches_the_formula():
    for n, rho in [(1, 0.0), (4, 0.0), (4, 0.5), (6, 1.0)]:
        net = ie.IntroNetwork(n_stores=n, correlation=rho, daily_std=20.0)
        variance = n * 20.0**2 + n * (n - 1) * rho * 20.0**2
        assert net.pooled_std == pytest.approx(math.sqrt(variance))
    assert ie.IntroNetwork(correlation=1.0).pooling_reduction == pytest.approx(0.0)
    assert ie.IntroNetwork(n_stores=4).pooling_reduction == pytest.approx(0.5)


def test_safety_stock_matches_the_hand_calculation(net):
    p = ie.evaluate(net, 5)
    z = norm.ppf(net.service_level)
    assert p.dc_days == net.supplier_lead_time - 5
    assert p.store_days == 5 + net.store_lead_time
    assert p.dc_units == pytest.approx(z * net.pooled_std * math.sqrt(9))
    assert p.per_store_units == pytest.approx(z * net.daily_std * math.sqrt(7))
    assert p.total_units == pytest.approx(p.dc_units + 4 * p.per_store_units)
    assert p.holding_cost == pytest.approx(3.0 * (p.dc_units + p.store_units))


@pytest.mark.parametrize("n_stores,rho,lead", [(1, 0.0, 10), (2, 0.3, 5), (8, 0.0, 30)])
def test_the_optimum_is_always_at_an_end(n_stores, rho, lead):
    """Concavity, claimed in the caption under the chart."""
    net = ie.IntroNetwork(n_stores=n_stores, correlation=rho, supplier_lead_time=lead)
    for measure in ("cost", "units"):
        assert ie.optimise(net, measure).dc_promise in (0, lead)


def test_curve_covers_every_promise_and_stacks_to_the_total(net):
    frame = ie.curve(net)
    assert sorted(frame["dc_promise"].unique()) == list(range(net.supplier_lead_time + 1))
    sums = frame.groupby("dc_promise")["units"].sum()
    totals = frame.groupby("dc_promise")["total_units"].first()
    assert (sums - totals).abs().max() < 1e-9


def test_promises_outside_the_lead_time_are_rejected(net):
    with pytest.raises(ValueError):
        ie.evaluate(net, net.supplier_lead_time + 1)


def test_an_expensive_store_pushes_stock_back_to_the_dc():
    """Two stores lose to the split on units, but not once a store unit costs
    twice as much to keep as a DC unit."""
    two = ie.IntroNetwork(n_stores=2)
    assert ie.optimise(two, "cost").dc_promise == two.supplier_lead_time
    pricey = replace(two, store_holding_cost=6.0)
    assert ie.optimise(pricey, "cost").dc_promise == 0
