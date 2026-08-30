"""
Tests for the single-echelon baseline.

Two jobs here. The first is arithmetic: the safety-stock formulae must be
correct and must degrade to each other in the right limits. The second is
protecting the findings -- the ladder's direction-of-effect by echelon is a
claim the case study makes in writing, and a silent change to it would make the
write-up wrong rather than merely stale.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg
from src.policy_baseline import (
    VARIANTS,
    build_baselines,
    cycle_stock,
    implied_service_levels,
    reconcile_with_simulation,
    safety_stock_measured,
    safety_stock_sqrt_rule,
    safety_stock_with_lt_variance,
)


@pytest.fixture(scope="module")
def stats() -> pd.DataFrame:
    path = cfg.DATA_INTERIM / "demand_stats.parquet"
    mp_path = cfg.DATA_INTERIM / "material_plant.parquet"
    if not path.exists() or not mp_path.exists():
        pytest.skip("run `python run_pipeline.py` first")
    stats = pd.read_parquet(path)
    mp = pd.read_parquet(mp_path)
    stats = stats.merge(mp[["matnr", "werks", "bstrf"]], on=["matnr", "werks"], how="left")

    # `run_baseline` attaches the per-node holding cost before building the
    # ladder; the fixture has to do the same or the variants cannot be costed.
    from src.holding_cost import attach_to_nodes

    costed = attach_to_nodes(mp, pd.read_parquet(cfg.DATA_INTERIM / "materials.parquet"),
                             pd.read_parquet(cfg.DATA_INTERIM / "plants.parquet"))
    return stats.merge(costed[["matnr", "werks", "holding_cost_unit_year",
                               "holding_rate_implied"]], on=["matnr", "werks"], how="left")


@pytest.fixture(scope="module")
def baselines(stats) -> pd.DataFrame:
    return build_baselines(stats)


# ---------------------------------------------------------------------------
# The formulae
# ---------------------------------------------------------------------------


def test_sqrt_rule_matches_hand_calculation():
    """The original exercise: z=1.65, sigma=20, lead time 3 days."""
    z = float(norm.ppf(0.95))
    got = safety_stock_sqrt_rule(pd.Series([20.0]), pd.Series([3]), z).iloc[0]
    assert got == pytest.approx(1.6449 * 20 * np.sqrt(3), rel=1e-3)


def test_lead_time_variance_formula_reduces_to_the_sqrt_rule():
    """With a perfectly reliable supplier the extra term must vanish."""
    z = 1.96
    sigma_d, mean_d, interval = pd.Series([20.0]), pd.Series([100.0]), pd.Series([10])
    plain = safety_stock_sqrt_rule(sigma_d, interval, z).iloc[0]
    with_var = safety_stock_with_lt_variance(
        sigma_d, mean_d, interval, pd.Series([0.0]), z).iloc[0]
    assert with_var == pytest.approx(plain)


def test_lead_time_variance_increases_safety_stock():
    z = 1.96
    args = (pd.Series([20.0]), pd.Series([100.0]), pd.Series([10]))
    reliable = safety_stock_with_lt_variance(*args, pd.Series([0.0]), z).iloc[0]
    unreliable = safety_stock_with_lt_variance(*args, pd.Series([3.0]), z).iloc[0]
    assert unreliable > reliable


def test_measured_formula_uses_the_measured_spread():
    """If measured variability is lower than the scaled one, so is the stock."""
    z = 1.96
    mean_d, sigma_lt_days = pd.Series([100.0]), pd.Series([0.0])
    low = safety_stock_measured(pd.Series([50.0]), mean_d, sigma_lt_days, z).iloc[0]
    high = safety_stock_measured(pd.Series([80.0]), mean_d, sigma_lt_days, z).iloc[0]
    assert low < high
    assert low == pytest.approx(z * 50.0)


def test_safety_stock_rises_with_the_service_level(stats):
    low = build_baselines(stats, service_level=0.90)
    high = build_baselines(stats, service_level=0.99)
    for variant in ("TEXTBOOK_SQRT", "TEXTBOOK_LT_VAR", "MEASURED_SIGMA"):
        a = low[low["variant"] == variant]["safety_stock_eur"].sum()
        b = high[high["variant"] == variant]["safety_stock_eur"].sum()
        assert b > a


def test_as_maintained_ignores_the_service_level(stats):
    """EISBE is whatever was typed in; no target changes it."""
    a = build_baselines(stats, service_level=0.90)
    b = build_baselines(stats, service_level=0.99)
    a = a[a["variant"] == "AS_MAINTAINED"]["safety_stock"].sum()
    b = b[b["variant"] == "AS_MAINTAINED"]["safety_stock"].sum()
    assert a == pytest.approx(b)


# ---------------------------------------------------------------------------
# Cycle stock
# ---------------------------------------------------------------------------


def test_cycle_stock_has_both_components():
    got = cycle_stock(pd.Series([100.0]), pd.Series([7]), pd.Series([2100.0]))
    assert got["review_cycle_stock"].iloc[0] == pytest.approx(350.0)   # mu*R/2
    assert got["lot_rounding_stock"].iloc[0] == pytest.approx(1050.0)  # Q/2


def test_lot_rounding_never_below_review_demand():
    """With no rounding value maintained, the order is a review period's demand."""
    got = cycle_stock(pd.Series([100.0]), pd.Series([7]), pd.Series([0.0]))
    assert got["lot_rounding_stock"].iloc[0] == pytest.approx(350.0)


