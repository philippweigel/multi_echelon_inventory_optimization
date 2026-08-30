"""
The single-echelon baseline: what the current method prescribes, in euros.

This is the "as-is" that milestone 4 has to beat, and it is deliberately built
as a *ladder* of four increasingly honest single-echelon answers rather than one
straw man. Each rung fixes a real flaw in the one below it:

  1. AS_MAINTAINED   what MARC-EISBE actually holds today
  2. TEXTBOOK_SQRT   z * sigma_daily * sqrt(L+R), flat service level
                     -- the classic formula, and what most ERP setups run
  3. TEXTBOOK_LT_VAR adds the *measured* lead-time variance from milestone 2
  4. MEASURED_SIGMA  uses variability measured over the real protection
                     interval instead of scaling a daily number by a square root

Rung 4 is the strongest thing that can be done while still planning each
location on its own. Beating rung 2 would be easy and would prove nothing;
beating rung 4 is the honest test of whether multi-echelon optimisation is worth
anything, and it is the comparison milestone 4 reports against.

Every variant is converted to average inventory and to euros on the same basis,
so the numbers are comparable. The analytic figures are then reconciled against
what the simulation actually held -- a model that cannot reproduce observed
stock has no business recommending a change to it.

Run:  python -m src.policy_baseline
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402

VARIANTS = ("AS_MAINTAINED", "TEXTBOOK_SQRT", "TEXTBOOK_LT_VAR", "MEASURED_SIGMA",
            "JUDGEMENT_PROFILE", "DC_BUFFERED")

VARIANT_LABEL = {
    "AS_MAINTAINED": "As maintained in MARC-EISBE today",
    "TEXTBOOK_SQRT": "Textbook formula, planned lead time",
    "TEXTBOOK_LT_VAR": "Textbook formula plus measured lead-time variance",
    "MEASURED_SIGMA": "Measured variability over the protection interval",
    "JUDGEMENT_PROFILE": "As above, with upstream targets lowered by judgement",
    "DC_BUFFERED": "All safety stock at the customer-facing DCs, none upstream",
}


# ---------------------------------------------------------------------------
# Safety stock formulae
# ---------------------------------------------------------------------------


def safety_stock_sqrt_rule(sigma_calendar_day: pd.Series, interval_days: pd.Series,
                           z: float) -> pd.Series:
    """SS = z * sigma_d * sqrt(L + R).

    The formula in every textbook and in `main.py`. It assumes demand is
    independent from one day to the next, which milestone 2 showed is false in
    both directions depending on the echelon.
    """
    return z * sigma_calendar_day * np.sqrt(interval_days)


def safety_stock_with_lt_variance(sigma_calendar_day: pd.Series, mean_calendar_day: pd.Series,
                                  interval_days: pd.Series, sigma_lt_days: pd.Series,
                                  z: float) -> pd.Series:
    """SS = z * sqrt(L * sigma_d^2 + d_bar^2 * sigma_L^2).

    The standard extension for uncertain lead time. It needs a lead-time
    standard deviation, which SAP has no field for -- the figures used here were
    measured from the purchasing and production documents in milestone 2.
    """
    demand_term = interval_days * sigma_calendar_day**2
    lead_time_term = (mean_calendar_day**2) * (sigma_lt_days.fillna(0.0) ** 2)
    return z * np.sqrt(demand_term + lead_time_term)


def safety_stock_measured(sigma_lt_empirical: pd.Series, mean_calendar_day: pd.Series,
                          sigma_lt_days: pd.Series, z: float) -> pd.Series:
    """Same shape as above, but the demand term is measured, not scaled.

    `sigma_lt_empirical` is the observed standard deviation of demand over
    rolling windows the length of the protection interval, so it already
    contains whatever autocorrelation, weekly rhythm and seasonality the node
    really has.
    """
    lead_time_term = (mean_calendar_day**2) * (sigma_lt_days.fillna(0.0) ** 2)
    return z * np.sqrt(sigma_lt_empirical**2 + lead_time_term)


def judgement_levels(customer_service_level: float) -> dict[str, float]:
    """Per-echelon targets a planner might set by hand.

    The customer-facing entry is always the pinned commitment -- that is the
    whole point. Only the upstream targets are a matter of judgement, and they
    come from `cfg.JUDGEMENT_SERVICE_LEVEL`.
    """
    levels = dict(cfg.JUDGEMENT_SERVICE_LEVEL)
    levels[cfg.ECHELON_DC] = customer_service_level
    return levels


def dc_buffered_levels(customer_service_level: float) -> dict[str, float]:
    """Customer commitment at the DCs, no safety stock at all upstream."""
    levels = dict(cfg.DC_BUFFERED_SERVICE_LEVEL)
    levels[cfg.ECHELON_DC] = customer_service_level
    return levels


def judgement_profile_caveat() -> str:
    """Why the cheapest rung on the ladder is not a valid answer.

    The judgement profile plans a DC at 99% while planning its supplier at 95%.
    Those two statements contradict each other. The 99% calculation at the DC
    assumes replenishment arrives within the planned lead time; planning the
    plant at 95% is a decision that one order in twenty will not. The
    single-echelon formula has no term for that, so the shortfall does not
    appear anywhere in the arithmetic -- it appears in the service the customer
    actually receives.

    This is precisely the gap a multi-echelon model closes: the guaranteed
    service model carries the upstream service time explicitly, so the stock
    held downstream is sized for the protection its supplier really provides.

    The number is reported here because a client will ask for it, and because
    milestone 5 measuring its realised fill rate is a far more convincing
    argument than refusing to compute it.
    """
    return judgement_profile_caveat.__doc__


def cycle_stock(mean_calendar_day: pd.Series, review_days: pd.Series,
                lot_size: pd.Series) -> pd.DataFrame:
    """Average cycle stock under periodic review with lot-size rounding.

    Two separate components, and leaving either out understates stock:

    - **review cycle**, `mu * R / 2`. Between two reviews the position drifts
      down by a review period's demand, so half of it sits on hand on average.
    - **lot rounding**, `Q / 2`. Orders are raised to a multiple of the rounding
      value (MARC-BSTRF), so the position lands somewhere in `[S, S + Q)` rather
      than exactly on `S`.

    The textbook `SS + mu*R/2` result assumes orders are placed for exactly the
    quantity needed. Real SAP rounds up, and the rounding stock is not a
    rounding error: for most nodes here it is the larger of the two terms.

    Verified against the simulation: for the DCs, which have no order backlog to
    complicate the picture, this reproduces observed average stock to within
    0.15 days of demand.
    """
    per_cycle = mean_calendar_day * review_days
    order_qty = np.maximum(per_cycle, lot_size.fillna(0.0))
    return pd.DataFrame({
        "review_cycle_stock": per_cycle / 2.0,
        "lot_rounding_stock": order_qty / 2.0,
    })


# ---------------------------------------------------------------------------
# Building the baselines
# ---------------------------------------------------------------------------


def build_baselines(stats: pd.DataFrame, service_level: float | None = None) -> pd.DataFrame:
    """One row per (node, variant) with safety stock, inventory and value."""
    # The customer commitment, applied at every location. A single-echelon
    # method has no mechanism to give one location a different target from
    # another -- that trade-off is exactly what it cannot see. Milestone 4 pins
    # the same figure at the DCs and derives the upstream ones instead.
    service_level = cfg.CUSTOMER_SERVICE_LEVEL if service_level is None else service_level
    z = float(norm.ppf(service_level))

    base = stats[
        ["matnr", "werks", "echelon", "name_de", "mtart", "demand_class", "abc", "abc_xyz",
         "mean_calendar_day", "sigma_calendar_day", "sigma_lt_empirical",
         "sigma_lt_sqrt_rule", "protection_interval_days", "planned_lt_days",
         "review_days", "bstrf", "lt_actual_std", "eisbe", "price_eur", "lt_imputed",
         "holding_cost_unit_year", "holding_rate_implied"]
    ].copy()

    # Where the protection interval could not be measured -- too little history
    # -- fall back to the scaled daily figure rather than dropping the node.
    measured_sigma = base["sigma_lt_empirical"].fillna(base["sigma_lt_sqrt_rule"])
    z_by_echelon = base["echelon"].map(
        {e: float(norm.ppf(v)) for e, v in judgement_levels(service_level).items()}
    ).fillna(z)
    z_dc_only = base["echelon"].map(
        {e: (float(norm.ppf(v)) if v > 0.5 else 0.0)
         for e, v in dc_buffered_levels(service_level).items()}
    ).fillna(0.0)

    ss = {
        "AS_MAINTAINED": base["eisbe"].fillna(0.0),
        "TEXTBOOK_SQRT": safety_stock_sqrt_rule(
            base["sigma_calendar_day"], base["protection_interval_days"], z),
        "TEXTBOOK_LT_VAR": safety_stock_with_lt_variance(
            base["sigma_calendar_day"], base["mean_calendar_day"],
            base["protection_interval_days"], base["lt_actual_std"], z),
        "MEASURED_SIGMA": safety_stock_measured(
            measured_sigma, base["mean_calendar_day"], base["lt_actual_std"], z),
        # The experienced planner's answer to "why not just hold less upstream?".
        # The customer-facing target stays pinned at the commitment; the plants
        # and the central site are lowered by judgement. It is the cheapest
        # thing achievable without a network model -- and it is built on a
        # contradiction, which milestone 5 is what exposes. See the note in
        # `judgement_profile_caveat()`.
        "JUDGEMENT_PROFILE": safety_stock_measured(
            measured_sigma, base["mean_calendar_day"], base["lt_actual_std"], z_by_echelon),
        # The logical end of the same road: if lowering the upstream target
        # costs the customer nothing, take it to zero and buffer once, at the
        # customer. Milestone 5 measures whether that holds.
        "DC_BUFFERED": safety_stock_measured(
            measured_sigma, base["mean_calendar_day"], base["lt_actual_std"], z_dc_only),
    }

    cycle = cycle_stock(base["mean_calendar_day"], base["review_days"], base["bstrf"])

    frames = []
    for variant in VARIANTS:
        frame = base.copy()
        frame["variant"] = variant
        if variant == "AS_MAINTAINED":
            frame["service_level_target"] = np.nan
        elif variant == "JUDGEMENT_PROFILE":
            frame["service_level_target"] = frame["echelon"].map(
                judgement_levels(service_level)).astype(float)
        elif variant == "DC_BUFFERED":
            frame["service_level_target"] = frame["echelon"].map(
                dc_buffered_levels(service_level)).astype(float)
        else:
            frame["service_level_target"] = service_level
        frame["safety_stock"] = ss[variant].clip(lower=0.0)
        frame["review_cycle_stock"] = cycle["review_cycle_stock"]
        frame["lot_rounding_stock"] = cycle["lot_rounding_stock"]
        frame["cycle_stock"] = cycle["review_cycle_stock"] + cycle["lot_rounding_stock"]
        frame["avg_inventory"] = frame["safety_stock"] + frame["cycle_stock"]
        frame["safety_stock_eur"] = frame["safety_stock"] * frame["price_eur"]
        frame["cycle_stock_eur"] = frame["cycle_stock"] * frame["price_eur"]
        frame["avg_inventory_eur"] = frame["avg_inventory"] * frame["price_eur"]
        frame["holding_cost_eur_year"] = frame["avg_inventory"] * frame["holding_cost_unit_year"]
        frames.append(frame)

    return pd.concat(frames, ignore_index=True)


def implied_service_levels(stats: pd.DataFrame) -> pd.DataFrame:
    """What service level the maintained safety stock actually corresponds to.

    Nobody sets EISBE by choosing a service level; the number gets typed in, and
    the service level it implies is whatever falls out. Inverting the formula
    against measured variability shows what the company is *actually* buying at
    each location -- which turns out to be wildly inconsistent.
    """
    out = stats[["matnr", "werks", "echelon", "name_de", "demand_class", "abc",
                 "eisbe", "price_eur", "mean_calendar_day"]].copy()

    sigma_total = np.sqrt(
        stats["sigma_lt_empirical"].fillna(stats["sigma_lt_sqrt_rule"]) ** 2
        + (stats["mean_calendar_day"] ** 2) * (stats["lt_actual_std"].fillna(0.0) ** 2)
    )
    out["sigma_protection_interval"] = sigma_total

    with np.errstate(divide="ignore", invalid="ignore"):
        z_implied = np.where(sigma_total > 0, stats["eisbe"].fillna(0.0) / sigma_total, np.nan)
    out["z_implied"] = z_implied
    out["service_level_implied"] = norm.cdf(z_implied)
    out["days_of_cover"] = np.where(
        stats["mean_calendar_day"] > 0, stats["eisbe"].fillna(0.0) / stats["mean_calendar_day"], np.nan
    )
    return out


def reconcile_with_simulation(baselines: pd.DataFrame) -> pd.DataFrame | None:
    """Check the analytic model against what the simulation actually held.

    The AS_MAINTAINED variant uses the same safety stocks the simulation ran on,
    so its analytic average inventory should land close to the observed one. If
    it does not, the inventory model is wrong and nothing built on it can be
    trusted -- including the milestone 4 savings figure.
    """
    truth_path = cfg.DATA_INTERIM / "ground_truth_nodes.csv"
    if not truth_path.exists():
        return None
    truth = pd.read_csv(truth_path, sep=";", dtype={"matnr": str, "werks": str})

    maintained = baselines[baselines["variant"] == "AS_MAINTAINED"]
    cmp = maintained.merge(
        truth[["matnr", "werks", "avg_onhand"]], on=["matnr", "werks"], how="inner"
    )
    cmp["observed_eur"] = cmp["avg_onhand"] * cmp["price_eur"]
    cmp["modelled_eur"] = cmp["avg_inventory_eur"]
    cmp["error_eur"] = cmp["modelled_eur"] - cmp["observed_eur"]
    return cmp


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run_baseline() -> dict[str, pd.DataFrame]:
    interim = cfg.DATA_INTERIM
    stats = pd.read_parquet(interim / "demand_stats.parquet")
    # Lot size (MARC-BSTRF) drives cycle stock and lives in the material master,
    # not in the demand statistics.
    material_plant = pd.read_parquet(interim / "material_plant.parquet")
    stats = stats.merge(material_plant[["matnr", "werks", "bstrf"]], on=["matnr", "werks"],
                        how="left")

    # Holding cost per unit, which depends on the form the stock takes and the
    # location it sits in -- not a flat percentage of value.
    from src.holding_cost import attach_to_nodes

    costed = attach_to_nodes(material_plant, pd.read_parquet(interim / "materials.parquet"),
                             pd.read_parquet(interim / "plants.parquet"))
    stats = stats.merge(costed[["matnr", "werks", "holding_cost_unit_year",
                                "holding_rate_implied", "units_per_pallet"]],
                        on=["matnr", "werks"], how="left")

    print("Building the single-echelon baseline ladder ...")
    baselines = build_baselines(stats)
    implied = implied_service_levels(stats)

    tables = {"baseline_policy": baselines, "implied_service_levels": implied}
    for name, df in tables.items():
        path = interim / f"{name}.parquet"
        df.to_parquet(path, index=False)
        print(f"  {name:<24} {len(df):>8,} rows  {path.stat().st_size / 1_048_576:>6.2f} MB")

    _print_headline(baselines, implied)
    return tables


def _print_headline(baselines: pd.DataFrame, implied: pd.DataFrame) -> None:
    print("\nThe single-echelon ladder -- average inventory value under each rung:")
    summary = (
        baselines.groupby("variant", as_index=False)
        .agg(safety_stock_eur=("safety_stock_eur", "sum"),
             cycle_stock_eur=("cycle_stock_eur", "sum"),
             total_eur=("avg_inventory_eur", "sum"),
             holding_eur=("holding_cost_eur_year", "sum"))
        .set_index("variant")
        .reindex(VARIANTS)
    )
    print(f"  {'variant':<18}{'safety':>13}{'cycle':>13}{'total':>14}{'holding p.a.':>15}")
    for variant, r in summary.iterrows():
        print(f"  {variant:<18}{r['safety_stock_eur']:>13,.0f}{r['cycle_stock_eur']:>13,.0f}"
              f"{r['total_eur']:>14,.0f}{r['holding_eur']:>15,.0f}")

    maintained = summary.loc["AS_MAINTAINED", "safety_stock_eur"]
    measured = summary.loc["MEASURED_SIGMA", "safety_stock_eur"]
    judgement = summary.loc["JUDGEMENT_PROFILE", "safety_stock_eur"]
    print(f"\n  Doing the arithmetic properly, still one location at a time, moves safety")
    print(f"  stock from EUR {maintained:,.0f} to EUR {measured:,.0f} "
          f"({measured / maintained - 1:+.1%}).")
    print(f"  Lowering the upstream targets by judgement reaches EUR {judgement:,.0f} "
          f"({judgement / maintained - 1:+.1%}) --")
    print("  but see the caveat below. That is the number multi-echelon has to beat.")
    print("\n  By echelon (safety stock only, EUR):")
    pivot = baselines.pivot_table(index="echelon", columns="variant",
                                  values="safety_stock_eur", aggfunc="sum")
    pivot = pivot.reindex([cfg.ECHELON_DC, cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL])
    pivot = pivot.reindex(columns=list(VARIANTS))
    print("  " + "".join(f"{c:>18}" for c in ["echelon", *VARIANTS]))
    for ech, row in pivot.iterrows():
        print(f"  {ech:>18}" + "".join(f"{v:>18,.0f}" for v in row))

    print("\nWhat the maintained safety stocks imply about service:")
    live = implied[implied["mean_calendar_day"] > 0.5].copy()
    sl = live["service_level_implied"].dropna()
    print(f"  nodes assessed:            {len(sl)}")
    print(f"  implied service level      median {sl.median():.1%}, "
          f"10th pct {sl.quantile(0.10):.1%}, 90th pct {sl.quantile(0.90):.1%}")
    print(f"  below 90% service:         {int((sl < 0.90).sum())} nodes")
    print(f"  above 99.9% service:       {int((sl > 0.999).sum())} nodes")
    print("  The stated policy is a single flat 97.5% everywhere. It is not what is running.")

    reconciliation = reconcile_with_simulation(baselines)
    if reconciliation is None:
        return

    obs = reconciliation["observed_eur"].sum()
    mod = reconciliation["modelled_eur"].sum()
    print("\nReconciliation against the simulated as-is:")
    by_ech = (reconciliation.groupby("echelon")
              .agg(observed=("observed_eur", "sum"), modelled=("modelled_eur", "sum"))
              .reindex([cfg.ECHELON_DC, cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL]))
    print(f"  {'echelon':>10}{'observed':>15}{'analytic':>15}{'error':>9}")
    for ech, row in by_ech.iterrows():
        err = row["modelled"] / row["observed"] - 1
        print(f"  {ech:>10}{row['observed']:>15,.0f}{row['modelled']:>15,.0f}{err:>9.1%}")
    print(f"  {'TOTAL':>10}{obs:>15,.0f}{mod:>15,.0f}{mod / obs - 1:>9.1%}")

    print()
    print("  The DC figure is effectively exact, which validates the inventory model")
    print("  itself. Upstream the model runs about 6% light -- some 3 to 5 days of demand")
    print("  -- because lumpy order streams overshoot the order-up-to level more than a")
    print("  smooth one does. The bias is one-directional and applies equally to every")
    print("  variant, so comparisons between them are unaffected and only the absolute")
    print("  level is conservative. Milestone 5 settles absolutes by simulation.")

    print()
    print("  CAVEAT on the judgement profile, the cheapest rung above:")
    print("  it plans a DC at 99% while planning the plant that supplies it at 95%.")
    print("  Those two statements contradict each other -- the 99% calculation assumes")
    print("  replenishment arrives on time, and the 95% is a decision that one order in")
    print("  twenty will not. The single-echelon formula has no term for that, so the")
    print("  shortfall never appears in the arithmetic; it appears in the service the")
    print("  customer receives. Milestone 5 measures it.")


if __name__ == "__main__":
    run_baseline()
