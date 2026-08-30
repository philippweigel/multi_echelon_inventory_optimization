"""
Tests for the validation simulation.

The engine is deliberately separate from the one that generated the data, so the
most valuable test here is that the two agree: simulating the as-is policy has
to reproduce the inventory the generator actually held. If it does, the engine
is not quietly wrong in the same way twice.

The rest guard the comparison itself. Common random numbers, monotone service
curves, and the ordering of policies at equal service are all claims the write-up
makes, and all of them would be easy to break without noticing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg
from src import meio_gsm as gsm
from src import simulate as sim


def _read(name: str) -> pd.DataFrame:
    path = cfg.DATA_INTERIM / f"{name}.parquet"
    if not path.exists():
        pytest.skip("run `python run_pipeline.py` first")
    return pd.read_parquet(path)


@pytest.fixture(scope="module")
def summary() -> pd.DataFrame:
    return _read("simulation_summary")


@pytest.fixture(scope="module")
def frontier() -> pd.DataFrame:
    return _read("simulation_frontier")


@pytest.fixture(scope="module")
def per_node() -> pd.DataFrame:
    return _read("simulation_per_node")


@pytest.fixture(scope="module")
def world():
    material_plant, stats = _read("material_plant"), _read("demand_stats")
    stages = gsm.build_stages(material_plant, _read("plants"), _read("purchase_orders"),
                              _read("bom"), stats)
    gsm.attach_demand(stages, _read("demand_daily"))
    review = {f"{r.matnr}@{r.werks}": int(r.review_days) for r in stats.itertuples()}
    lot = {f"{r.matnr}@{r.werks}": float(r.bstrf) if pd.notna(r.bstrf) else 0.0
           for r in material_plant.itertuples()}
    policies = sim.build_policies(stages, _read("baseline_policy"), _read("meio_policy"), review)
    dc_keys = [k for k, s in stages.items() if s.echelon == cfg.ECHELON_DC]
    return stages, review, lot, policies, dc_keys


# ---------------------------------------------------------------------------
# The engine agrees with the one that made the data
# ---------------------------------------------------------------------------


def test_as_is_policy_reproduces_the_observed_inventory(summary):
    """The strongest check available: two independent engines, one answer.

    `generate_sap_data` held a measured average inventory under the maintained
    safety stocks. This engine, written separately and driven by bootstrapped
    demand rather than the generator's own demand model, has to land close to
    it. If it does not, one of the two is wrong about the physics.
    """
    truth_path = cfg.DATA_INTERIM / "ground_truth_nodes.csv"
    if not truth_path.exists():
        pytest.skip("ground truth not available")
    truth = pd.read_csv(truth_path, sep=";", dtype={"matnr": str, "werks": str})
    observed = (truth["avg_onhand"] * truth["price_eur"]).sum()

    simulated = float(summary.loc[summary["policy"] == "AS_MAINTAINED",
                                  "avg_inventory_eur"].iloc[0])
    error = simulated / observed - 1
    assert abs(error) < 0.15, f"independent engines disagree by {error:.1%}"


# ---------------------------------------------------------------------------
# Fairness of the comparison
# ---------------------------------------------------------------------------


def test_all_policies_cover_the_same_nodes(world):
    _, _, _, policies, _ = world
    reference = set(policies[0].order_up_to)
    for policy in policies:
        assert set(policy.order_up_to) == reference, f"{policy.name} plans a different network"


def test_only_multi_echelon_policies_quote_service_times(world):
    """Single-echelon planning has no concept of a quoted service time.

    If a baseline policy ever acquired one, it would be borrowing the mechanism
    that multi-echelon optimisation is supposed to be demonstrating.
    """
    _, _, _, policies, _ = world
    for policy in policies:
        quoted = max(policy.service_time.values())
        if policy.name.startswith("GSM"):
            assert quoted > 0, f"{policy.name} quotes no service time anywhere"
        else:
            assert quoted == 0, f"{policy.name} should not quote service times"


def test_demand_is_identical_for_every_policy(world):
    """Common random numbers: the bootstrap is drawn once and reused."""
    _, _, _, _, dc_keys = world
    demand_daily = _read("demand_daily")
    a = sim.bootstrap_demand(demand_daily, dc_keys, np.random.default_rng(cfg.RANDOM_SEED))
    b = sim.bootstrap_demand(demand_daily, dc_keys, np.random.default_rng(cfg.RANDOM_SEED))
    np.testing.assert_array_equal(a, b)


def test_bootstrap_preserves_the_demand_level(world):
    """Resampling must not shift the mean, or every policy is sized for the
    wrong network."""
    _, _, _, _, dc_keys = world
    demand_daily = _read("demand_daily")
    drawn = sim.bootstrap_demand(demand_daily, dc_keys,
                                 np.random.default_rng(cfg.RANDOM_SEED))
    observed = demand_daily.groupby(["matnr", "werks"])["demand_qty"].mean()
    keys = [tuple(k.split("@")) for k in dc_keys]
    expected = float(np.mean([observed.get(k, 0.0) for k in keys]))
    assert drawn.mean() == pytest.approx(expected, rel=0.10)


# ---------------------------------------------------------------------------
# The service curve
# ---------------------------------------------------------------------------


def test_more_safety_stock_never_lowers_service(frontier):
    for policy, grp in frontier.groupby("policy"):
        ordered = grp.sort_values("safety_multiplier")
        assert ordered["fill_rate"].is_monotonic_increasing, f"{policy} curve is not monotone"


def test_more_safety_stock_always_costs_more(frontier):
    for policy, grp in frontier.groupby("policy"):
        ordered = grp.sort_values("safety_multiplier")
        assert ordered["inventory_eur"].is_monotonic_increasing


def test_every_policy_is_traced_over_the_same_range(frontier):
    traced = {p: tuple(sorted(g["safety_multiplier"]))
              for p, g in frontier.groupby("policy")}
    assert len(set(traced.values())) == 1


def test_fill_rates_are_probabilities(summary, frontier):
    for frame, column in ((summary, "fill_rate_mean"), (frontier, "fill_rate")):
        assert (frame[column] >= 0).all()
        assert (frame[column] <= 1).all()


# ---------------------------------------------------------------------------
# The findings
# ---------------------------------------------------------------------------


def _cost_at(frontier: pd.DataFrame, target: float) -> dict[str, float]:
    return {policy: sim.inventory_at_service(grp, target)
            for policy, grp in frontier.groupby("policy")}


def test_buffering_at_the_customer_is_cheapest_at_equal_service(frontier):
    """The corrected result.

    Compared at the *same* fill rate rather than at each policy's own operating
    point, concentrating the entire buffer at the customer-facing DCs is the
    cheapest policy tested -- cheaper than the guaranteed-service optimum.
    """
    costs = _cost_at(frontier, 0.988)
    usable = {k: v for k, v in costs.items() if v == v}
    assert min(usable, key=usable.get) == "DC_BUFFERED"


def test_guaranteed_service_beats_every_flat_single_echelon_policy(frontier):
    """What the guaranteed-service model does win.

    It is comfortably better than any policy that plans each location on its own
    against a flat target, which is the comparison milestone 4 set out to make.
    """
    costs = _cost_at(frontier, 0.988)
    for loser in ("AS_MAINTAINED", "MEASURED_SIGMA"):
        assert costs["GSM_POOLED_SIGMA"] < costs[loser]


def test_guaranteed_service_is_conservative_and_this_is_known(frontier):
    """A documented limitation, asserted so it cannot be quietly forgotten.

    The guaranteed-service model requires every stage to honour its own quoted
    service time at the full confidence level. That forbids the cheapest
    structure available here: a stage quoting immediate service, usually making
    it on cycle stock alone, with the rare miss absorbed by the buffer
    downstream. The model has no way to express "usually", so it over-protects
    upstream, and a simple customer-facing buffer beats it.

    If this ever stops being true the write-up needs revisiting, because it
    currently says so in as many words.
    """
    costs = _cost_at(frontier, 0.988)
    assert costs["DC_BUFFERED"] < costs["GSM_POOLED_SIGMA"]


def test_the_advantage_grows_with_the_service_target(frontier):
    """Multi-echelon and a hand-tuned profile are close at moderate service and
    diverge as the target rises. This is the shape of the argument, so it is
    asserted rather than described."""
    def gap(target: float) -> float:
        costs = {p: sim.inventory_at_service(g, target) for p, g in frontier.groupby("policy")}
        return costs["JUDGEMENT_PROFILE"] / costs["GSM_POOLED_SIGMA"] - 1

    assert gap(0.988) < gap(0.995) < gap(0.997)


def test_the_as_is_distribution_cannot_reach_high_service(frontier, world):
    """The most useful finding in the project.

    36 material/location records carry no safety stock at all. Scaling the
    policy multiplies zero by a constant, which is still zero, so those nodes
    never gain protection however much stock is added elsewhere. The as-is
    distribution therefore has a service ceiling that money cannot lift.
    """
    _, _, _, policies, _ = world
    as_is = next(p for p in policies if p.name == "AS_MAINTAINED")
    unprotected = sum(1 for v in as_is.safety_stock.values() if v == 0)
    assert unprotected > 20

    curve = frontier[frontier["policy"] == "AS_MAINTAINED"]
    assert curve["fill_rate"].max() < 0.995, "the as-is ceiling has disappeared"

    others = frontier[frontier["policy"] != "AS_MAINTAINED"]
    assert others.groupby("policy")["fill_rate"].max().min() > 0.995


def test_internal_promises_are_kept_except_where_that_is_the_trade(summary):
    """Every policy but one keeps its internal commitments almost perfectly.

    `DC_BUFFERED` is the exception by construction: stripping upstream safety
    stock means the plants miss a real share of their internal delivery dates,
    and the customer-facing buffer absorbs it. That trade is invisible in the
    fill rate and very visible to the people running the plants, so it is
    asserted here rather than left as a footnote.
    """
    indexed = summary.set_index("policy")["internal_late_share"]
    for policy, value in indexed.items():
        if policy == "DC_BUFFERED":
            assert value > 0.02, "the DC-buffered trade-off has disappeared"
        else:
            assert value < 0.05, f"{policy} is not running the policy it was given"


def test_the_cheapest_policy_carries_an_organisational_cost(summary):
    """Cost and service are not the only dimensions.

    The cheapest policy misses several percent of its internal promises. Nothing
    in the inventory arithmetic prices the expediting, the firefighting and the
    arguments that follow from that, and the write-up says so.
    """
    indexed = summary.set_index("policy")
    assert indexed.loc["DC_BUFFERED", "internal_late_share"] > \
        indexed.loc["GSM_POOLED_SIGMA", "internal_late_share"] * 3


def test_no_policy_holds_stock_at_a_node_it_should_not(per_node):
    assert (per_node["avg_on_hand"] >= -1e-6).all()
    assert (per_node["avg_on_hand_eur"] >= -1e-6).all()


# ---------------------------------------------------------------------------
# What upstream protection is actually worth
# ---------------------------------------------------------------------------


def test_upstream_safety_stock_buys_almost_no_customer_service():
    """The finding that reshaped the conclusion.

    With the customer commitment held fixed, removing every euro of upstream
    safety stock costs a fraction of a percentage point of customer fill rate
    and releases millions. Upstream stages are already protected by cycle and
    lot-size stock, which no safety-stock formula accounts for, and the
    customer-facing buffer absorbs whatever gets through.
    """
    sweep = _read("upstream_sweep").sort_values("upstream_service_level")
    lowest, highest = sweep.iloc[0], sweep.iloc[-1]
    assert lowest["upstream_service_level"] == 0.5
    assert lowest["upstream_safety_eur"] == pytest.approx(0.0)

    service_lost = highest["customer_fill_rate"] - lowest["customer_fill_rate"]
    released = highest["inventory_eur"] - lowest["inventory_eur"]
    assert 0 <= service_lost < 0.005, "upstream stock should barely matter to customers"
    assert released > 1_000_000


def test_customer_service_is_monotone_in_upstream_protection():
    """More upstream protection never buys less customer service.

    Tested to simulation tolerance rather than exactly: once the curve
    saturates, the remaining differences are Monte Carlo noise on a 64-
    replication estimate, and asserting strict monotonicity there would be
    asserting that noise has a sign.
    """
    sweep = _read("upstream_sweep").sort_values("upstream_service_level")
    steps = np.diff(sweep["customer_fill_rate"].to_numpy())
    assert (steps > -1e-5).all(), "customer service falls as upstream protection rises"
    assert sweep["inventory_eur"].is_monotonic_increasing


def test_stripping_upstream_stock_shifts_the_misses_internally():
    """The cost does not vanish, it moves. It stops being a customer problem
    and becomes an internal delivery-reliability problem."""
    sweep = _read("upstream_sweep").sort_values("upstream_service_level")
    assert sweep["internal_late_share"].is_monotonic_decreasing
    assert sweep.iloc[0]["internal_late_share"] > 10 * sweep.iloc[-1]["internal_late_share"]


def test_stockouts_end_before_a_replenishment_could_arrive(per_node):
    """Why upstream safety stock cannot rescue a customer stockout.

    A DC that goes short is short for about a day and a third. Its replenishment
    lead time is over three days. The shortage therefore ends when the delivery
    that was *already in transit* lands -- not because anyone upstream reacted.
    By the time the DC is short, the lead time has already elapsed, so no
    quantity of upstream stock could have served that demand.

    This is the mechanism behind the upstream sweep: upstream safety stock does
    not prevent the stockout in front of it, it only influences the next one.
    """
    stats = _read("demand_stats")
    dc_lead_time = stats[stats["echelon"] == cfg.ECHELON_DC]["lt_actual_mean"].median()

    dc = per_node.dropna(subset=["stockout_days"])
    duration = (dc.groupby("policy")["stockout_days"].sum()
                / dc.groupby("policy")["stockout_events"].sum())
    assert (duration < dc_lead_time).all(), \
        "stockouts outlast the lead time; upstream stock could then help directly"
    assert (duration > 1.0).all()


def test_removing_upstream_stock_mostly_adds_events_not_duration(per_node):
    """The second-order effect, stated precisely.

    If upstream stock only sped up recovery, stripping it would lengthen
    stockouts and not add any. It does add some: a late upstream delivery leaves
    the DC's position lower, so a later demand spike the DC would have survived
    now bites. The effect is real, arrives a lead time after the cause, and is
    small.
    """
    dc = per_node.dropna(subset=["stockout_days"])
    totals = dc.groupby("policy")[["stockout_days", "stockout_events"]].sum()
    flat, stripped = totals.loc["MEASURED_SIGMA"], totals.loc["DC_BUFFERED"]

    extra_events = stripped["stockout_events"] / flat["stockout_events"] - 1
    duration_flat = flat["stockout_days"] / flat["stockout_events"]
    duration_stripped = stripped["stockout_days"] / stripped["stockout_events"]
    extra_duration = duration_stripped / duration_flat - 1

    assert extra_events > 0, "stripping upstream stock should cost something"
    assert extra_events > extra_duration, "the effect should show up mainly as new events"
    assert extra_events < 0.20, "and it should stay small"