def test_cycle_stock_is_independent_of_the_safety_stock_variant(baselines):
    per_variant = baselines.groupby("variant")["cycle_stock_eur"].sum()
    assert per_variant.nunique() == 1


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------


def test_every_node_appears_in_every_variant(baselines):
    counts = baselines.groupby("variant").size()
    assert counts.nunique() == 1
    assert set(baselines["variant"]) == set(VARIANTS)


def test_no_negative_safety_stock(baselines):
    assert (baselines["safety_stock"] >= 0).all()


def test_inventory_value_is_quantity_times_price(baselines):
    expected = baselines["avg_inventory"] * baselines["price_eur"]
    np.testing.assert_allclose(baselines["avg_inventory_eur"], expected, rtol=1e-9)


# ---------------------------------------------------------------------------
# Implied service levels
# ---------------------------------------------------------------------------


def test_zero_safety_stock_implies_fifty_percent_service(stats):
    implied = implied_service_levels(stats)
    none_held = implied[implied["eisbe"].fillna(0) == 0]
    assert len(none_held) > 10
    assert none_held["service_level_implied"].max() == pytest.approx(0.5)


def test_maintained_service_levels_are_wildly_inconsistent(stats):
    """The finding: a flat 97.5% policy is stated, and not what is running.

    If this ever tightens up, the maintained data has changed and the write-up
    claiming inconsistency needs to change with it.
    """
    implied = implied_service_levels(stats)
    sl = implied[implied["mean_calendar_day"] > 0.5]["service_level_implied"].dropna()
    assert sl.quantile(0.10) < 0.80
    assert sl.quantile(0.90) > 0.999


# ---------------------------------------------------------------------------
# Reconciliation against the simulation
# ---------------------------------------------------------------------------


def test_analytic_model_reproduces_observed_dc_inventory(baselines):
    """The DCs have no order backlog, so the inventory model is testable there
    in isolation. It must be close to exact -- this is what validates the
    formula that every other number is built on."""
    r = reconcile_with_simulation(baselines)
    if r is None:
        pytest.skip("ground truth not available")
    dc = r[r["echelon"] == cfg.ECHELON_DC]
    err = dc["modelled_eur"].sum() / dc["observed_eur"].sum() - 1
    assert abs(err) < 0.05, f"DC inventory model is off by {err:.1%}"


