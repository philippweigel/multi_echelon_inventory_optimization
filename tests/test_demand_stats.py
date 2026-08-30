"""
Tests for the demand statistics, classification and lead-time measurement.

The classification tests use hand-built series with known properties, so a
regression in the cut-offs or in the time basis fails immediately rather than
quietly reshaping the segmentation. The measurement tests check the derived
lead times against the ground truth the simulation recorded.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg
from src.demand_stats import (
    ADI_CUTOFF,
    CV2_CUTOFF,
    add_abc_xyz,
    classify_syntetos_boylan,
    working_day_statistics,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def stats() -> pd.DataFrame:
    path = cfg.DATA_INTERIM / "demand_stats.parquet"
    if not path.exists():
        pytest.skip("run `python -m src.demand_stats` first")
    return pd.read_parquet(path)


@pytest.fixture(scope="module")
def lead_times() -> pd.DataFrame:
    path = cfg.DATA_INTERIM / "lead_time_stats.parquet"
    if not path.exists():
        pytest.skip("run `python -m src.demand_stats` first")
    return pd.read_parquet(path)


@pytest.fixture(scope="module")
def truth() -> pd.DataFrame:
    path = cfg.DATA_INTERIM / "ground_truth_nodes.csv"
    if not path.exists():
        pytest.skip("run `python -m src.generate_sap_data` first")
    return pd.read_csv(path, sep=";", dtype={"matnr": str, "werks": str})


def _series(values, matnr: str = "1", werks: str = "X") -> pd.DataFrame:
    """Build a demand_daily frame of working days only, for classification tests."""
    dates = pd.bdate_range("2024-01-01", periods=len(values))
    return pd.DataFrame(
        {
            "matnr": matnr,
            "werks": werks,
            "budat": dates,
            "demand_qty": values,
            "demand_value_eur": np.asarray(values, dtype=float),
            "is_working_day": True,
        }
    )


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def test_smooth_demand_is_classified_smooth():
    rng = np.random.default_rng(0)
    values = np.round(rng.normal(100, 8, 260)).clip(1)
    got = classify_syntetos_boylan(working_day_statistics(_series(values)))
    assert got["demand_class"].iloc[0] == "SMOOTH"


def test_intermittent_demand_is_classified_intermittent():
    # Demand every fourth day, always the same size: high ADI, low size variation.
    values = [100.0 if i % 4 == 0 else 0.0 for i in range(260)]
    got = classify_syntetos_boylan(working_day_statistics(_series(values)))
    row = got.iloc[0]
    assert row["adi"] == pytest.approx(4.0)
    assert row["demand_class"] == "INTERMITTENT"


def test_lumpy_demand_is_classified_lumpy():
    # Sporadic and wildly varying in size.
    rng = np.random.default_rng(3)
    values = rng.choice([0.0, 0.0, 0.0, 5.0, 400.0], size=260)
    got = classify_syntetos_boylan(working_day_statistics(_series(values)))
    row = got.iloc[0]
    assert row["adi"] >= ADI_CUTOFF
    assert row["cv2_sizes"] >= CV2_CUTOFF
    assert row["demand_class"] == "LUMPY"


def test_erratic_demand_is_classified_erratic():
    # Demand nearly every day, but the size swings hard.
    rng = np.random.default_rng(5)
    values = np.round(rng.gamma(0.9, 140, 260)).clip(1)
    got = classify_syntetos_boylan(working_day_statistics(_series(values)))
    row = got.iloc[0]
    assert row["adi"] < ADI_CUTOFF
    assert row["demand_class"] == "ERRATIC"


def test_adi_is_scale_invariant():
    """Doubling every quantity must not change how intermittent the item is."""
    values = [0.0, 0.0, 50.0, 0.0, 120.0] * 52
    a = working_day_statistics(_series(values))["adi"].iloc[0]
    b = working_day_statistics(_series([2 * v for v in values]))["adi"].iloc[0]
    assert a == pytest.approx(b)


# ---------------------------------------------------------------------------
# Time basis
# ---------------------------------------------------------------------------


def test_statistics_use_working_days_only(stats):
    """The working-day mean must exceed the calendar mean by roughly 7/5.

    If this ever collapses towards 1.0, weekends have crept back into the basis
    and every mean is understated by about 28%.
    """
    live = stats[stats["mean_calendar_day"] > 0.5]
    ratio = (live["mean_working_day"] / live["mean_calendar_day"]).median()
    assert 1.25 < ratio < 1.45, f"working/calendar ratio {ratio:.2f} -- wrong time basis"


def test_no_node_is_classified_unknown(stats):
    assert (stats["demand_class"] == "UNKNOWN").sum() == 0


# ---------------------------------------------------------------------------
# The bullwhip claim
# ---------------------------------------------------------------------------


def test_customer_demand_is_mostly_continuous(stats):
    dc = stats[stats["echelon"] == cfg.ECHELON_DC]
    continuous = dc["demand_class"].isin(["SMOOTH", "ERRATIC"]).mean()
    assert continuous > 0.7, "customer-facing demand should be mostly continuous"


def test_upstream_demand_is_mostly_intermittent(stats):
    """Guards the bullwhip statement in the write-up.

    Upstream nodes see order batches, not customer demand. If this ever flips,
    the claim that batch ordering creates the intermittency is no longer
    supported by the data and the narrative has to change with it.
    """
    upstream = stats[stats["echelon"] != cfg.ECHELON_DC]
    intermittent = upstream["demand_class"].isin(["INTERMITTENT", "LUMPY"]).mean()
    assert intermittent > 0.9


# ---------------------------------------------------------------------------
# ABC / XYZ
# ---------------------------------------------------------------------------


def test_abc_is_ranked_within_echelon(stats):
    """Every echelon must contain its own A items.

    Ranking across the whole network would put all the DCs in class C, because
    the same beverage is counted again upstream at a higher unit value.
    """
    for echelon, grp in stats.groupby("echelon"):
        assert (grp["abc"] == "A").any(), f"{echelon} has no A items"


def test_abc_cumulative_share_is_monotonic_within_echelon(stats):
    for _, grp in stats.groupby("echelon"):
        ordered = grp.sort_values("total_value_eur", ascending=False)["value_cum_share"]
        assert ordered.is_monotonic_increasing
        assert ordered.iloc[-1] == pytest.approx(1.0, abs=1e-6)


def test_abc_xyz_is_the_concatenation():
    frame = pd.DataFrame(
        {
            "echelon": ["DC"] * 3,
            "total_value_eur": [100.0, 50.0, 10.0],
            "cv_working_day": [0.2, 0.8, 2.0],
        }
    )
    got = add_abc_xyz(frame)
    assert got["xyz"].tolist() == ["X", "Y", "Z"]
    assert (got["abc_xyz"] == got["abc"] + got["xyz"]).all()


# ---------------------------------------------------------------------------
# Protection interval
# ---------------------------------------------------------------------------


def test_protection_interval_is_lead_time_plus_review(stats):
    expected = stats["planned_lt_days"] + stats["review_days"]
    assert (stats["protection_interval_days"] == expected).all()


def test_empirical_variability_is_measured_for_most_nodes(stats):
    measured = stats["sigma_lt_empirical"].notna().mean()
    assert measured > 0.95, "protection-interval variability is missing for too many nodes"


def test_sqrt_rule_disagrees_with_measurement(stats):
    """The square-root rule assumes day-to-day independence, which is false here.

    This asserts the disagreement is real and material -- it is one of the
    findings the case study reports. If it ever collapses to 1.0 the empirical
    measurement has silently stopped doing anything.
    """
    ratio = stats["sqrt_rule_vs_empirical"].replace([np.inf, -np.inf], np.nan).dropna()
    assert len(ratio) > 100
    assert abs(ratio.median() - 1.0) > 0.05, "rule and measurement agree suspiciously well"


def test_forecast_error_is_not_worse_than_raw_variability_at_dcs(stats):
    """A forecast cannot make things worse on average.

    At the customer-facing nodes, where demand has a predictable weekly and
    seasonal shape, the error of even a naive trailing forecast should sit at
    or below the raw spread.
    """
    dc = stats[stats["echelon"] == cfg.ECHELON_DC]
    prem = dc["seasonality_premium"].replace([np.inf, -np.inf], np.nan).dropna()
    assert prem.median() >= 0.98


# ---------------------------------------------------------------------------
# Lead times measured from documents
# ---------------------------------------------------------------------------


def test_lead_times_are_non_negative(lead_times):
    assert (lead_times["lt_actual_mean"] >= 0).all()
    assert (lead_times["lt_actual_std"] >= 0).all()


def test_all_three_supply_types_are_measured(lead_times):
    assert set(lead_times["source"]) == {"STOCK_TRANSFER", "EXTERNAL_PO", "PRODUCTION"}


def test_production_lead_time_matches_the_simulated_truth(lead_times, truth):
    """Production lead time is derived by pairing component consumption against
    the goods receipt for the same production order. It must land on the value
    the simulation actually used."""
    prod = lead_times[lead_times["source"] == "PRODUCTION"]
    cmp = prod.merge(truth[["matnr", "werks", "lt_plan", "replenishment"]], on=["matnr", "werks"])
    cmp = cmp[cmp["replenishment"] == "PRODUCTION"]
    assert len(cmp) > 20
    err = (cmp["lt_actual_mean"] - cmp["lt_plan"]).abs()
    assert err.median() < 0.6, f"median production lead-time error {err.median():.2f} days"


def test_stock_transfer_lead_time_exceeds_pure_transit(lead_times):
    """Order-to-receipt has to be longer than the truck ride.

    The difference is the wait for the next shipping day, and it is exactly the
    part a planner forgets when setting PLIFZ to the transit time.
    """
    sto = lead_times[lead_times["source"] == "STOCK_TRANSFER"]
    transit_days = [d for d, _ in cfg.TRANSIT_DAYS.values()]
    assert sto["lt_actual_mean"].min() >= 1
    assert sto["lt_actual_mean"].median() > min(transit_days)
    assert sto["lt_actual_mean"].max() < max(transit_days) + 10


def test_lead_time_variability_is_not_maintained_anywhere(stats):
    """The point of measuring: MARC carries a planned lead time but no variance.

    Every node with measured orders must have a standard deviation available,
    because nothing in the master data provides one.
    """
    measured = stats[stats["orders_observed"].notna()]
    assert len(measured) > 150
    assert measured["lt_actual_std"].notna().all()
    assert (measured["lt_actual_std"] > 0).mean() > 0.8
