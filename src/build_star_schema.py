"""
Shape the results into a star schema a BI tool can consume without wrangling.

Everything upstream of here is analysis: tidy tables, one per concern, joined on
natural keys. That is the wrong shape for a report. A dashboard wants integer
surrogate keys, one dimension per thing a user slices by, and facts that share
those dimensions so a single slicer moves every visual on the page.

The model:

    dim_date ──┐
    dim_policy ┼── fact_demand_daily
               ├── fact_policy          (what each policy prescribes)
    dim_node ──┼── fact_simulation      (what each policy delivered)
               ├── fact_service_curve   (the cost of service, per policy)
               ├── fact_upstream_sweep  (what upstream protection is worth)
               └── fact_service_ceiling (what money cannot buy)

`dim_node` is the workhorse. Inventory questions are nearly always asked about a
material *at a location* -- "how much cola do we hold in Köln" -- so the
material/plant combination is the grain people slice by, and it carries the
material and plant attributes denormalised so a report never has to traverse two
relationships to get a product name. `dim_material` and `dim_plant` remain as
conformed dimensions for anyone who wants them.

There is also one output that is not for a dashboard at all:
`export_eisbe_recommendation.csv` is the list of safety stock values to type
into MARC, sorted by what each one is worth. It is the artefact a planner
actually acts on, and a study that cannot produce it has not finished the job.

Run:  python -m src.build_star_schema
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402
from src.holding_cost import attach_to_nodes  # noqa: E402

# The policy the study recommends, and the one it recommends comparing against.
RECOMMENDED_POLICY = "DC_BUFFERED"
ALTERNATIVE_POLICY = "GSM_POOLED_SIGMA"

# Every policy the study ran, and how it is presented.
#
# `scenario_*` exists because eight policies is a research result, not a
# presentation. A stakeholder asked to compare eight options asks "which one are
# you recommending?" before they ask anything about inventory. So three of them
# carry the argument on the headline pages and the rest become supporting
# evidence -- which is where they belong, not because they are unimportant but
# because "we also tested the textbook method and a simpler rule beat it" is a
# footnote that earns trust, not an option the reader has to weigh.
#
# Note that the recommended policy is deliberately labelled a *network
# placement* rather than a multi-echelon optimisation. Calling it multi-echelon
# would be fair -- you can only reach "hold nothing upstream" by reasoning
# across echelons -- but it is not the guaranteed-service algorithm, and that
# algorithm lost. Blurring the two would recommend the wrong policy.
POLICY_META = {
    "AS_MAINTAINED": {
        "label": "As maintained today",
        "family": "Current state",
        "order": 10,
        "description": "The safety stocks sitting in MARC-EISBE right now.",
        "scenario": "Today",
        "scenario_order": 1,
        "scenario_change": "Every location planned on its own, by hand.",
        "headline": True,
    },
    "TEXTBOOK_SQRT": {
        "label": "Textbook formula",
        "family": "Single echelon",
        "order": 20,
        "description": "z x sigma x sqrt(lead time + review), one flat service level everywhere.",
        "scenario": "Textbook formula",
        "scenario_order": 4,
        "scenario_change": "The standard formula, on the inputs already in the system.",
        "headline": False,
    },
    "TEXTBOOK_LT_VAR": {
        "label": "Textbook + lead-time variance",
        "family": "Single echelon",
        "order": 30,
        "description": "As above, with the lead-time variability measured from purchasing documents.",
        "scenario": "Textbook + lead-time variance",
        "scenario_order": 5,
        "scenario_change": "Adds the supplier unreliability nobody records.",
        "headline": False,
    },
    "MEASURED_SIGMA": {
        "label": "Measured variability",
        "family": "Single echelon",
        "order": 40,
        "description": "Variability measured over each node's real protection interval, "
                       "not scaled by a square root.",
        "scenario": "Single-echelon, done properly",
        "scenario_order": 2,
        "scenario_change": "Measured inputs -- still one location at a time.",
        "headline": True,
    },
    "JUDGEMENT_PROFILE": {
        "label": "Upstream lowered by judgement",
        "family": "Single echelon",
        "order": 50,
        "description": "Customer target held; bottling to 95% and the concentrate works "
                       "to 90% by hand.",
        "scenario": "Upstream lowered by hand",
        "scenario_order": 6,
        "scenario_change": "What an experienced planner would try next.",
        "headline": False,
    },
    "DC_BUFFERED": {
        "label": "Buffer at the customer only",
        "family": "Placement",
        "order": 60,
        "description": "The entire demand buffer at the DCs, no safety stock upstream.",
        "scenario": "Network placement",
        "scenario_order": 3,
        "scenario_change": "The network decides where the buffer sits.",
        "headline": True,
    },
    "GSM_ORDER_SIGMA": {
        "label": "Guaranteed service, order stream",
        "family": "Multi echelon",
        "order": 70,
        "description": "Service times optimised across the network using the demand each "
                       "stage sees today.",
        "scenario": "Guaranteed service (order stream)",
        "scenario_order": 7,
        "scenario_change": "The textbook multi-echelon method.",
        "headline": False,
    },
    "GSM_POOLED_SIGMA": {
        "label": "Guaranteed service, pooled demand",
        "family": "Multi echelon",
        "order": 80,
        "description": "As above, using end-customer demand aggregated through the network.",
        "scenario": "Guaranteed service (pooled)",
        "scenario_order": 8,
        "scenario_change": "The textbook method with demand information shared.",
        "headline": False,
    },
}


# ---------------------------------------------------------------------------
# Dimensions
# ---------------------------------------------------------------------------


def build_dim_date(demand: pd.DataFrame) -> pd.DataFrame:
    """A proper date dimension, so the report can do time intelligence.

    Power BI will happily invent one, but then it cannot know which days are
    working days -- and in this network that distinction drives the whole
    demand statistic.
    """
    span = pd.date_range(demand["budat"].min(), demand["budat"].max(), freq="D")
    dim = pd.DataFrame({"date": span})
    dim.insert(0, "date_key", dim["date"].dt.strftime("%Y%m%d").astype(int))
    dim["year"] = dim["date"].dt.year
    dim["quarter"] = "Q" + dim["date"].dt.quarter.astype(str)
    dim["month_number"] = dim["date"].dt.month
    dim["month_name"] = dim["date"].dt.strftime("%b")
    dim["year_month"] = dim["date"].dt.strftime("%Y-%m")
    dim["iso_week"] = dim["date"].dt.isocalendar().week.astype(int)
    dim["day_of_week"] = dim["date"].dt.dayofweek
    dim["day_name"] = dim["date"].dt.strftime("%a")
    dim["is_working_day"] = dim["day_of_week"].isin(cfg.WORKING_WEEKDAYS)
    return dim


def build_dim_plant(plants: pd.DataFrame) -> pd.DataFrame:
    order = {cfg.ECHELON_CENTRAL: 1, cfg.ECHELON_BOTTLING: 2, cfg.ECHELON_DC: 3}
    label = {cfg.ECHELON_CENTRAL: "Concentrate works",
             cfg.ECHELON_BOTTLING: "Bottling plant",
             cfg.ECHELON_DC: "Regional DC"}
    dim = plants.copy().sort_values("werks").reset_index(drop=True)
    dim.insert(0, "plant_key", np.arange(1, len(dim) + 1))
    dim["echelon_order"] = dim["echelon"].map(order)
    dim["echelon_label"] = dim["echelon"].map(label)
    dim["serves_customers"] = dim["echelon"].eq(cfg.ECHELON_DC)
    return dim


def build_dim_material(materials: pd.DataFrame) -> pd.DataFrame:
    kind_label = {"ROH": "Packaging", "HALB": "Concentrate", "FERT": "Finished beverage"}
    dim = materials.copy().sort_values("matnr").reset_index(drop=True)
    dim.insert(0, "material_key", np.arange(1, len(dim) + 1))
    dim["material_kind"] = np.select(
        [dim["mtart"].eq("ROH"), dim["mtart"].eq("HALB")], ["PKG", "CONC"], default="FG")
    dim["material_kind_label"] = dim["mtart"].map(kind_label)
    # The padded form, so a report can be matched against a raw SAP extract.
    dim["matnr_sap"] = dim["matnr"].str.zfill(18)
    return dim


def build_dim_policy() -> pd.DataFrame:
    rows = []
    for code, meta in POLICY_META.items():
        rows.append({
            "policy_code": code,
            "policy_label": meta["label"],
            "policy_family": meta["family"],
            "policy_order": meta["order"],
            "policy_description": meta["description"],
            # The original columns keep their original positions, and anything
            # added later goes on the end. A CSV query in Power BI pins the
            # column count in its Source step, so inserting a column in the
            # middle silently drops whatever falls off the end -- which is
            # exactly how `is_recommended` disappeared from a report once.
            "is_current_state": code == "AS_MAINTAINED",
            "is_recommended": code == RECOMMENDED_POLICY,
            "scenario_label": meta["scenario"],
            "scenario_order": meta["scenario_order"],
            "scenario_change": meta["scenario_change"],
            "is_headline": meta["headline"],
        })
    dim = pd.DataFrame(rows).sort_values("policy_order").reset_index(drop=True)
    dim.insert(0, "policy_key", np.arange(1, len(dim) + 1))
    return dim


def build_dim_node(stats: pd.DataFrame, material_plant: pd.DataFrame,
                   dim_material: pd.DataFrame, dim_plant: pd.DataFrame,
                   costed: pd.DataFrame) -> pd.DataFrame:
    """One row per material at a location -- the grain people actually slice by."""
    node = (stats[["matnr", "werks", "echelon", "demand_class", "abc", "xyz", "abc_xyz",
                   "mean_calendar_day", "sigma_calendar_day", "sigma_lt_empirical",
                   "protection_interval_days", "planned_lt_days", "review_days",
                   "lt_actual_mean", "lt_actual_std", "lt_imputed", "eisbe", "price_eur",
                   "adi", "cv_working_day", "zero_day_share", "total_value_eur",
                   "first_demand", "last_demand"]]
            .copy())

    node = node.merge(material_plant[["matnr", "werks", "bstrf", "dismm", "disls", "beskz"]],
                      on=["matnr", "werks"], how="left")
    node = node.merge(costed[["matnr", "werks", "holding_cost_unit_year", "holding_rate_implied",
                              "units_per_pallet", "storage_cost_unit_year",
                              "capital_cost_unit_year", "obsolescence_cost_unit_year"]],
                      on=["matnr", "werks"], how="left")
    node = node.merge(dim_material[["matnr", "material_key", "name_de", "name_en",
                                    "material_kind", "material_kind_label", "meins", "matkl"]],
                      on="matnr", how="left")
    node = node.merge(dim_plant[["werks", "plant_key", "plant_name", "city", "country",
                                 "echelon_order", "echelon_label"]],
                      on="werks", how="left")

    node = node.sort_values(["werks", "matnr"]).reset_index(drop=True)
    node.insert(0, "node_key", np.arange(1, len(node) + 1))
    node["node_label"] = node["name_de"].fillna(node["matnr"]) + " @ " + node["plant_name"]
    node["safety_stock_maintained"] = node["eisbe"].fillna(0) > 0
    node["lead_time_maintained"] = ~node["lt_imputed"].fillna(False)
    return node


# ---------------------------------------------------------------------------
# Facts
# ---------------------------------------------------------------------------


def build_fact_demand(demand: pd.DataFrame, dim_node: pd.DataFrame) -> pd.DataFrame:
    keys = dim_node[["matnr", "werks", "node_key"]]
    fact = demand.merge(keys, on=["matnr", "werks"], how="inner")
    fact["date_key"] = fact["budat"].dt.strftime("%Y%m%d").astype(int)
    return fact[["date_key", "node_key", "demand_qty", "demand_value_eur",
                 "is_working_day"]].reset_index(drop=True)


def build_fact_policy(baseline: pd.DataFrame, meio: pd.DataFrame,
                      dim_node: pd.DataFrame, dim_policy: pd.DataFrame) -> pd.DataFrame:
    """What each policy prescribes, per node. The recommendation, before contact."""
    keys = dim_node[["matnr", "werks", "node_key"]]
    pol = dim_policy[["policy_code", "policy_key"]]

    base = baseline.rename(columns={"variant": "policy_code"})[
        ["policy_code", "matnr", "werks", "safety_stock", "review_cycle_stock",
         "lot_rounding_stock", "cycle_stock", "avg_inventory", "safety_stock_eur",
         "cycle_stock_eur", "avg_inventory_eur", "holding_cost_eur_year",
         "service_level_target"]].copy()
    base["service_time_days"] = 0
    base["net_replenishment_days"] = np.nan

    gsm = meio.rename(columns={"variant": "policy_code"})[
        ["policy_code", "matnr", "werks", "safety_stock", "safety_stock_eur",
         "holding_cost_eur_year", "service_time", "net_replenishment_days"]].copy()
    gsm = gsm.rename(columns={"service_time": "service_time_days"})
    # The multi-echelon run optimises safety stock only; cycle stock is set by
    # review periods and lot sizes and is identical under every policy.
    cycle = baseline[baseline["variant"] == "AS_MAINTAINED"][
        ["matnr", "werks", "review_cycle_stock", "lot_rounding_stock", "cycle_stock",
         "cycle_stock_eur"]]
    gsm = gsm.merge(cycle, on=["matnr", "werks"], how="left")
    gsm["avg_inventory"] = gsm["safety_stock"] + gsm["cycle_stock"]
    gsm["avg_inventory_eur"] = gsm["safety_stock_eur"] + gsm["cycle_stock_eur"]
    gsm["service_level_target"] = cfg.CUSTOMER_SERVICE_LEVEL

    fact = pd.concat([base, gsm], ignore_index=True)
    fact = fact.merge(keys, on=["matnr", "werks"], how="inner").merge(pol, on="policy_code")
    return fact[["policy_key", "node_key", "safety_stock", "cycle_stock", "avg_inventory",
                 "safety_stock_eur", "cycle_stock_eur", "avg_inventory_eur",
                 "holding_cost_eur_year", "service_level_target", "service_time_days",
                 "net_replenishment_days"]].reset_index(drop=True)


def build_fact_simulation(per_node: pd.DataFrame, dim_node: pd.DataFrame,
                          dim_policy: pd.DataFrame) -> pd.DataFrame:
    """What each policy actually delivered when it was run."""
    keys = dim_node[["matnr", "werks", "node_key"]]
    pol = dim_policy[["policy_code", "policy_key"]]
    fact = (per_node.rename(columns={"policy": "policy_code"})
            .merge(keys, on=["matnr", "werks"], how="inner")
            .merge(pol, on="policy_code"))
    return fact[["policy_key", "node_key", "avg_on_hand", "avg_on_hand_eur",
                 "holding_cost_eur_year", "demand_units", "served_units", "fill_rate",
                 "stockout_days", "stockout_events"]].reset_index(drop=True)


def build_fact_service_curve(frontier: pd.DataFrame, dim_policy: pd.DataFrame) -> pd.DataFrame:
    pol = dim_policy[["policy_code", "policy_key"]]
    fact = frontier.rename(columns={"policy": "policy_code"}).merge(pol, on="policy_code")
    return fact[["policy_key", "safety_multiplier", "fill_rate", "inventory_eur",
                 "holding_cost_eur_year"]].reset_index(drop=True)


# ---------------------------------------------------------------------------
# The thing a planner acts on
# ---------------------------------------------------------------------------


def build_eisbe_recommendation(dim_node: pd.DataFrame, fact_policy: pd.DataFrame,
                               dim_policy: pd.DataFrame) -> pd.DataFrame:
    """The safety stock values to type into MARC, ranked by what each is worth.

    A study that stops at a percentage has not finished. This is a worklist: one
    row per material/plant, the value now, the value proposed, and the money
    attached to the change -- sorted so that the first fifty rows carry most of
    the benefit, because nobody is going to maintain 226 records by hand.
    """
    keys = dim_policy.set_index("policy_code")["policy_key"]
    recommended = fact_policy[fact_policy["policy_key"] == keys[RECOMMENDED_POLICY]]
    alternative = fact_policy[fact_policy["policy_key"] == keys[ALTERNATIVE_POLICY]]

    out = dim_node[["node_key", "matnr", "werks", "name_de", "material_kind_label",
                    "plant_name", "echelon_label", "meins", "eisbe", "price_eur",
                    "holding_cost_unit_year", "demand_class", "abc",
                    "mean_calendar_day", "safety_stock_maintained",
                    "lead_time_maintained"]].copy()
    out = out.merge(recommended[["node_key", "safety_stock"]]
                    .rename(columns={"safety_stock": "eisbe_recommended"}),
                    on="node_key", how="left")
    out = out.merge(alternative[["node_key", "safety_stock"]]
                    .rename(columns={"safety_stock": "eisbe_alternative"}),
                    on="node_key", how="left")

    out["eisbe_current"] = out["eisbe"].fillna(0.0)
    out["eisbe_recommended"] = out["eisbe_recommended"].fillna(0.0).round(0)
    out["eisbe_alternative"] = out["eisbe_alternative"].fillna(0.0).round(0)
    out["change_units"] = out["eisbe_recommended"] - out["eisbe_current"]
    out["change_eur"] = out["change_units"] * out["price_eur"]
    out["holding_cost_change_eur_year"] = out["change_units"] * out["holding_cost_unit_year"]
    out["days_of_cover_now"] = np.where(out["mean_calendar_day"] > 0,
                                        out["eisbe_current"] / out["mean_calendar_day"], np.nan)
    out["days_of_cover_recommended"] = np.where(
        out["mean_calendar_day"] > 0, out["eisbe_recommended"] / out["mean_calendar_day"], np.nan)

    relative = np.where(out["eisbe_current"] > 0,
                        out["change_units"] / out["eisbe_current"].replace(0, np.nan), np.nan)
    # Plain hyphens, not em dashes: this column gets filtered in Excel.
    out["action"] = np.select(
        [
            (out["eisbe_current"] == 0) & (out["eisbe_recommended"] > 0),
            (out["eisbe_current"] == 0) & (out["eisbe_recommended"] == 0),
            (out["eisbe_recommended"] == 0) & (out["eisbe_current"] > 0),
            np.abs(relative) < 0.05,
            out["change_units"] > 0,
        ],
        [
            "SET - blank today, buffer needed",
            "CONFIRM - blank today, none needed",
            "REMOVE - buffer moves downstream",
            "NO CHANGE",
            "INCREASE",
        ],
        default="REDUCE",
    )
    # A blank safety stock is a finding in its own right, whatever the model
    # says about it: those records set the service ceiling.
    out["is_unmaintained_today"] = ~out["safety_stock_maintained"]

    # Ranking by euro alone would put the most urgent records last. The blank
    # customer-facing safety stocks are what cap the network service level, so
    # they lead however little money is attached to them; everything else is
    # then ordered by what it is worth.
    action_order = {
        "SET - blank today, buffer needed": 1,
        "REMOVE - buffer moves downstream": 2,
        "REDUCE": 2,
        "INCREASE": 3,
        "NO CHANGE": 4,
        "CONFIRM - blank today, none needed": 4,
    }
    out["action_order"] = out["action"].map(action_order).astype(int)
    out = (out.sort_values(["action_order", "holding_cost_change_eur_year"])
           .reset_index(drop=True))
    out.insert(0, "priority", np.arange(1, len(out) + 1))

    # A separate pure-money ranking, for anyone who prefers to work the list
    # that way instead.
    out["value_rank"] = out["holding_cost_change_eur_year"].rank(method="first").astype(int)
    out["cumulative_holding_saving_eur"] = out["holding_cost_change_eur_year"].cumsum()

    # node_key is carried so the worklist can join to the model in a report; a
    # planner opening the CSV can ignore it.
    columns = ["priority", "node_key", "matnr", "werks", "name_de", "material_kind_label",
               "echelon_label", "meins", "demand_class", "abc",
               "eisbe_current", "eisbe_recommended", "eisbe_alternative",
               "change_units", "change_eur", "holding_cost_change_eur_year",
               "cumulative_holding_saving_eur", "days_of_cover_now",
               "days_of_cover_recommended", "action", "action_order", "value_rank",
               "is_unmaintained_today", "lead_time_maintained"]
    out = out[columns]
    out.insert(1, "matnr_sap", out["matnr"].str.zfill(18))
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run_star_schema() -> dict[str, pd.DataFrame]:
    interim, processed = cfg.DATA_INTERIM, cfg.DATA_PROCESSED
    processed.mkdir(parents=True, exist_ok=True)
    read = lambda n: pd.read_parquet(interim / f"{n}.parquet")  # noqa: E731

    materials = read("materials")
    plants = read("plants")
    material_plant = read("material_plant")
    stats = read("demand_stats")
    demand = read("demand_daily")
    baseline = read("baseline_policy")
    meio = read("meio_policy")
    per_node = read("simulation_per_node")
    frontier = read("simulation_frontier")
    sweep = read("upstream_sweep")
    ceiling = read("service_ceiling")

    costed = attach_to_nodes(material_plant, materials, plants)

    print("Building dimensions ...")
    dim_date = build_dim_date(demand)
    dim_plant = build_dim_plant(plants)
    dim_material = build_dim_material(materials)
    dim_policy = build_dim_policy()
    dim_node = build_dim_node(stats, material_plant, dim_material, dim_plant, costed)

    print("Building facts ...")
    tables = {
        "dim_date": dim_date,
        "dim_plant": dim_plant,
        "dim_material": dim_material,
        "dim_policy": dim_policy,
        "dim_node": dim_node,
        "fact_demand_daily": build_fact_demand(demand, dim_node),
        "fact_policy": build_fact_policy(baseline, meio, dim_node, dim_policy),
        "fact_simulation": build_fact_simulation(per_node, dim_node, dim_policy),
        "fact_service_curve": build_fact_service_curve(frontier, dim_policy),
        "fact_upstream_sweep": sweep.reset_index(drop=True),
        "fact_service_ceiling": ceiling.reset_index(drop=True),
    }

    print("Building the EISBE worklist ...")
    tables["export_eisbe_recommendation"] = build_eisbe_recommendation(
        dim_node, tables["fact_policy"], dim_policy)

    for name, frame in tables.items():
        # Pandas nullable booleans can reach Power BI as a three-state column and
        # show up as blanks in a slicer. Every flag here is genuinely two-state,
        # so cast them to plain booleans on the way out.
        for column in frame.columns:
            if str(frame[column].dtype) == "boolean":
                frame[column] = frame[column].fillna(False).astype(bool)
        frame.to_parquet(processed / f"{name}.parquet", index=False)
        # Small tables also go out as CSV: somebody will want to open them
        # without a Python environment, and the worklist gets handed to a planner.
        if len(frame) <= 5000:
            frame.to_csv(processed / f"{name}.csv", sep=";", index=False,
                         encoding="utf-8-sig", float_format="%.3f")
        size = (processed / f"{name}.parquet").stat().st_size / 1024
        print(f"  {name:<30}{len(frame):>9,} rows  {size:>8.1f} KB")

    _print_headline(tables)
    return tables


def _print_headline(tables: dict[str, pd.DataFrame]) -> None:
    work = tables["export_eisbe_recommendation"]
    total = work["holding_cost_change_eur_year"].sum()
    capital = work["change_eur"].sum()

    print(f"\nEISBE worklist: {len(work)} records, "
          f"EUR {capital:,.0f} of capital and EUR {total:,.0f} a year of holding cost")
    print("\nBy action:")
    summary = (work.groupby("action")
               .agg(records=("priority", "size"),
                    capital_eur=("change_eur", "sum"),
                    holding_eur_year=("holding_cost_change_eur_year", "sum"))
               .sort_values("holding_eur_year"))
    for action, row in summary.iterrows():
        print(f"  {action:<34}{int(row['records']):>5} records  "
              f"EUR {row['capital_eur']:>12,.0f}  EUR {row['holding_eur_year']:>10,.0f}/yr")

    by_value = work.sort_values("value_rank").head(20)
    share = by_value["holding_cost_change_eur_year"].sum() / total
    print(f"\n  the 20 highest-value records carry {share:.0%} of the annual saving")
    first = work[work["action_order"] == 1]
    print(f"  the list opens with {len(first)} records that have no safety stock at a")
    print("  customer-facing location -- those lift the service ceiling and come first")
    blank = work[work["is_unmaintained_today"]]
    needed = blank[blank["eisbe_recommended"] > 0]
    print(f"\n  {len(blank)} records carry no safety stock today. Of those, {len(needed)} sit at")
    print("  customer-facing locations and genuinely need one -- they are what caps the")
    print(f"  network's service level. The other {len(blank) - len(needed)} are upstream, where")
    print("  holding none turns out to be the right answer rather than an oversight.")


if __name__ == "__main__":
    run_star_schema()