def test_analytic_model_is_conservative_overall(baselines):
    """Upstream the model runs light because lumpy order streams overshoot the
    order-up-to level. The bias is known, bounded and one-directional; this
    pins it so it cannot drift without being noticed."""
    r = reconcile_with_simulation(baselines)
    if r is None:
        pytest.skip("ground truth not available")
    err = r["modelled_eur"].sum() / r["observed_eur"].sum() - 1
    assert -0.10 < err <= 0.0, f"reconciliation error {err:.1%} outside the expected band"


# ---------------------------------------------------------------------------
# The findings the write-up depends on
# ---------------------------------------------------------------------------


def test_measuring_variability_cuts_stock_upstream_and_raises_it_at_the_dcs(baselines):
    """Milestone 2's headline, carried into euros.

    The square-root rule understates real variability at the customer-facing
    nodes and overstates it upstream, so doing the arithmetic properly must move
    stock in opposite directions at the two ends of the network. The whole
    argument for a network-wide method rests on this, so it is asserted rather
    than assumed.
    """
    pivot = baselines.pivot_table(index="echelon", columns="variant",
                                  values="safety_stock_eur", aggfunc="sum")
    dc = pivot.loc[cfg.ECHELON_DC]
    assert dc["MEASURED_SIGMA"] > dc["TEXTBOOK_SQRT"], "DCs should need more, not less"

    for echelon in (cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL):
        row = pivot.loc[echelon]
        assert row["MEASURED_SIGMA"] < row["TEXTBOOK_SQRT"], f"{echelon} should need less"


def test_the_best_single_echelon_answer_still_holds_substantial_stock(baselines):
    """Guards against milestone 4 later claiming credit for this milestone's win.

    MEASURED_SIGMA is the benchmark multi-echelon has to beat. It must be a
    genuine, non-trivial policy -- not a degenerate near-zero one that would
    make any later comparison look flattering.
    """
    measured = baselines[baselines["variant"] == "MEASURED_SIGMA"]
    total = measured["safety_stock_eur"].sum()
    assert total > 2_000_000
    assert (measured["safety_stock"] > 0).mean() > 0.9


# ---------------------------------------------------------------------------
# The customer commitment
# ---------------------------------------------------------------------------


def test_baseline_plans_the_dcs_at_the_customer_commitment(stats):
    """The DC service level must be the pinned commitment, not a local choice.

    Milestone 4 holds the same figure at the DCs and derives the upstream ones.
    If these two ever diverge, the comparison stops measuring stock placement
    and starts measuring a change in the customer promise.
    """
    base = build_baselines(stats)
    dc = base[(base["echelon"] == cfg.ECHELON_DC) & (base["variant"] != "AS_MAINTAINED")]
    assert (dc["service_level_target"] == cfg.CUSTOMER_SERVICE_LEVEL).all()


def test_formula_rungs_apply_one_flat_target_everywhere(stats):
    """Single-echelon planning has no mechanism to differentiate by location.

    This is the limitation multi-echelon exists to remove, so the formula rungs
    have to actually exhibit it rather than quietly borrowing the answer. The
    judgement rung is the deliberate exception: it differentiates by hand, which
    is why it needs its own caveat.
    """
    base = build_baselines(stats)
    differentiated = ["AS_MAINTAINED", "JUDGEMENT_PROFILE", "DC_BUFFERED"]
    flat = base[~base["variant"].isin(differentiated)]
    assert flat["service_level_target"].nunique() == 1


def test_only_the_judgement_rung_differentiates_by_echelon(stats):
    base = build_baselines(stats)
    for variant in ("JUDGEMENT_PROFILE", "DC_BUFFERED"):
        judged = base[base["variant"] == variant]
        assert judged["service_level_target"].nunique() > 1


def test_raising_the_commitment_costs_stock_everywhere(stats):
    """Sanity on the direction of the lever the client actually controls."""
    at_97 = build_baselines(stats, service_level=0.975)
    at_99 = build_baselines(stats, service_level=0.99)
    for variant in ("TEXTBOOK_SQRT", "MEASURED_SIGMA"):
        lo = at_97[at_97["variant"] == variant]["safety_stock_eur"].sum()
        hi = at_99[at_99["variant"] == variant]["safety_stock_eur"].sum()
        assert hi > lo * 1.1, f"{variant}: 97.5% -> 99% should cost meaningfully more"


