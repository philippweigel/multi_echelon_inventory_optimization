"""
Tests for the BI star schema and the EISBE worklist.

A star schema fails in ways that are invisible until somebody builds a report on
it: a fact row whose key resolves to nothing quietly disappears from every
visual, and a grain that is not unique silently doubles a total. Those are the
two failures worth testing hardest.

The worklist gets a different kind of scrutiny. It is the one output a person
acts on directly, so it has to reconcile exactly with the master data it claims
to be changing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg
from src.build_star_schema import RECOMMENDED_POLICY


def _read(name: str) -> pd.DataFrame:
    path = cfg.DATA_PROCESSED / f"{name}.parquet"
    if not path.exists():
        pytest.skip("run `python run_pipeline.py` first")
    return pd.read_parquet(path)


DIMENSIONS = ["dim_date", "dim_plant", "dim_material", "dim_policy", "dim_node"]
FACTS = ["fact_demand_daily", "fact_policy", "fact_simulation", "fact_service_curve"]


@pytest.fixture(scope="module")
def star() -> dict[str, pd.DataFrame]:
    names = DIMENSIONS + FACTS + ["fact_upstream_sweep", "export_eisbe_recommendation"]
    return {n: _read(n) for n in names}


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", DIMENSIONS)
def test_every_dimension_has_a_unique_non_null_key(star, name):
    dim = star[name]
    key = f"{name.removeprefix('dim_')}_key"
    assert key in dim.columns, f"{name} has no surrogate key"
    assert dim[key].notna().all()
    assert dim[key].is_unique
    assert dim[key].dtype.kind in "iu", "surrogate keys should be integers"


def test_facts_resolve_to_every_dimension_they_reference(star):
    """Referential integrity.

    A fact row whose key matches nothing does not raise an error in a BI tool --
    it silently vanishes from every visual built on that relationship. This is
    the failure mode most worth catching before a report is built.
    """
    dims = {
        "node_key": set(star["dim_node"]["node_key"]),
        "policy_key": set(star["dim_policy"]["policy_key"]),
        "date_key": set(star["dim_date"]["date_key"]),
    }
    for name in FACTS + ["fact_upstream_sweep"]:
        fact = star[name]
        for column, valid in dims.items():
            if column not in fact.columns:
                continue
            orphans = set(fact[column]) - valid
            assert not orphans, f"{name}.{column} has {len(orphans)} unresolvable keys"


def test_node_dimension_links_to_material_and_plant(star):
    node = star["dim_node"]
    assert set(node["material_key"]) <= set(star["dim_material"]["material_key"])
    assert set(node["plant_key"]) <= set(star["dim_plant"]["plant_key"])
    assert node["material_key"].notna().all()
    assert node["plant_key"].notna().all()


# ---------------------------------------------------------------------------
# Grain
# ---------------------------------------------------------------------------


def test_policy_fact_is_one_row_per_policy_and_node(star):
    fact = star["fact_policy"]
    assert not fact.duplicated(subset=["policy_key", "node_key"]).any()


def test_simulation_fact_is_one_row_per_policy_and_node(star):
    fact = star["fact_simulation"]
    assert not fact.duplicated(subset=["policy_key", "node_key"]).any()


def test_demand_fact_is_one_row_per_node_and_day(star):
    fact = star["fact_demand_daily"]
    assert not fact.duplicated(subset=["date_key", "node_key"]).any()


def test_service_curve_is_one_row_per_policy_and_multiplier(star):
    fact = star["fact_service_curve"]
    assert not fact.duplicated(subset=["policy_key", "safety_multiplier"]).any()


def test_every_node_appears_in_the_policy_fact(star):
    """A node missing from one policy would make that policy look cheaper."""
    nodes = set(star["dim_node"]["node_key"])
    counts = star["fact_policy"].groupby("policy_key")["node_key"].apply(set)
    for policy_key, covered in counts.items():
        assert covered == nodes, f"policy {policy_key} is missing nodes"


# ---------------------------------------------------------------------------
# The numbers survive the reshaping
# ---------------------------------------------------------------------------


def test_policy_fact_reconciles_with_the_analysis(star):
    """Reshaping into a star must not change a single euro."""
    baseline = pd.read_parquet(cfg.DATA_INTERIM / "baseline_policy.parquet")
    codes = star["dim_policy"].set_index("policy_key")["policy_code"]
    fact = star["fact_policy"].copy()
    fact["policy_code"] = fact["policy_key"].map(codes)

    source = baseline.groupby("variant")["safety_stock_eur"].sum()
    got = fact.groupby("policy_code")["safety_stock_eur"].sum()
    for variant, value in source.items():
        assert got[variant] == pytest.approx(value, rel=1e-9), f"{variant} does not reconcile"


def test_demand_fact_reconciles_with_the_history(star):
    demand = pd.read_parquet(cfg.DATA_INTERIM / "demand_daily.parquet")
    assert star["fact_demand_daily"]["demand_qty"].sum() == pytest.approx(
        demand["demand_qty"].sum(), rel=1e-9)


def test_exactly_one_policy_is_marked_recommended(star):
    dim = star["dim_policy"]
    assert dim["is_recommended"].sum() == 1
    assert dim.loc[dim["is_recommended"], "policy_code"].iloc[0] == RECOMMENDED_POLICY
    assert dim["is_current_state"].sum() == 1


# ---------------------------------------------------------------------------
# The worklist
# ---------------------------------------------------------------------------


def test_worklist_covers_every_stocking_node(star):
    assert len(star["export_eisbe_recommendation"]) == len(star["dim_node"])


def test_worklist_current_values_match_the_master_data(star):
    """The 'before' column has to be what is actually in MARC, or the whole
    document is untrustworthy the first time somebody spot-checks a row."""
    work = star["export_eisbe_recommendation"]
    marc = pd.read_parquet(cfg.DATA_INTERIM / "material_plant.parquet")
    merged = work.merge(marc[["matnr", "werks", "eisbe"]], on=["matnr", "werks"])
    assert len(merged) == len(work)
    np.testing.assert_allclose(merged["eisbe_current"], merged["eisbe"].fillna(0.0), atol=1e-6)


def test_worklist_arithmetic_is_internally_consistent(star):
    work = star["export_eisbe_recommendation"]
    expected = work["eisbe_recommended"] - work["eisbe_current"]
    np.testing.assert_allclose(work["change_units"], expected, atol=1e-6)
    assert work["cumulative_holding_saving_eur"].iloc[-1] == pytest.approx(
        work["holding_cost_change_eur_year"].sum())


def test_worklist_puts_the_service_ceiling_first(star):
    """Ranking by euro alone would bury the urgent records.

    The blank safety stocks at customer-facing locations are what cap the
    network's service level. They carry little money and have to be actioned
    before any of the reductions, so the worklist leads with them however small
    they are.
    """
    work = star["export_eisbe_recommendation"]
    assert work["priority"].is_monotonic_increasing
    assert work["action_order"].is_monotonic_increasing

    lead = work[work["action_order"] == 1]
    assert len(lead) > 0
    assert lead["priority"].max() < work["priority"].max()
    assert lead["action"].str.startswith("SET").all()


def test_worklist_also_offers_a_pure_value_ranking(star):
    """Nobody maintains 226 records by hand; the money order has to be there too."""
    work = star["export_eisbe_recommendation"]
    assert work["value_rank"].is_unique
    by_value = work.sort_values("value_rank").head(20)["holding_cost_change_eur_year"].sum()
    total = work["holding_cost_change_eur_year"].sum()
    assert by_value / total > 0.4, "the ranking is not concentrating value at the top"


def test_worklist_carries_the_padded_material_number(star):
    """A planner pastes this into SAP, where MATNR is 18 characters."""
    work = star["export_eisbe_recommendation"]
    assert (work["matnr_sap"].str.len() == 18).all()
    assert (work["matnr_sap"].str.lstrip("0") == work["matnr"]).all()


def test_every_action_label_is_recognised(star):
    work = star["export_eisbe_recommendation"]
    allowed = {"SET - blank today, buffer needed", "CONFIRM - blank today, none needed",
               "REMOVE - buffer moves downstream", "NO CHANGE", "INCREASE", "REDUCE"}
    assert set(work["action"]) <= allowed


def test_blank_records_are_split_by_whether_they_need_a_buffer(star):
    """The finding that caps the network's service level, made actionable.

    Records with no safety stock today fall into two groups that need opposite
    treatment: customer-facing ones must be set, upstream ones are correctly
    blank. Collapsing them into one number would hide the only urgent half.
    """
    work = star["export_eisbe_recommendation"]
    blank = work[work["is_unmaintained_today"]]
    assert len(blank) > 20

    to_set = blank[blank["action"].str.startswith("SET")]
    to_confirm = blank[blank["action"].str.startswith("CONFIRM")]
    assert len(to_set) > 0 and len(to_confirm) > 0
    assert len(to_set) + len(to_confirm) == len(blank)
    assert (to_set["echelon_label"] == "Regional DC").all(), \
        "the records that must be set should be the customer-facing ones"


def test_no_negative_safety_stock_is_recommended(star):
    work = star["export_eisbe_recommendation"]
    assert (work["eisbe_recommended"] >= 0).all()
    assert (work["eisbe_alternative"] >= 0).all()


# ---------------------------------------------------------------------------
# The three-scenario headline
# ---------------------------------------------------------------------------


def test_exactly_three_scenarios_carry_the_headline(star):
    """Eight policies is a research result, not a presentation.

    A stakeholder shown eight options asks which one is recommended before
    asking anything about inventory. Three carry the argument; the rest are
    supporting evidence.
    """
    dim = star["dim_policy"]
    headline = dim[dim["is_headline"]]
    assert len(headline) == 3
    assert set(headline["scenario_order"]) == {1, 2, 3}


def test_the_headline_scenarios_are_the_right_three(star):
    """Today, the best single-location answer, and the recommendation.

    The middle rung matters: without it the story is "we changed everything at
    once" rather than "here is what doing the arithmetic properly gets you, and
    here is what placement gets you on top".
    """
    dim = star["dim_policy"].set_index("policy_code")
    for code in ("AS_MAINTAINED", "MEASURED_SIGMA", RECOMMENDED_POLICY):
        assert dim.loc[code, "is_headline"], f"{code} should be a headline scenario"

    assert dim.loc["AS_MAINTAINED", "scenario_order"] == 1
    assert dim.loc[RECOMMENDED_POLICY, "scenario_order"] == 3


def test_the_recommendation_is_a_headline_scenario(star):
    dim = star["dim_policy"]
    recommended = dim[dim["is_recommended"]]
    assert recommended["is_headline"].all()


def test_the_guaranteed_service_method_is_not_promoted_to_the_headline(star):
    """It lost the bake-off, so presenting it as the answer would be wrong.

    It stays in the model as supporting evidence -- "we tested the textbook
    method and a simpler rule beat it" earns trust -- but a reader must not come
    away thinking it is the recommendation.
    """
    dim = star["dim_policy"].set_index("policy_code")
    for code in ("GSM_ORDER_SIGMA", "GSM_POOLED_SIGMA", "JUDGEMENT_PROFILE"):
        assert not dim.loc[code, "is_headline"], f"{code} should not be a headline scenario"


def test_scenario_label_sorts_unambiguously(star):
    """scenario_label is set to sort by scenario_order in the report, which
    requires the mapping between them to be one to one."""
    dim = star["dim_policy"]
    assert dim.groupby("scenario_label")["scenario_order"].nunique().eq(1).all()
    assert dim["scenario_label"].is_unique


def test_every_scenario_says_what_changes(star):
    dim = star["dim_policy"]
    assert dim["scenario_change"].notna().all()
    assert (dim["scenario_change"].str.len() > 20).all()
