"""The one-DC intro network behind the app's first tab.

The tab makes a handful of claims on screen. These tests pin each of them:
the stores really hold 99% whatever the DC does (checked against a day-by-day
simulation, not just the formula), a leaner DC removes a double buffer, the
defaults favour a central buffer, weak pooling flips the answer, and the
arithmetic is the one a reader can redo by hand.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import replace

import numpy as np
import pytest
from scipy.stats import norm

from src import intro_example as ie


@pytest.fixture(scope="module")
def net() -> ie.IntroNetwork:
    return ie.IntroNetwork()


def simulate_store_service(net: ie.IntroNetwork, promise: int, days: int = 30_000,
                           seed: int = 7) -> float:
    """Share of days on which a store ends with stock, under the model's buffers.

    Daily base-stock replenishment at the DC and at every store. The DC bridges
    ``L - promise`` days, ships what it has in order of arrival and rations a
    day's orders pro rata when short; shipments reach the store
    ``promise + L_store`` days later.
    """
    p = ie.evaluate(net, promise)
    n, mu, sd = net.n_stores, net.daily_mean, net.daily_std
    rng = np.random.default_rng(seed)
    cov = sd**2 * (net.correlation * np.ones((n, n)) + (1 - net.correlation) * np.eye(n))
    demand = np.maximum(rng.multivariate_normal(np.full(n, mu), cov, size=days), 0.0)

    dc_lt, store_lt = p.dc_days, p.store_days
    dc_pipe = deque([n * mu] * dc_lt)
    dc_on_hand = p.dc_units if dc_lt else 0.0
    backlog: deque[np.ndarray] = deque()
    store_net = np.full(n, p.per_store_units)
    arrivals = {d: np.full(n, mu) for d in range(store_lt)}
    covered = counted = 0.0
    for t in range(days):
        store_net += arrivals.pop(t, 0.0)
        store_net -= demand[t]
        if t > 500:
            covered += float((store_net >= 0).mean())
            counted += 1
        total = demand[t].sum()
        if dc_lt:
            dc_on_hand += dc_pipe.popleft()
            dc_pipe.append(total)
        else:
            dc_on_hand += total
        backlog.append(demand[t].copy())
        shipped = np.zeros(n)
        while backlog and dc_on_hand > 1e-9:
            due = backlog[0]
            if due.sum() <= dc_on_hand:
                shipped += due
                dc_on_hand -= due.sum()
                backlog.popleft()
            else:
                part = dc_on_hand / due.sum()
                shipped += due * part
                backlog[0] = due * (1 - part)
                dc_on_hand = 0.0
        arrivals[t + store_lt] = arrivals.get(t + store_lt, 0.0) + shipped
    return covered / counted


@pytest.mark.parametrize("change,promise", [
    ({"dc_service_level": 0.99}, 0),
    ({"dc_service_level": 0.70}, 0),
    ({"dc_service_level": 0.50}, 0),
    ({"dc_service_level": 0.50, "n_stores": 2}, 0),
    ({"dc_service_level": 0.60, "correlation": 0.5}, 7),
])
def test_stores_really_hold_their_service_level_whatever_the_dc_does(net, change, promise):
    """The central promise of the tab, checked by simulation rather than by
    the formula that makes it."""
    achieved = simulate_store_service(replace(net, **change), promise)
    assert achieved == pytest.approx(net.store_service_level, abs=0.004)


def test_a_leaner_dc_removes_the_double_buffer(net):
    """Lowering the DC's target costs the stores far less than it saves."""
    reliable = ie.central(replace(net, dc_service_level=0.99))
    lean = ie.central(replace(net, dc_service_level=0.70))
    saved_at_dc = reliable.dc_units - lean.dc_units
    added_at_stores = lean.store_units - reliable.store_units
    assert added_at_stores > 0
    assert saved_at_dc > 2 * added_at_stores
    assert lean.expected_wait_days > reliable.expected_wait_days


def test_planning_together_beats_every_site_at_99_percent(net):
    habit = ie.everyone_at_store_level(net)
    best = ie.optimise_both(net)
    assert habit.dc_service_level == pytest.approx(0.99)
    assert best.holding_cost < 0.8 * habit.holding_cost