# ---------------------------------------------------------------------------
# The judgement profile -- the objection multi-echelon has to answer
# ---------------------------------------------------------------------------


def test_judgement_profile_leaves_customer_facing_stock_untouched(baselines):
    """Lowering upstream targets must not touch the DCs.

    This is the structural proof that the customer commitment is pinned: the
    judgement rung differs from the one above it only upstream, so the
    customer-facing safety stock is identical to the euro.
    """
    pivot = baselines.pivot_table(index="echelon", columns="variant",
                                  values="safety_stock_eur", aggfunc="sum")
    dc = pivot.loc[cfg.ECHELON_DC]
    assert dc["JUDGEMENT_PROFILE"] == pytest.approx(dc["MEASURED_SIGMA"])


def test_judgement_profile_only_reduces_upstream(baselines):
    pivot = baselines.pivot_table(index="echelon", columns="variant",
                                  values="safety_stock_eur", aggfunc="sum")
    for echelon in (cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL):
        row = pivot.loc[echelon]
        assert row["JUDGEMENT_PROFILE"] < row["MEASURED_SIGMA"]


def test_lowering_upstream_targets_gets_progressively_cheaper(baselines):
    """The judgement profile is not the end of the road it starts down.

    If lowering the upstream service level to 95% costs the customer nothing,
    the obvious next question is why stop at 95%. `DC_BUFFERED` takes it to the
    limit -- no upstream safety stock at all -- and milestone 5 measures what
    that actually costs in service. It turns out to be almost nothing, which is
    why this ordering matters enough to assert.
    """
    totals = baselines.groupby("variant")["safety_stock_eur"].sum()
    assert totals["DC_BUFFERED"] < totals["JUDGEMENT_PROFILE"] < totals["MEASURED_SIGMA"]
    assert totals["DC_BUFFERED"] == totals.min()


def test_dc_buffered_holds_nothing_upstream_and_the_full_buffer_at_the_dcs(baselines):
    """The shape of the policy, which is the whole point of it."""
    rows = baselines[baselines["variant"] == "DC_BUFFERED"]
    upstream = rows[rows["echelon"] != cfg.ECHELON_DC]
    assert upstream["safety_stock"].sum() == pytest.approx(0.0)

    dc = rows[rows["echelon"] == cfg.ECHELON_DC]["safety_stock_eur"].sum()
    measured_dc = baselines[(baselines["variant"] == "MEASURED_SIGMA")
                            & (baselines["echelon"] == cfg.ECHELON_DC)]["safety_stock_eur"].sum()
    assert dc == pytest.approx(measured_dc), "the customer buffer must be untouched"


def test_judgement_profile_targets_are_recorded_per_echelon(baselines):
    """The per-echelon target must be stored, not just implied by the stock.

    Milestone 5 needs it to check the realised service against what each
    location was actually planned for.
    """
    rows = baselines[baselines["variant"] == "JUDGEMENT_PROFILE"]
    by_echelon = rows.groupby("echelon")["service_level_target"].nunique()
    assert (by_echelon == 1).all()
    dc = rows[rows["echelon"] == cfg.ECHELON_DC]["service_level_target"].iloc[0]
    assert dc == pytest.approx(cfg.CUSTOMER_SERVICE_LEVEL)
    upstream = rows[rows["echelon"] == cfg.ECHELON_CENTRAL]["service_level_target"].iloc[0]
    assert upstream < cfg.CUSTOMER_SERVICE_LEVEL


def test_the_judgement_caveat_is_documented():
    """The cheapest number on the page must never travel without its warning."""
    from src.policy_baseline import judgement_profile_caveat

    text = judgement_profile_caveat()
    assert "contradict" in text
    assert "multi-echelon" in text
