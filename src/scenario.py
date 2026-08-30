"""Live scenario recomputation for the Streamlit app.

The app moves sliders; this module turns slider positions into euros. It is a
separate module from `streamlit_app.py` on purpose -- the logic is testable,
the UI is not, and the rest of this repository keeps that line.

Everything here is **analytic**. Safety stock, cycle stock and holding cost are
recomputed from closed-form expressions over 226 rows, which takes about a
millisecond, so a slider can drive it directly.

What is *not* recomputed is the realised fill rate. That comes from simulating
64 replications of 365 days and takes minutes, not milliseconds. The app reads
it from `fact_upstream_sweep`, interpolating between the eight points that were
actually simulated, and says so on screen. The distinction matters: an assumed
service level and an achieved one are different things, and the entire project
rests on not confusing them.

Every scenario reuses the formulae in `policy_baseline`, so the app cannot
drift away from what the pipeline computed.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd
from scipy.stats import norm

try:
    from . import config as cfg, policy_baseline as pb
except ImportError:  # running as a script or from Streamlit's entry point
    import config as cfg
    import policy_baseline as pb


ECHELON_ORDER = (cfg.ECHELON_CENTRAL, cfg.ECHELON_BOTTLING, cfg.ECHELON_DC)

ECHELON_LABEL = {
    cfg.ECHELON_CENTRAL: "Concentrate works",
    cfg.ECHELON_BOTTLING: "Bottling plants",
    cfg.ECHELON_DC: "Regional DCs",
}


def _default_storage_rates() -> dict[str, float]:
    return dict(cfg.STORAGE_COST_PER_PALLET_YEAR)


@dataclass(frozen=True)
class Scenario:
    """One position of every slider in the app.

    Defaults reproduce the study's recommended policy: the customer promise
    pinned at 99%, no safety stock upstream, today's costs and lot sizes.
    """

    customer_service_level: float = cfg.CUSTOMER_SERVICE_LEVEL
    upstream_service_level: float = 0.50
    capital_cost_rate: float = cfg.CAPITAL_COST_RATE
    storage_rates: dict[str, float] = field(default_factory=_default_storage_rates)
    lot_size_multiplier: float = 1.0
    fix_coverage_gap: bool = True
    # When set, safety stock is read from MARC-EISBE as maintained rather than
    # derived from the service-level sliders. This is what "today" means: 226
    # unrelated decisions, not the output of any formula. Deriving today's
    # figure from a formula would quietly compare the study against a tidier
    # baseline than the one the business actually runs.
    use_maintained_safety_stock: bool = False

    def service_level_for(self, echelon: str) -> float:
        """The DCs carry the customer promise; everything upstream is the dial.

        This asymmetry is the whole argument. The commitment to the customer is
        not a variable -- releasing capital by serving customers worse is
        trivial and worth nothing. Only the internal targets are open.
        """
        if echelon == cfg.ECHELON_DC:
            return self.customer_service_level
        return self.upstream_service_level


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def load_nodes() -> pd.DataFrame:
    """The 226 stocking nodes, with everything a scenario needs to be priced.

    Read from `data/processed`, which is committed, so a clone -- or a
    Streamlit Cloud deploy -- opens without running the pipeline first.
    """
    return pd.read_parquet(cfg.DATA_PROCESSED / "dim_node.parquet")


def load_upstream_sweep() -> pd.DataFrame:
    return pd.read_parquet(cfg.DATA_PROCESSED / "fact_upstream_sweep.parquet")


def load_service_ceiling() -> pd.DataFrame:
    return pd.read_parquet(cfg.DATA_PROCESSED / "fact_service_ceiling.parquet")


# ---------------------------------------------------------------------------
# Recomputation
# ---------------------------------------------------------------------------


def safety_stock(nodes: pd.DataFrame, scenario: Scenario) -> pd.Series:
    """Safety stock per node under a scenario's service-level profile.

    Uses the measured-variability formula, which is the one milestone 3
    established as the honest single-echelon answer: `sigma_lt_empirical` is
    the observed spread of demand over windows the length of the protection
    interval, so it already carries the node's real rhythm rather than assuming
    independence between days.

    A service level of 0.5 gives z = 0 and therefore no safety stock, which is
    exactly what "hold nothing upstream" means -- the stage still holds cycle
    stock, and that is what protects it.
    """
    if scenario.use_maintained_safety_stock:
        # MARC-EISBE itself. `safety_stock_maintained` beside it is a
        # boolean flag, not a quantity -- the value is in `eisbe`.
        ss = nodes["eisbe"].fillna(0.0).astype(float)
    else:
        levels = nodes["echelon"].map(scenario.service_level_for)
        z = pd.Series(norm.ppf(levels.to_numpy()), index=nodes.index).clip(lower=0.0)
        ss = pb.safety_stock_measured(
            nodes["sigma_lt_empirical"],
            nodes["mean_calendar_day"],
            nodes["lt_actual_std"],
            z=1.0,
        ) * z

    if scenario.fix_coverage_gap:
        # Give every record blank today the buffer its own service level
        # implies. At an upstream target of 50% that is still zero upstream --
        # the toggle only bites where a buffer was supposed to exist and
        # nobody ever set one, which is the 15 customer-facing records that
        # cap the whole network.
        blank = nodes["eisbe"].fillna(0.0) <= 0
        if not blank.any():
            return ss
        levels = nodes["echelon"].map(scenario.service_level_for)
        z = pd.Series(norm.ppf(levels.to_numpy()), index=nodes.index).clip(lower=0.0)
        formula = pb.safety_stock_measured(
            nodes["sigma_lt_empirical"],
            nodes["mean_calendar_day"],
            nodes["lt_actual_std"],
            z=1.0,
        ) * z
        return ss.where(~blank, formula)

    # Leaving the gap open reproduces today's defect: 36 records carry a
    # maintained safety stock of zero, and no formula result reaches them
    # because nobody ever applied one. Multiplying that by any budget in the
    # world leaves it at zero, which is the service ceiling.
    blank = nodes["eisbe"].fillna(0.0) <= 0
    return ss.where(~blank, 0.0)


def cycle_stock(nodes: pd.DataFrame, scenario: Scenario) -> pd.Series:
    """Review-cycle plus lot-rounding stock, with lot sizes scaled.

    The lot-size slider is here because the recommendation depends on it.
    Upstream stages survive with no safety stock because their cycle stock
    protects them, and cycle stock comes from the lot size -- so a lot-size
    reduction programme running in parallel erodes the very thing that makes
    the recommendation safe.
    """
    parts = pb.cycle_stock(
        nodes["mean_calendar_day"],
        nodes["review_days"],
        nodes["bstrf"].fillna(0.0) * scenario.lot_size_multiplier,
    )
    return parts["review_cycle_stock"] + parts["lot_rounding_stock"]


def holding_rate(nodes: pd.DataFrame, scenario: Scenario) -> pd.Series:
    """Annual holding cost per unit, rebuilt from the scenario's cost inputs.

    Storage is charged per pallet position, not per euro, which is why it is
    rebuilt from `units_per_pallet` rather than scaled: it is the component
    that makes a euro of bulky finished goods at a DC cost several times what a
    euro of concentrate costs at the works, and the one most worth testing
    against a client's real warehouse rates.
    """
    rates = nodes["echelon"].map(scenario.storage_rates).astype(float)
    storage = rates / np.maximum(nodes["units_per_pallet"], 1e-9)
    capital = scenario.capital_cost_rate * nodes["price_eur"]
    # Obsolescence is a property of the goods, not of the scenario, so it is
    # carried through from the pipeline unchanged.
    return capital + storage + nodes["obsolescence_cost_unit_year"]


def evaluate(nodes: pd.DataFrame, scenario: Scenario) -> pd.DataFrame:
    """Price one scenario, node by node."""
    ss = safety_stock(nodes, scenario)
    cs = cycle_stock(nodes, scenario)
    rate = holding_rate(nodes, scenario)
    avg = ss + cs

    return pd.DataFrame({
        "node_key": nodes["node_key"].to_numpy(),
        "echelon": nodes["echelon"].to_numpy(),
        "echelon_label": nodes["echelon"].map(ECHELON_LABEL).to_numpy(),
        "material_kind_label": nodes["material_kind_label"].to_numpy(),
        "node_label": nodes["node_label"].to_numpy(),
        "safety_stock": ss.to_numpy(),
        "cycle_stock": cs.to_numpy(),
        "avg_inventory": avg.to_numpy(),
        "safety_stock_eur": (ss * nodes["price_eur"]).to_numpy(),
        "avg_inventory_eur": (avg * nodes["price_eur"]).to_numpy(),
        "holding_cost_eur_year": (avg * rate).to_numpy(),
    })


def by_echelon(priced: pd.DataFrame) -> pd.DataFrame:
    """Scenario totals per echelon, in the network's own order."""
    grouped = (priced.groupby("echelon")[
        ["safety_stock_eur", "avg_inventory_eur", "holding_cost_eur_year"]]
        .sum()
        .reindex(list(ECHELON_ORDER))
        .fillna(0.0))
    grouped.index = [ECHELON_LABEL[e] for e in grouped.index]
    return grouped


