"""
Tests for the extract layer.

The interesting ones are not the unit tests on parsing helpers but the
reconstruction tests: data/interim/ground_truth_nodes.csv records what the
simulation actually did, and the extract layer is never allowed to see it. If
the cleaned demand history matches the truth within tolerance, the cleaning is
right. If somebody later breaks the reversal netting or the movement-type
filter, these tests fail loudly instead of quietly shifting every safety stock.

Run:  python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg
from src.extract import canonical_matnr, parse_de_decimal


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def interim() -> dict[str, pd.DataFrame]:
    missing = [
        n for n in ("material_plant", "demand_daily", "movements", "materials")
        if not (cfg.DATA_INTERIM / f"{n}.parquet").exists()
    ]
    if missing:
        pytest.skip(f"run `python -m src.extract` first (missing: {', '.join(missing)})")
    return {
        n: pd.read_parquet(cfg.DATA_INTERIM / f"{n}.parquet")
        for n in ("material_plant", "demand_daily", "movements", "materials", "bom", "plants")
    }


@pytest.fixture(scope="module")
def truth() -> pd.DataFrame:
    path = cfg.DATA_INTERIM / "ground_truth_nodes.csv"
    if not path.exists():
        pytest.skip("run `python -m src.generate_sap_data` first")
    return pd.read_csv(path, sep=";", dtype={"matnr": str, "werks": str})


# ---------------------------------------------------------------------------
# Parsing primitives
# ---------------------------------------------------------------------------


def test_alpha_conversion_strips_leading_zeros():
    s = pd.Series(["000000000030000013", "30000013", "  000000000010000017  "])
    assert canonical_matnr(s).tolist() == ["30000013", "30000013", "10000017"]


def test_alpha_conversion_leaves_alphanumeric_untouched():
    # Non-numeric material numbers are not ALPHA converted by SAP either.
    s = pd.Series(["ABC-001", "0RAW-9"])
    assert canonical_matnr(s).tolist() == ["ABC-001", "0RAW-9"]


def test_german_decimal_parsing():
    s = pd.Series(["15.689,000", "1.164,80", "196,000", "0,000", ""])
    got = parse_de_decimal(s)
    assert got.tolist()[:4] == [15689.0, 1164.80, 196.0, 0.0]
    assert pd.isna(got.iloc[4])


def test_german_decimal_parsing_is_not_naive():
    # The failure mode this guards against: '1.164,80' read as 1.164.
    assert parse_de_decimal(pd.Series(["1.164,80"])).iloc[0] == pytest.approx(1164.80)


# ---------------------------------------------------------------------------
# Structural integrity of the extract
# ---------------------------------------------------------------------------


def test_every_stocking_node_survives_the_extract(interim, truth):
    mp = interim["material_plant"]
    got = set(zip(mp["matnr"], mp["werks"]))
    expected = set(zip(truth["matnr"], truth["werks"]))
    assert expected - got == set(), "stocking nodes lost during extraction"


def test_no_duplicate_material_plant_rows(interim):
    mp = interim["material_plant"]
    assert not mp.duplicated(subset=["matnr", "werks"]).any()


def test_demand_is_never_negative(interim):
    assert (interim["demand_daily"]["demand_qty"] >= 0).all()


def test_demand_calendar_has_no_gaps(interim):
    d = interim["demand_daily"]
    sizes = d.groupby(["matnr", "werks"])["budat"].agg(["min", "max", "count"])
    expected = (sizes["max"] - sizes["min"]).dt.days + 1
    assert (sizes["count"] == expected).all(), "demand history has missing calendar days"


def test_all_movement_plants_are_known(interim):
    known = set(interim["plants"]["werks"])
    assert set(interim["movements"]["werks"]) <= known


def test_no_orphan_materials_remain(interim):
    known = set(interim["materials"]["matnr"])
    assert set(interim["movements"]["matnr"]) <= known


# ---------------------------------------------------------------------------
# Reconstruction against the simulated truth
# ---------------------------------------------------------------------------


def test_maintained_safety_stock_is_read_back_exactly(interim, truth):
    mp = interim["material_plant"].merge(truth, on=["matnr", "werks"], suffixes=("", "_true"))
    assert len(mp) == len(truth)
    np.testing.assert_allclose(mp["eisbe"], mp["eisbe_true"], rtol=0, atol=1e-6)


def test_planned_lead_time_matches_the_master_data(interim, truth):
    """PLIFZ or DZEIT plus WEBAZ must reproduce the planned lead time, except
    where the master data was never maintained and had to be imputed."""
    mp = interim["material_plant"].merge(truth, on=["matnr", "werks"], suffixes=("", "_true"))
    clean = mp[~mp["lt_imputed"]]
    # The extract adds the goods receipt processing time, the truth does not.
    assert (clean["planned_lt_days"] - clean["webaz"] == clean["lt_plan"]).all()


def _observed_means(interim) -> pd.DataFrame:
    return (
        interim["demand_daily"]
        .groupby(["matnr", "werks"], as_index=False)["demand_qty"]
        .mean()
        .rename(columns={"demand_qty": "mean_observed"})
    )


def test_demand_history_reconstructs_posted_movements(interim, truth):
    """The heart of it: cleaned demand must match what was actually posted.

    The benchmark is `mean_daily_issued`, not `mean_daily_demand` -- see
    test_erp_history_understates_true_demand for why those differ. If the
    reversal netting or the movement-type filter is broken, this drifts
    upwards immediately.
    """
    cmp = truth.merge(_observed_means(interim), on=["matnr", "werks"], how="left")
    cmp = cmp[cmp["mean_daily_issued"] > 0.5]  # ignore near-zero movers
    cmp["rel_err"] = (cmp["mean_observed"] - cmp["mean_daily_issued"]).abs() / cmp["mean_daily_issued"]

    median_err = cmp["rel_err"].median()
    assert median_err < 0.02, f"median reconstruction error {median_err:.3%} is too high"
    assert cmp["rel_err"].quantile(0.95) < 0.10


def test_erp_history_understates_true_demand(interim, truth):
    """Lost sales leave no trace in SAP.

    A customer order that could not be served never becomes a goods movement,
    so the demand history in any ERP system is a censored observation of real
    demand -- biased low, and biased low exactly where service was worst. This
    is a documented limitation of the whole case study, not a defect to fix,
    and it is asserted here so it cannot be quietly forgotten downstream.
    """
    cmp = truth.merge(_observed_means(interim), on=["matnr", "werks"], how="left")
    dc = cmp[(cmp["echelon"] == "DC") & (cmp["mean_daily_demand"] > 0.5)]

    understated = (dc["mean_observed"] < dc["mean_daily_demand"]).mean()
    assert understated > 0.7, "expected the ERP history to sit below true demand at most DCs"

    gap = 1 - dc["mean_observed"].sum() / dc["mean_daily_demand"].sum()
    assert 0.005 < gap < 0.06, f"censoring gap {gap:.2%} is outside the plausible range"


def test_total_demand_value_is_plausible(interim):
    d = interim["demand_daily"]
    assert d["demand_value_eur"].sum() > 0
    assert d["budat"].min() >= pd.Timestamp(cfg.HISTORY_START)


def test_filters_actually_matter(interim):
    """Guard against the filters being quietly removed.

    Non-demand movements and cancelled documents are a small share of the rows
    but they are not zero. If this ever measures 0.0 the filters have stopped
    doing anything and the reconstruction test above would pass for the wrong
    reason.
    """
    mv = interim["movements"]
    non_demand_issues = mv[(~mv["bwart"].isin(cfg.DEMAND_BWART)) & (mv["signed_qty"] < 0)]
    assert len(non_demand_issues) > 0, "no non-demand issues left to filter -- filter is a no-op"

    demand_issues = mv[mv["bwart"].isin(cfg.DEMAND_BWART)]
    share = non_demand_issues["qty"].sum() / demand_issues["qty"].sum()
    assert share > 0.0001, "non-demand volume is negligible; the test data lost its noise"


def test_bom_covers_every_finished_good(interim):
    bom = interim["bom"]
    mp = interim["material_plant"].merge(interim["materials"], on="matnr")
    fg_nodes = mp[(mp["mtart"] == "FERT") & (mp["beskz"] == "E")]
    produced = set(zip(fg_nodes["matnr"], fg_nodes["werks"]))
    with_bom = set(zip(bom["matnr"], bom["werks"]))
    assert produced <= with_bom, "a produced finished good has no bill of material"


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------


def test_umlauts_survive_the_cp1252_round_trip(interim):
    """T001W and MAKT are cp1252, as DACH SAP exports are.

    Read as UTF-8 they would come back as mojibake rather than raise, so this
    asserts the actual code points rather than eyeballing the output -- which is
    unreliable anyway on a cp1252 console.
    """
    cities = set(interim["plants"]["city"])
    assert "Köln" in cities
    assert "München" in cities
    assert not any("�" in c for c in cities), "replacement characters in plant names"

    names = interim["materials"]["name_de"].dropna()
    assert names.str.contains("Träger").any()
    assert not names.str.contains("�").any(), "replacement characters in material names"


def test_dead_master_data_is_reported_not_silently_dropped(interim):
    """Materials that exist in MARA but never move.

    The mirror of the orphan-movement case, and a real finding: somebody is
    still maintaining master data for items nothing consumes.
    """
    known = set(interim["materials"]["matnr"])
    moving = set(interim["movements"]["matnr"])
    dead = known - moving
    assert len(dead) > 0
    assert dead.isdisjoint(set(interim["material_plant"]["matnr"])), \
        "a material with no movements should not appear as a stocking node"
