"""The scenario layer behind the Streamlit app.

The app is a slider over this module. These tests exist because a UI is not
testable and the arithmetic behind it must be: the danger with an interactive
tool is that it quietly drifts away from the study it claims to illustrate, and
a visitor has no way to notice.

The first test is the important one. It pins the app's recomputation to the
pipeline's own output, so the two cannot disagree.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src import config as cfg
from src import scenario as sc


@pytest.fixture(scope="module")
def nodes() -> pd.DataFrame:
    return sc.load_nodes()


@pytest.fixture(scope="module")
def fact_policy() -> pd.DataFrame:
    return pd.read_parquet(cfg.DATA_PROCESSED / "fact_policy.parquet")


@pytest.fixture(scope="module")
def dim_policy() -> pd.DataFrame:
    return pd.read_parquet(cfg.DATA_PROCESSED / "dim_policy.parquet")


def _pipeline_totals(fact_policy, dim_policy, code):
    key = dim_policy.loc[dim_policy["policy_code"] == code, "policy_key"].iloc[0]
    rows = fact_policy[fact_policy["policy_key"] == key]
    return rows["avg_inventory_eur"].sum(), rows["safety_stock_eur"].sum()


@pytest.mark.parametrize("scenario_factory,policy_code", [
    (sc.today, "AS_MAINTAINED"),
    (sc.recommended, "DC_BUFFERED"),
])
def test_app_reproduces_the_pipeline(nodes, fact_policy, dim_policy,
                                     scenario_factory, policy_code):
    """The app must not compute a different answer from the study.

    Both named reference points are recomputed here from `dim_node` alone --
    the app has no access to `data/interim` -- and must land on the figures the
    pipeline wrote. Anything else means the app is telling a visitor a story
    the repository does not support.
    """
    priced = sc.evaluate(nodes, scenario_factory())
    expected_inventory, expected_safety = _pipeline_totals(
        fact_policy, dim_policy, policy_code)

    assert priced["avg_inventory_eur"].sum() == pytest.approx(
        expected_inventory, rel=1e-6)
    assert priced["safety_stock_eur"].sum() == pytest.approx(
        expected_safety, rel=1e-6)


def test_customer_promise_is_never_a_slider_casualty(nodes):
    """Lowering the upstream target must not touch the DCs.

    The asymmetry is the whole argument of the study: the commitment to the
    customer is fixed, and only internal targets are open. If a slider could
    quietly reduce the DC buffer, the app would be demonstrating that you can
    save money by serving customers worse, which is trivial and worth nothing.
    """
    dc = nodes["echelon"] == cfg.ECHELON_DC
    generous = sc.safety_stock(nodes, sc.Scenario(upstream_service_level=0.99))
    stripped = sc.safety_stock(nodes, sc.Scenario(upstream_service_level=0.50))

    pd.testing.assert_series_equal(generous[dc], stripped[dc])
    assert stripped[~dc].sum() == pytest.approx(0.0, abs=1e-9)
    assert generous[~dc].sum() > 0


def test_upstream_buffer_costs_money_and_buys_little(nodes):
    """The study's central finding, reachable by moving one slider.

    Between an upstream target of 50% and 99% the capital differs by millions
    while the simulated customer fill rate moves by hundredths of a point.
    """
    sweep = sc.load_upstream_sweep()

    lean = sc.evaluate(nodes, sc.Scenario(upstream_service_level=0.50))
    protected = sc.evaluate(nodes, sc.Scenario(upstream_service_level=0.99))
    released = (protected["avg_inventory_eur"].sum()
                - lean["avg_inventory_eur"].sum())
    assert released > 3e6

    fill_lean = sc.interpolated_fill_rate(sweep, 0.50)
    fill_protected = sc.interpolated_fill_rate(sweep, 0.99)
    assert fill_protected - fill_lean < 0.001

    # And the cost that does not appear in any of those euros.
    assert (sc.interpolated_internal_late_share(sweep, 0.50)
            > sc.interpolated_internal_late_share(sweep, 0.99) + 0.05)


def test_the_coverage_gap_is_what_creates_the_ceiling(nodes):
    """Leaving the gap open must leave exactly the blank records at zero."""
    open_gap = sc.Scenario(upstream_service_level=0.99, fix_coverage_gap=False)
    closed = sc.Scenario(upstream_service_level=0.99, fix_coverage_gap=True)

    blank = nodes["eisbe"].fillna(0.0) <= 0
    assert blank.sum() == 36, "the coverage gap changed size"

    with_gap = sc.safety_stock(nodes, open_gap)
    without = sc.safety_stock(nodes, closed)

    assert with_gap[blank].sum() == pytest.approx(0.0, abs=1e-9)
    assert without[blank].sum() > 0
    # Everything outside the gap is untouched by the toggle.
    pd.testing.assert_series_equal(with_gap[~blank], without[~blank])


def test_fixing_the_gap_is_cheap(nodes):
    """The point of the finding: the fix costs little and lifts the ceiling.

    If closing the gap were expensive the argument would be ordinary. It is
    worth stating precisely because it is not.
    """
    open_gap = sc.evaluate(nodes, sc.Scenario(upstream_service_level=0.50,
                                              fix_coverage_gap=False))
    closed = sc.evaluate(nodes, sc.Scenario(upstream_service_level=0.50,
                                            fix_coverage_gap=True))
    cost = closed["avg_inventory_eur"].sum() - open_gap["avg_inventory_eur"].sum()
    assert 0 < cost < 0.25e6


def test_smaller_lots_mean_less_cycle_stock(nodes):
    """The lot-size slider has to move cycle stock, since that is the risk.

    Upstream stages survive with no safety stock because cycle stock protects
    them. A lot-size reduction programme erodes exactly that, which is why the
    slider exists and why the limitation is documented.
    """
    full = sc.cycle_stock(nodes, sc.Scenario(lot_size_multiplier=1.0))
    quarter = sc.cycle_stock(nodes, sc.Scenario(lot_size_multiplier=0.25))
    assert quarter.sum() < full.sum()


def test_storage_rates_drive_the_placement_argument(nodes):
    """Holding cost must respond to the warehouse rate, not just the interest.

    The documented sensitivity is that storage dominates capital for bulky
    finished goods. Charging nothing per pallet has to collapse the spread
    between echelons -- if it does not, the placement argument is not actually
    resting on what the study says it rests on.
    """
    default = sc.Scenario()
    free_storage = sc.Scenario(storage_rates={k: 0.0 for k in default.storage_rates})

    def spread(scenario):
        priced = sc.evaluate(nodes, scenario)
        rate = (priced.groupby("echelon")["holding_cost_eur_year"].sum()
                / priced.groupby("echelon")["avg_inventory_eur"].sum())
        return rate.max() / rate.min()

    assert spread(default) > 2.0
    assert spread(free_storage) < 1.6


def test_fill_rate_is_interpolated_never_extrapolated(nodes):
    """A fill rate outside the simulated range is clamped, not guessed.

    The app recomputes euros but cannot recompute service. Rather than let a
    slider imply a simulated result that was never simulated, values outside
    the sweep are pinned to its edges.
    """
    sweep = sc.load_upstream_sweep()
    lowest = sweep["upstream_service_level"].min()
    highest = sweep["upstream_service_level"].max()

    assert sc.interpolated_fill_rate(sweep, 0.0) == pytest.approx(
        sc.interpolated_fill_rate(sweep, lowest))
    assert sc.interpolated_fill_rate(sweep, 1.0) == pytest.approx(
        sc.interpolated_fill_rate(sweep, highest))

    assert sc.is_simulated_point(sweep, lowest)
    assert not sc.is_simulated_point(sweep, 0.6234)


def test_by_echelon_keeps_the_networks_own_order(nodes):
    """Upstream to downstream, always -- a chart of a chain that is out of
    order is harder to read than no chart."""
    grid = sc.by_echelon(sc.evaluate(nodes, sc.recommended()))
    assert list(grid.index) == [sc.ECHELON_LABEL[e] for e in sc.ECHELON_ORDER]
    assert grid.loc["Concentrate works", "safety_stock_eur"] == pytest.approx(0.0)
    assert grid.loc["Regional DCs", "safety_stock_eur"] > 0


def test_compare_reports_a_release_against_today(nodes):
    released = sc.compare(nodes, sc.recommended())
    assert released["capital_today"] > released["capital_scenario"]
    assert released["capital_released"] == pytest.approx(
        released["capital_today"] - released["capital_scenario"])
    assert released["holding_saved"] > 0