# ---------------------------------------------------------------------------
# Simulated service -- read, never recomputed
# ---------------------------------------------------------------------------


def interpolated_fill_rate(sweep: pd.DataFrame, upstream_service_level: float) -> float:
    """Customer fill rate at an upstream target, between simulated points.

    The sweep holds eight upstream service levels that were actually simulated.
    Anything between them is interpolated, and anything outside is clamped
    rather than extrapolated -- a fill rate is not a quantity to guess at.
    """
    ordered = sweep.sort_values("upstream_service_level")
    return float(np.interp(
        np.clip(upstream_service_level,
                ordered["upstream_service_level"].min(),
                ordered["upstream_service_level"].max()),
        ordered["upstream_service_level"],
        ordered["customer_fill_rate"],
    ))


def interpolated_internal_late_share(sweep: pd.DataFrame,
                                     upstream_service_level: float) -> float:
    """The share of internal delivery promises missed.

    The cost the arithmetic does not price, and the reason these projects fail
    in practice. It belongs beside every euro figure the app reports, not in a
    footnote.
    """
    ordered = sweep.sort_values("upstream_service_level")
    return float(np.interp(
        np.clip(upstream_service_level,
                ordered["upstream_service_level"].min(),
                ordered["upstream_service_level"].max()),
        ordered["upstream_service_level"],
        ordered["internal_late_share"],
    ))


