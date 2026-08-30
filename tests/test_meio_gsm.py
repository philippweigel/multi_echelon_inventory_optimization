"""
Tests for the guaranteed-service optimisation.

The structural tests check the model is internally coherent -- the service-time
identity holds, decoupled stages hold nothing, committed stages stay committed.
The optimality test checks the dynamic programme against brute-force fixed
policies, which is what caught the original version pushing every buffer onto
the DCs. The topology test checks the network was derived correctly from the
extract, without ever consulting the generator that built it.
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
from src import meio_gsm as gsm


def _read(name: str) -> pd.DataFrame:
    path = cfg.DATA_INTERIM / f"{name}.parquet"
    if not path.exists():
        pytest.skip("run `python run_pipeline.py` first")
    return pd.read_parquet(path)


@pytest.fixture(scope="module")
def stages() -> dict[str, gsm.Stage]:
    built = gsm.build_stages(_read("material_plant"), _read("plants"),
                             _read("purchase_orders"), _read("bom"), _read("demand_stats"))
    gsm.attach_demand(built, _read("demand_daily"))
    return built


@pytest.fixture(scope="module")
def z() -> float:
    return float(norm.ppf(cfg.CUSTOMER_SERVICE_LEVEL))


@pytest.fixture(scope="module")
def solution(stages, z) -> gsm.Solution:
    return gsm.solve_network(stages, "POOLED", z)


@pytest.fixture(scope="module")
def policy() -> pd.DataFrame:
    return _read("meio_policy")


# ---------------------------------------------------------------------------
# The network, derived from the extract
# ---------------------------------------------------------------------------


def test_network_topology_matches_the_truth(stages):
    """The supply links are read out of the purchasing documents and the bill of
    material. They must reproduce the network the simulation actually ran, which
    the optimiser is never allowed to look at."""
    path = cfg.DATA_INTERIM / "ground_truth_nodes.csv"
    if not path.exists():
        pytest.skip("ground truth not available")
    truth = pd.read_csv(path, sep=";", dtype={"matnr": str, "werks": str})
    truth = truth[truth["supplier_key"].notna() & (truth["supplier_key"] != "")]

    checked = 0
    for row in truth.itertuples():
        key = f"{row.matnr}@{row.werks}"
        if key not in stages:
            continue
        assert stages[key].supplier_key == row.supplier_key, f"wrong supplier for {key}"
        checked += 1
    assert checked > 100, "too few links verified"


def test_every_stage_is_reachable_or_externally_supplied(stages):
    reachable: set[str] = set()

    def walk(key: str) -> None:
        if key in reachable:
            return
        reachable.add(key)
        for child in stages[key].customers:
            walk(child)

    for key, stage in stages.items():
        if stage.is_external_root:
            walk(key)
    assert reachable == set(stages), "some stages are unreachable from any supplier"


def test_the_network_is_a_tree(stages):
    """Each stage has at most one supplier, which is what makes the dynamic
    programme exact rather than a heuristic."""
    parents: dict[str, int] = {}
    for stage in stages.values():
        for child in stage.customers:
            parents[child] = parents.get(child, 0) + 1
    assert all(v == 1 for v in parents.values()), "a stage has more than one supplier"


# ---------------------------------------------------------------------------
# Internal coherence of the solution
# ---------------------------------------------------------------------------


def test_service_time_identity_holds(policy):
    expected = (policy["inbound_service_time"] + policy["lead_time_days"]
                - policy["service_time"])
    np.testing.assert_allclose(policy["net_replenishment_days"], expected)


def test_no_negative_net_replenishment_time(policy):
    assert (policy["net_replenishment_days"] >= 0).all()


def test_customer_facing_stages_promise_immediate_service(policy):
    dc = policy[policy["echelon"] == cfg.ECHELON_DC]
    assert (dc["service_time"] == 0).all(), "a DC is quoting a delay to customers"


def test_packaging_is_pinned_to_full_cover(policy):
    """Packaging guarantees availability so a bottling run never waits on a label."""
    pkg = policy[policy["kind"] == "PKG"]
    assert len(pkg) > 20
    assert (pkg["service_time"] == 0).all()
    assert (pkg["net_replenishment_days"] == pkg["lead_time_days"]).all()


def test_fully_decoupled_stages_hold_nothing(policy):
    """A stage quoting its entire replenishment time is make-to-order.

    It absorbs a late delivery by delivering late in turn -- which is exactly
    what its quoted service time says. Charging it for a buffer it does not hold
    was a real bug in an earlier version of this model.
    """
    decoupled = policy[policy["net_replenishment_days"] == 0]
    assert len(decoupled) > 0
    assert (decoupled["safety_stock"] == 0).all()


def test_stages_that_hold_cover_have_positive_stock(policy):
    holding = policy[policy["net_replenishment_days"] > 0]
    assert (holding["safety_stock"] > 0).all()


# ---------------------------------------------------------------------------
# Optimality
# ---------------------------------------------------------------------------


def _cost_of_fixed_policy(stages, z: float, basis: str, force: int) -> float:
    roots = [k for k, s in stages.items() if s.is_external_root]
    total = 0.0

    def walk(key: str, si: int) -> None:
        nonlocal total
        stage = stages[key]
        capacity = si + stage.lead_time
        srv = (stage.committed_service_time if stage.committed_service_time is not None
               else min(force, capacity))
        # Must use the same objective the optimiser minimises -- annual holding
        # cost, not inventory value -- or this check compares two different
        # things and passes for the wrong reason.
        total += (stage.safety_stock(capacity - srv, capacity, basis, z)
                  * stage.holding_cost_unit_year)
        for child in stage.customers:
            walk(child, srv)

    for root in roots:
        walk(root, 0)
    return total


@pytest.mark.parametrize("force", [0, 1, 3, 7, 14, 30, 60, 120])
def test_dynamic_programme_beats_every_fixed_policy(stages, z, solution, force):
    """Brute-force check on the optimiser.

    The first version of this model looked plausible and was wrong -- it pushed
    every buffer downstream. This compares the dynamic programme against
    policies where every stage quotes the same service time, which is crude but
    sufficient to catch that class of error.
    """
    assert solution.total_cost_eur <= _cost_of_fixed_policy(stages, z, "POOLED", force) + 1e-6


def test_the_optimum_is_not_a_corner_solution(policy):
    """A real network decouples in some places and not others.

    If every stage ended up at the same service time, the optimiser would be
    doing nothing useful and a single rule of thumb would do as well.
    """
    for variant, grp in policy.groupby("variant"):
        internal = grp[grp["kind"] != "PKG"]
        assert internal["service_time"].nunique() > 3, f"{variant} looks degenerate"
        assert (internal["net_replenishment_days"] == 0).any(), "nothing decoupled"
        assert (internal["net_replenishment_days"] > 0).any(), "everything decoupled"


# ---------------------------------------------------------------------------
# The claim the whole case study rests on
# ---------------------------------------------------------------------------


def test_every_stage_is_held_to_the_same_service_level(stages, z, policy):
    """Multi-echelon moves service *times*, never service *levels*.

    This is the difference between it and the judgement profile in milestone 3.
    Lowering an upstream service level silently invalidates the downstream
    calculation; lowering an upstream service time is an explicit, costed
    decision that the model accounts for on both sides. The single z used
    everywhere is what makes that claim true, so it is asserted here.
    """
    sample = policy[policy["net_replenishment_days"] > 0].head(50)
    for row in sample.itertuples():
        stage = stages[f"{row.matnr}@{row.werks}"]
        basis = "POOLED" if row.variant == "GSM_POOLED_SIGMA" else "ORDER"
        expected = stage.safety_stock(
            row.net_replenishment_days,
            row.inbound_service_time + row.lead_time_days, basis, z)
        assert row.safety_stock == pytest.approx(expected, rel=1e-9)


def test_multi_echelon_beats_the_best_flat_single_echelon_policy(policy):
    base = _read("baseline_policy")
    flat = base[base["variant"] == "MEASURED_SIGMA"]["safety_stock_eur"].sum()
    for variant, grp in policy.groupby("variant"):
        assert grp["safety_stock_eur"].sum() < flat, f"{variant} loses to a flat target"


def test_pooling_demand_never_costs_more_than_using_order_streams(policy):
    """Compared on what the optimiser actually minimises.

    That is annual holding cost, not capital employed. The two rank differently:
    the pooled solution holds slightly more capital, in a cheaper form and a
    cheaper place, and costs less to carry. Asserting on capital here would be
    asserting against the objective.
    """
    totals = policy.groupby("variant")["holding_cost_eur_year"].sum()
    assert totals["GSM_POOLED_SIGMA"] <= totals["GSM_ORDER_SIGMA"]


def test_capital_and_holding_cost_rank_policies_differently(policy):
    """Worth pinning, because it is the point of costing storage properly.

    A euro of concentrate at a plant and a euro of finished goods at a DC are
    not the same liability. If these two measures ever agreed perfectly, the
    holding-cost model would have stopped doing anything.
    """
    by_capital = policy.groupby("variant")["safety_stock_eur"].sum()
    by_cost = policy.groupby("variant")["holding_cost_eur_year"].sum()
    assert by_capital.idxmin() != by_cost.idxmin()


def test_packaging_decoupling_is_economically_justified(stages):
    """Pinning packaging to zero service time has to be cheaper than the
    alternative, not merely convenient for the tree structure."""
    margin = gsm.packaging_decoupling_margin(stages, "POOLED")
    assert (margin["eur_per_day_at_packaging"]
            < margin["eur_per_day_at_finished_goods"]).all()
    assert margin["ratio"].median() > 10
