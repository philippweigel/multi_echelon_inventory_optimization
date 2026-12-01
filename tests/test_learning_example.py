"""The five-node teaching network behind the app's "Start here" tab.

A teaching example earns its place only if it teaches the right thing. The
tests below pin the claims the tab makes on screen: that the three objectives
really do place the buffer differently with the default numbers, that each one
wins on its own measure, and that the arithmetic is the one a reader can redo
by hand.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from scipy.stats import norm

from src import learning_example as le


@pytest.fixture(scope="module")
def net() -> le.ToyNetwork:
    return le.ToyNetwork()


def test_defaults_put_the_buffer_somewhere_different_for_each_objective(net):
    """The whole point of the default numbers."""
    placements = {o: le.optimise(net, o) for o in le.OBJECTIVES}
    pairs = {(p.plant_service_time, p.dc_service_time) for p in placements.values()}
    assert len(pairs) == 3

    assert le.strategy_name(net, placements["inventory"]) == "Central buffer at the DC"
    assert le.strategy_name(net, placements["cost"]).startswith("Plant buffer, DC as cross-dock")
    assert le.strategy_name(net, placements["cash"]) == "Every stage buffers its own lead time"


def test_each_objective_wins_on_its_own_measure(net):
    table = le.compare(net).loc[list(le.OBJECTIVES)]
    for objective in le.OBJECTIVES:
        assert table.loc[objective, objective] == pytest.approx(table[objective].min())


def test_the_optimum_is_the_true_minimum_over_every_feasible_pair(net):
    for objective in le.OBJECTIVES:
        best = le.optimise(net, objective).kpis[objective]
        for s_plant, s_dc in le.candidate_service_times(net):
            assert le.kpis(le.evaluate(net, s_plant, s_dc))[objective] >= best - 1e-9


def test_safety_stock_matches_the_hand_calculation(net):
    """Plant promises 5 days, DC promises 2: redo every node on paper."""
    frame = le.evaluate(net, 5, 2).set_index("node")
    z = norm.ppf(net.service_level)

    assert frame.loc["Plant", "net_replenishment_time"] == net.plant_lead_time - 5
    assert frame.loc["DC", "net_replenishment_time"] == 5 + net.dc_lead_time - 2
    assert frame.loc["Store A", "net_replenishment_time"] == 2 + net.store_lead_time

    pooled = math.sqrt(12**2 + 10**2 + 7**2)
    assert frame.loc["Plant", "safety_stock_units"] == pytest.approx(z * pooled * math.sqrt(15))
    assert frame.loc["DC", "safety_stock_units"] == pytest.approx(z * pooled * math.sqrt(6))
    assert frame.loc["Store C", "safety_stock_units"] == pytest.approx(z * 7 * math.sqrt(3))
    assert frame.loc["DC", "holding_cost_eur_year"] == pytest.approx(
        frame.loc["DC", "safety_stock_units"] * (30 * 0.10 + 5.0))


def test_pooling_makes_the_central_variability_smaller_than_the_sum(net):
    assert net.pooled_std < sum(s.daily_std for s in net.stores)


def test_a_fifty_percent_service_level_needs_no_safety_stock(net):
    for objective in le.OBJECTIVES:
        p = le.optimise(replace(net, service_level=0.5), objective)
        assert p.kpis["inventory"] == pytest.approx(0.0, abs=1e-9)


def test_with_flat_values_and_free_storage_all_objectives_agree(net):
    """If a unit costs the same everywhere, counting units, euros and cost are
    the same question -- the differences on screen come from the prices."""
    flat = replace(net, plant_unit_value=30, dc_unit_value=30, store_unit_value=30,
                   plant_storage_cost=0, dc_storage_cost=0, store_storage_cost=0)
    pairs = {(p.plant_service_time, p.dc_service_time)
             for p in (le.optimise(flat, o) for o in le.OBJECTIVES)}
    assert len(pairs) == 1


def test_an_expensive_dc_is_avoided_when_cost_is_the_objective(net):
    pricey = replace(net, dc_storage_cost=50.0)
    p = le.optimise(pricey, "cost")
    assert p.nodes.set_index("node").loc["DC", "safety_stock_units"] == 0


def test_service_times_outside_the_feasible_range_are_rejected(net):
    with pytest.raises(ValueError):
        le.evaluate(net, net.plant_lead_time + 1, 0)
    with pytest.raises(ValueError):
        le.evaluate(net, 0, net.dc_lead_time + 1)
    with pytest.raises(ValueError):
        le.optimise(net, "service")