def is_simulated_point(sweep: pd.DataFrame, upstream_service_level: float,
                       tolerance: float = 1e-6) -> bool:
    """Whether a slider position lands on a level that was actually simulated."""
    return bool(np.any(np.isclose(sweep["upstream_service_level"],
                                  upstream_service_level, atol=tolerance)))


# ---------------------------------------------------------------------------
# Named reference points
# ---------------------------------------------------------------------------


def today(scenario: Scenario | None = None) -> Scenario:
    """The current state: every echelon planned to the customer commitment.

    Also leaves the coverage gap open, because that is what "today" means --
    36 records with no safety stock at all.
    """
    base = scenario or Scenario()
    return replace(base,
                   upstream_service_level=base.customer_service_level,
                   use_maintained_safety_stock=True,
                   lot_size_multiplier=1.0,
                   fix_coverage_gap=False)


def recommended(scenario: Scenario | None = None) -> Scenario:
    """The study's recommendation: buffer at the customer, nothing upstream."""
    base = scenario or Scenario()
    return replace(base, upstream_service_level=0.50, fix_coverage_gap=True)


def compare(nodes: pd.DataFrame, scenario: Scenario) -> dict[str, float]:
    """A scenario against today, which is the only comparison that pays."""
    now = evaluate(nodes, today(scenario))
    then = evaluate(nodes, scenario)
    return {
        "capital_today": float(now["avg_inventory_eur"].sum()),
        "capital_scenario": float(then["avg_inventory_eur"].sum()),
        "capital_released": float(now["avg_inventory_eur"].sum()
                                  - then["avg_inventory_eur"].sum()),
        "holding_today": float(now["holding_cost_eur_year"].sum()),
        "holding_scenario": float(then["holding_cost_eur_year"].sum()),
        "holding_saved": float(now["holding_cost_eur_year"].sum()
                               - then["holding_cost_eur_year"].sum()),
    }
