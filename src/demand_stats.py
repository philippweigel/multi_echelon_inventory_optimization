"""
Demand statistics, demand classification, and lead times measured from data.

Three things happen here, and each one exists because the naive version of it is
wrong in a way that changes the answer:

1. **Demand statistics on the right time basis.** Deliveries happen Monday to
   Friday. Including weekends in a daily average drags the mean down by 28% and
   makes every material look intermittent. Classification therefore runs on
   working days; the safety-stock inputs run on calendar-day windows, because
   lead times do not pause at the weekend.

2. **Variability over the protection interval, measured rather than scaled.**
   The textbook takes a daily standard deviation and multiplies by the square
   root of the lead time. That assumes demand is independent from day to day,
   which it is not: there are weekly patterns, promotions and seasons. This
   module computes the empirical variability of demand over the actual
   protection interval, and separately the variability of *forecast error* over
   that interval -- which is what a safety stock is really there to cover.

3. **Lead times from purchasing documents, not from assumption.** MARC-PLIFZ is
   what somebody typed in. The real lead time is the gap between the purchase
   order and the goods receipt, and it has a variance that nobody maintains
   anywhere.

Run:  python -m src.demand_stats
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402

# Syntetos-Boylan cut-offs. These are the conventional values from the
# literature and are deliberately not tuned to this dataset.
ADI_CUTOFF = 1.32
CV2_CUTOFF = 0.49

FORECAST_WINDOW_DAYS = 28  # trailing moving average used as the naive forecast


# ---------------------------------------------------------------------------
# Demand statistics on a working-day basis
# ---------------------------------------------------------------------------


def working_day_statistics(demand_daily: pd.DataFrame) -> pd.DataFrame:
    """Per-node demand statistics, computed on working days only.

    Weekend days are structural zeros, not observations of low demand. Leaving
    them in understates the mean by roughly 2/7 and inflates every measure of
    intermittency, which would push most of the portfolio into the "lumpy"
    quadrant purely as an artefact of the calendar.
    """
    working = demand_daily[demand_daily["is_working_day"]]

    def per_node(grp: pd.DataFrame) -> pd.Series:
        q = grp["demand_qty"].to_numpy(dtype=float)
        nonzero = q[q > 0]
        n = q.size
        mean = q.mean() if n else 0.0
        std = q.std(ddof=1) if n > 1 else 0.0
        # ADI: average number of periods between two demand occurrences.
        adi = n / nonzero.size if nonzero.size else np.inf
        # Syntetos-Boylan uses the variability of demand *sizes*, measured only
        # on the periods where demand actually occurred.
        if nonzero.size > 1 and nonzero.mean() > 0:
            cv2_sizes = (nonzero.std(ddof=1) / nonzero.mean()) ** 2
        else:
            cv2_sizes = 0.0
        return pd.Series(
            {
                "working_days": n,
                "demand_days": int(nonzero.size),
                "mean_working_day": mean,
                "std_working_day": std,
                "cv_working_day": std / mean if mean > 0 else np.nan,
                "adi": adi,
                "cv2_sizes": cv2_sizes,
                "zero_day_share": 1 - (nonzero.size / n) if n else np.nan,
                "total_qty": q.sum(),
            }
        )

    stats = working.groupby(["matnr", "werks"]).apply(per_node, include_groups=False).reset_index()

    calendar = (
        demand_daily.groupby(["matnr", "werks"], as_index=False)
        .agg(
            first_demand=("budat", "min"),
            last_demand=("budat", "max"),
            calendar_days=("budat", "size"),
            mean_calendar_day=("demand_qty", "mean"),
            total_value_eur=("demand_value_eur", "sum"),
        )
    )
    return stats.merge(calendar, on=["matnr", "werks"])


def classify_syntetos_boylan(stats: pd.DataFrame) -> pd.DataFrame:
    """Smooth / erratic / intermittent / lumpy.

    The classification decides what a forecast and a safety stock can reasonably
    be expected to achieve. Applying a normal-demand safety stock formula to a
    lumpy item is not a rounding error -- it systematically overstocks exactly
    the slow movers that are most likely to be written off.
    """
    intermittent = stats["adi"] >= ADI_CUTOFF
    erratic = stats["cv2_sizes"] >= CV2_CUTOFF

    stats = stats.copy()
    stats["demand_class"] = np.select(
        [~intermittent & ~erratic, ~intermittent & erratic,
         intermittent & ~erratic, intermittent & erratic],
        ["SMOOTH", "ERRATIC", "INTERMITTENT", "LUMPY"],
        default="UNKNOWN",
    )
    stats["normal_demand_assumption_holds"] = stats["demand_class"].isin(["SMOOTH", "ERRATIC"])
    return stats


def add_abc_xyz(stats: pd.DataFrame) -> pd.DataFrame:
    """ABC on demand value, XYZ on demand variability -- ranked within echelon.

    Ranking across the whole network would be meaningless: the same physical
    beverage is counted once as concentrate at the plant, again as a finished
    case at the bottling plant, and again at the DC. Summing those three is
    double counting, and it would push every DC into class C purely because a
    case is worth less than the concentrate batch it came from.

    ABC alone is also not enough to decide where stock should sit: an A item
    with smooth demand and an A item with lumpy demand need very different
    treatment, which is what the combined class captures.
    """
    stats = stats.sort_values(["echelon", "total_value_eur"], ascending=[True, False]).copy()

    by_echelon = stats.groupby("echelon")["total_value_eur"]
    echelon_total = by_echelon.transform("sum").replace(0, np.nan)
    stats["value_cum_share"] = (by_echelon.cumsum() / echelon_total).fillna(1.0)
    cum = stats["value_cum_share"]
    stats["abc"] = np.select([cum <= 0.80, cum <= 0.95], ["A", "B"], default="C")

    cv = stats["cv_working_day"]
    stats["xyz"] = np.select([cv <= 0.50, cv <= 1.00], ["X", "Y"], default="Z")
    stats["abc_xyz"] = stats["abc"] + stats["xyz"]
    return stats


# ---------------------------------------------------------------------------
# Variability over the protection interval
# ---------------------------------------------------------------------------


def protection_interval_statistics(
    demand_daily: pd.DataFrame, node_params: pd.DataFrame
) -> pd.DataFrame:
    """Measure demand variability over the interval a safety stock has to cover.

    Returns three figures per node that milestones 3 and 4 compare directly:

    - `sigma_lt_sqrt_rule`  -- the textbook value, daily sigma * sqrt(interval).
      This is what the current planning setup implicitly assumes.
    - `sigma_lt_empirical`  -- the standard deviation of actual demand over
      rolling windows of that length. Makes no independence assumption.
    - `sigma_lt_forecast_error` -- the standard deviation of the error of a
      naive trailing-average forecast over the same windows. This is the honest
      input to a safety stock: buffer exists to cover what you failed to
      predict, not everything that moves.

    Seasonality is the reason these differ. A predictable summer peak inflates
    the first two but not the third, because a forecast sees it coming.
    """
    params = node_params.set_index(["matnr", "werks"])
    rows = []

    for (matnr, werks), grp in demand_daily.groupby(["matnr", "werks"], sort=False):
        try:
            p = params.loc[(matnr, werks)]
        except KeyError:
            continue

        window = int(p["protection_interval_days"])
        if window < 1:
            continue

        s = grp.sort_values("budat").set_index("budat")["demand_qty"].astype(float)
        if len(s) < window + FORECAST_WINDOW_DAYS + 5:
            # Too little history to measure anything over this interval.
            rows.append(
                {"matnr": matnr, "werks": werks, "protection_interval_days": window,
                 "windows_observed": 0, "mean_lt_demand": np.nan,
                 "sigma_lt_empirical": np.nan, "sigma_lt_forecast_error": np.nan}
            )
            continue

        window_sums = s.rolling(window).sum().dropna()

        # Forecast made before the window opens: the trailing average of the
        # 28 days ending the day before day one of the window.
        trailing_mean = s.rolling(FORECAST_WINDOW_DAYS).mean()
        forecast = (trailing_mean * window).shift(window)
        error = (window_sums - forecast).dropna()

        rows.append(
            {
                "matnr": matnr,
                "werks": werks,
                "protection_interval_days": window,
                "windows_observed": int(window_sums.size),
                "mean_lt_demand": float(window_sums.mean()),
                "sigma_lt_empirical": float(window_sums.std(ddof=1)),
                "sigma_lt_forecast_error": float(error.std(ddof=1)) if error.size > 5 else np.nan,
            }
        )

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Lead times measured from purchasing and production documents
# ---------------------------------------------------------------------------


def measured_lead_times(movements: pd.DataFrame, purchase_orders: pd.DataFrame,
                        production_orders: pd.DataFrame) -> pd.DataFrame:
    """Actual lead time per order, from the document date to the goods receipt.

    Two populations, and they are measured differently:

    - **Purchasing** (stock transport orders and external purchase orders):
      order creation date in EKKO to the first goods receipt against that
      document. The promised date from the schedule line gives delivery
      reliability on top.
    - **Production**: the first component consumption against a production order
      marks its release; the goods receipt against the same order marks its
      completion. The gap is the real production lead time.

    Only the first receipt counts. A partially delivered order that trickles in
    over three weeks has a lead time of the first delivery, plus a reliability
    problem -- conflating the two hides both.
    """
    receipts = movements[movements["bwart"] == cfg.BWART_GOODS_RECEIPT_PRODUCTION]

    # --- purchasing -------------------------------------------------------
    po_receipts = receipts[receipts["receipt_kind"] == "PURCHASING"]
    first_receipt = (
        po_receipts.groupby(["ebeln", "ebelp"], as_index=False)
        .agg(first_receipt=("budat", "min"), deliveries=("budat", "size"),
             received_qty=("qty", "sum"))
    )
    po = purchase_orders.merge(first_receipt, on=["ebeln", "ebelp"], how="inner")
    po["actual_lt_days"] = (po["first_receipt"] - po["created_on"]).dt.days
    po["delay_vs_promise_days"] = (po["first_receipt"] - po["delivery_date"]).dt.days
    po["source"] = np.where(po["is_stock_transfer"], "STOCK_TRANSFER", "EXTERNAL_PO")

    purchasing = po[["matnr", "werks", "source", "actual_lt_days", "planned_lt_days",
                     "delay_vs_promise_days", "deliveries"]]

    # --- production -------------------------------------------------------
    # The release date comes from the order header (AFKO-GSTRI), not from the
    # first backflushed component. Concentrate production consumes no components
    # inside the modelled network, so a backflush-based derivation would leave
    # the entire central echelon without a measured lead time.
    prod_receipts = receipts[receipts["receipt_kind"] == "PRODUCTION"]
    completed = prod_receipts.groupby(["aufnr", "matnr", "werks"], as_index=False).agg(
        completed_on=("budat", "min"), deliveries=("budat", "size")
    )
    prod = completed.merge(
        production_orders[["aufnr", "released_on", "planned_lt_days"]], on="aufnr", how="inner"
    )
    prod["actual_lt_days"] = (prod["completed_on"] - prod["released_on"]).dt.days
    prod["source"] = "PRODUCTION"
    prod["delay_vs_promise_days"] = np.nan

    production = prod[["matnr", "werks", "source", "actual_lt_days", "planned_lt_days",
                       "delay_vs_promise_days", "deliveries"]]

    return pd.concat([purchasing, production], ignore_index=True)


def summarise_lead_times(orders: pd.DataFrame) -> pd.DataFrame:
    """Aggregate measured lead times to one row per stocking node."""
    valid = orders[orders["actual_lt_days"].notna() & (orders["actual_lt_days"] >= 0)]

    summary = (
        valid.groupby(["matnr", "werks", "source"], as_index=False)
        .agg(
            orders_observed=("actual_lt_days", "size"),
            lt_actual_mean=("actual_lt_days", "mean"),
            lt_actual_std=("actual_lt_days", "std"),
            lt_actual_p95=("actual_lt_days", lambda s: float(np.percentile(s, 95))),
            lt_promised_mean=("planned_lt_days", "mean"),
            mean_delay_days=("delay_vs_promise_days", "mean"),
            late_share=("delay_vs_promise_days", lambda s: float((s.dropna() > 0).mean())
                        if s.notna().any() else np.nan),
            partial_delivery_share=("deliveries", lambda s: float((s > 1).mean())),
        )
    )
    summary["lt_actual_std"] = summary["lt_actual_std"].fillna(0.0)
    return summary


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def build_node_parameters(material_plant: pd.DataFrame, plants: pd.DataFrame) -> pd.DataFrame:
    """Planned lead time and review period per node -> the protection interval."""
    nodes = material_plant.merge(plants[["werks", "echelon"]], on="werks", how="left")
    nodes["review_days"] = nodes["echelon"].map(cfg.REVIEW_PERIOD_DAYS).fillna(7).astype(int)
    nodes["protection_interval_days"] = nodes["planned_lt_days"] + nodes["review_days"]
    # What the master data claims the supply time is. In-house production uses
    # DZEIT, external procurement and stock transfers use PLIFZ -- comparing the
    # measured lead time against the wrong one of the two is meaningless.
    nodes["planned_supply_lt"] = np.where(nodes["beskz"].eq("E"), nodes["dzeit"], nodes["plifz"])
    return nodes


def run_demand_stats() -> dict[str, pd.DataFrame]:
    interim = cfg.DATA_INTERIM
    read = lambda name: pd.read_parquet(interim / f"{name}.parquet")  # noqa: E731

    demand_daily = read("demand_daily")
    material_plant = read("material_plant")
    plants = read("plants")
    materials = read("materials")
    movements = read("movements")
    purchase_orders = read("purchase_orders")
    production_orders = read("production_orders")

    print("Computing demand statistics on a working-day basis ...")
    node_params = build_node_parameters(material_plant, plants)
    stats = working_day_statistics(demand_daily)
    stats = classify_syntetos_boylan(stats)
    stats = stats.merge(
        node_params[["matnr", "werks", "echelon", "planned_lt_days", "review_days",
                     "protection_interval_days", "planned_supply_lt", "beskz",
                     "eisbe", "price_eur", "lt_imputed"]],
        on=["matnr", "werks"], how="left",
    )
    stats = add_abc_xyz(stats)

    print("Measuring variability over the protection interval ...")
    interval = protection_interval_statistics(demand_daily, node_params)
    stats = stats.merge(interval.drop(columns=["protection_interval_days"]),
                        on=["matnr", "werks"], how="left")

    # The textbook comparison: what the square-root rule would have said.
    # sigma per calendar day, since the protection interval is in calendar days
    # Demand only occurs on working days, but the protection interval is in
    # calendar days. Spreading the same variance over a 7-day week rather than a
    # 5-day one is the conversion; it is persisted so that every downstream
    # module uses one definition rather than re-deriving its own.
    stats["sigma_calendar_day"] = stats["std_working_day"] * np.sqrt(len(cfg.WORKING_WEEKDAYS) / 7.0)
    stats["sigma_lt_sqrt_rule"] = stats["sigma_calendar_day"] * np.sqrt(stats["protection_interval_days"])
    stats["sqrt_rule_vs_empirical"] = stats["sigma_lt_sqrt_rule"] / stats["sigma_lt_empirical"]
    stats["seasonality_premium"] = stats["sigma_lt_empirical"] / stats["sigma_lt_forecast_error"]

    print("Measuring lead times from purchasing and production documents ...")
    orders = measured_lead_times(movements, purchase_orders, production_orders)
    lead_times = summarise_lead_times(orders)

    stats = stats.merge(
        lead_times[["matnr", "werks", "source", "orders_observed", "lt_actual_mean",
                    "lt_actual_std", "late_share"]],
        on=["matnr", "werks"], how="left",
    )
    # Only compare against a maintained value. Where PLIFZ was blank the extract
    # imputed one, and measuring a "gap" against an imputation would report the
    # imputation's error rather than the master data's.
    stats["lt_gap_days"] = np.where(
        stats["lt_imputed"], np.nan, stats["lt_actual_mean"] - stats["planned_supply_lt"]
    )

    stats = stats.merge(materials[["matnr", "mtart", "name_de"]], on="matnr", how="left")

    tables = {"demand_stats": stats, "lead_time_orders": orders, "lead_time_stats": lead_times}
    for name, df in tables.items():
        path = interim / f"{name}.parquet"
        df.to_parquet(path, index=False)
        print(f"  {name:<20} {len(df):>9,} rows  {path.stat().st_size / 1_048_576:>6.2f} MB")

    _print_headline(stats, lead_times)
    return tables


def _print_headline(stats: pd.DataFrame, lead_times: pd.DataFrame) -> None:
    # Split by echelon on purpose. Upstream "demand" is not customer demand at
    # all -- it is the order stream the downstream stage generates, and it is
    # intermittent because orders come in batches on review days. Reporting one
    # combined classification would read as "our customers are erratic" when
    # the truth is "our own ordering policy is".
    print("\nDemand classification (Syntetos-Boylan), by echelon:")
    order = ["SMOOTH", "ERRATIC", "INTERMITTENT", "LUMPY"]
    table = (
        stats.pivot_table(index="echelon", columns="demand_class", values="matnr",
                          aggfunc="size", fill_value=0)
        .reindex(columns=order, fill_value=0)
        .reindex([cfg.ECHELON_DC, cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL])
    )
    print("  " + "".join(f"{c:>14}" for c in ["echelon", *order]))
    for ech, row in table.iterrows():
        print(f"  {ech:>14}" + "".join(f"{int(v):>14}" for v in row))

    dc = stats[stats["echelon"] == cfg.ECHELON_DC]
    smooth_dc = dc["demand_class"].isin(["SMOOTH", "ERRATIC"]).mean()
    print(f"\n  {smooth_dc:.0%} of customer-facing nodes have continuous demand, but only "
          f"{stats[stats['echelon'] != cfg.ECHELON_DC]['demand_class'].isin(['SMOOTH','ERRATIC']).mean():.0%}")
    print("  of upstream nodes do. That gap is the bullwhip, created by batch ordering.")

    ok = stats["sqrt_rule_vs_empirical"].replace([np.inf, -np.inf], np.nan).dropna()
    print("\nSquare-root rule vs measured variability over the protection interval:")
    print(f"  median ratio {ok.median():.2f}   "
          f"(1.0 = textbook is right, <1 = it understates the real spread)")
    print(f"  understates the real spread on {int((ok < 1).sum())} of {len(ok)} nodes")

    prem = stats["seasonality_premium"].replace([np.inf, -np.inf], np.nan).dropna()
    seasonal = stats[(stats["echelon"] == cfg.ECHELON_DC)]
    seasonal_prem = seasonal["seasonality_premium"].replace([np.inf, -np.inf], np.nan).dropna()
    print("\nRaw variability vs forecast error over the same interval:")
    print(f"  median ratio {prem.median():.2f} overall, {seasonal_prem.median():.2f} at the DCs")
    print("  (>1 = part of what looks like variability was predictable all along)")

    print("\nMeasured lead times (from the purchasing and production documents):")
    for source, grp in lead_times.groupby("source"):
        late = grp["late_share"].mean()
        late_txt = f"{late:.0%} arrive late" if pd.notna(late) else "no promised date"
        print(f"  {source:<15} {int(grp['orders_observed'].sum()):>6,} orders   "
              f"mean {grp['lt_actual_mean'].mean():>5.1f} d   "
              f"std {grp['lt_actual_std'].mean():>4.1f} d   {late_txt}")

    gap = stats["lt_gap_days"].dropna()
    if len(gap):
        print(f"\n  Measured lead time vs what the master data claims: "
              f"median gap {gap.median():+.1f} days")
        print(f"  understated on {int((gap > 0).sum())} of {len(gap)} nodes")

    blind = stats[stats["lt_imputed"] & stats["lt_actual_mean"].notna()]
    if len(blind):
        print(f"\n  {len(blind)} nodes carry no planned lead time at all in MARC. "
              f"Measured, they run "
              f"{blind['lt_actual_mean'].min():.0f}-{blind['lt_actual_mean'].max():.0f} days")
        print("  -- the longest in the network, planned as if replenishment were instant.")


if __name__ == "__main__":
    run_demand_stats()