def test_defaults_favour_the_central_buffer(net):
    assert ie.strategy_name(net, ie.optimise(net, "cost")) == "Central buffer at the DC"
    assert ie.strategy_name(net, ie.optimise_both(net)) == "Central buffer at the DC"
    assert ie.central(net).total_units < 0.9 * ie.at_the_stores(net).total_units


@pytest.mark.parametrize("change", [
    {"n_stores": 2},
    {"correlation": 1.0},
    {"supplier_lead_time": 2, "store_lead_time": 3},
])
def test_weak_pooling_flips_the_answer_when_every_site_aims_for_99(net, change):
    """No rule of thumb survives every network."""
    flipped = replace(net, **change)
    assert ie.strategy_name(flipped, ie.optimise(flipped, "cost")) == "Every store for itself"


def test_pooled_swing_matches_the_formula():
    for n, rho in [(1, 0.0), (4, 0.0), (4, 0.5), (6, 1.0)]:
        net = ie.IntroNetwork(n_stores=n, correlation=rho, daily_std=20.0)
        variance = n * 20.0**2 + n * (n - 1) * rho * 20.0**2
        assert net.pooled_std == pytest.approx(math.sqrt(variance))
    assert ie.IntroNetwork(correlation=1.0).pooling_reduction == pytest.approx(0.0)
    assert ie.IntroNetwork(n_stores=4).pooling_reduction == pytest.approx(0.5)


def test_dc_and_cross_dock_stores_match_the_hand_calculation(net):
    """The DC's buffer and a pass-through DC's stores are plain square-root
    rule; only the stores behind a stocked DC need the shortfall maths."""
    p = ie.evaluate(net, 5)
    z_dc, z_store = norm.ppf(net.dc_service_level), norm.ppf(net.store_service_level)
    assert p.dc_days == net.supplier_lead_time - 5
    assert p.store_days == 5 + net.store_lead_time
    assert p.dc_units == pytest.approx(z_dc * net.pooled_std * math.sqrt(9))
    assert p.per_store_units >= z_store * net.daily_std * math.sqrt(7)
    assert p.holding_cost == pytest.approx(3.0 * (p.dc_units + p.store_units))

    local = ie.at_the_stores(net)
    assert local.dc_units == 0
    assert local.per_store_units == pytest.approx(z_store * net.daily_std * math.sqrt(16))
    assert local.store_extra_units == pytest.approx(0.0, abs=1e-6)


def test_a_dc_at_50_percent_holds_no_safety_stock(net):
    p = ie.central(replace(net, dc_service_level=0.5))
    assert p.dc_units == pytest.approx(0.0, abs=1e-9)
    assert p.store_extra_units > 0


def test_an_expensive_store_pushes_stock_back_to_the_dc():
    two = ie.IntroNetwork(n_stores=2)
    assert ie.optimise(two, "cost").dc_promise == two.supplier_lead_time
    pricey = replace(two, store_holding_cost=6.0)
    assert ie.optimise(pricey, "cost").dc_promise == 0


def test_optimise_both_is_the_minimum_over_the_grid(net):
    best = ie.optimise_both(net)
    for level in ie.DC_SERVICE_GRID:
        for p in ie.all_placements(replace(net, dc_service_level=level)):
            assert p.holding_cost >= best.holding_cost - 1e-6


def test_curves_stack_to_the_total(net):
    for frame, axis in ((ie.curve(net), "dc_promise"),
                        (ie.service_curve(net, 0), "dc_service_level")):
        sums = frame.groupby(axis)["units"].sum()
        totals = frame.groupby(axis)["total_units"].first()
        assert (sums - totals).abs().max() < 1e-9
    assert sorted(ie.curve(net)["dc_promise"].unique()) == list(
        range(net.supplier_lead_time + 1))


def test_invalid_inputs_are_rejected(net):
    with pytest.raises(ValueError):
        ie.evaluate(net, net.supplier_lead_time + 1)
    with pytest.raises(ValueError):
        ie.IntroNetwork(dc_service_level=0.4)
