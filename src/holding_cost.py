"""
What it actually costs to hold a unit of stock, and where.

A single "18% of value" rate is the standard shortcut, and for this network it
is badly wrong. It assumes a euro of inventory costs the same to hold wherever
it sits and whatever form it takes, which throws away the two effects that
matter most in a beverage supply chain:

**Value density.** A pallet of finished 1-litre bottles holds roughly 700 litres
of drink worth a few hundred euro. A pallet-equivalent of concentrate holds
about a thousand litres worth tens of thousands. Storage is charged per pallet
position, not per euro, so per euro of inventory the finished goods cost one to
two orders of magnitude more to store. Bottled water is the extreme case: it is
cheap, bulky, and famously expensive to warehouse.

**Location.** A pallet position in a regional distribution centre near the
customer costs more than one in a plant yard, and considerably more than bulk
tankage at a concentrate works.

There is a third effect worth separating out: **obsolescence**. Concentrate is
long-life and uncommitted -- a litre of it can still become any pack size, any
label, any promotion. A finished case is committed to a pack, a label and a date
code, and a pack change or a failed promotion writes it off.

So the holding cost of one unit for one year is

    capital rate x unit value              (the same everywhere)
  + storage cost per pallet / units per pallet   (depends on form and location)
  + obsolescence rate x unit value         (depends on form)

which is what this module computes. The consequence is that holding a euro of
concentrate at a plant costs roughly a fifth of what holding a euro of finished
goods at a DC costs -- and that is a difference no optimiser using inventory
value alone can see.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402


def units_per_pallet(kind: str, matnr: str, materials: pd.DataFrame) -> float:
    """How many base units of this material fit on one pallet position."""
    if kind == "CONC":
        return cfg.PALLET_LITRES_CONCENTRATE

    if kind == "FG":
        family = _family_of(matnr)
        if family is None:
            return cfg.PALLET_LITRES_FINISHED / 12.0
        litres_per_case = family.bottle_size_l * family.pack_size
        return cfg.PALLET_LITRES_FINISHED / max(litres_per_case, 0.1)

    # Packaging: bulk depends on what the item is, not on what it is worth.
    group = _packaging_group(matnr, materials)
    return float(cfg.PACKAGING_UNITS_PER_PALLET.get(group, 20_000))


def _family_of(matnr: str):
    for i, family in enumerate(cfg.FAMILIES):
        if str(cfg.MATNR_RANGE_FERT + 13 * (i + 1)) == matnr:
            return family
        if str(cfg.MATNR_RANGE_HALB + 13 * (i + 1)) == matnr:
            return family
    return None


def _packaging_group(matnr: str, materials: pd.DataFrame) -> str:
    for i, packaging in enumerate(cfg.PACKAGING):
        if str(cfg.MATNR_RANGE_ROH + 17 * (i + 1)) == matnr:
            return packaging.group
    return "SECONDARY"


def holding_cost_per_unit_year(nodes: pd.DataFrame, materials: pd.DataFrame) -> pd.DataFrame:
    """Add the cost of holding one unit of each node's material for a year.

    `nodes` needs `matnr`, `werks`, `echelon`, `price_eur` and a `kind` column
    (FG / CONC / PKG). Three components are returned separately, because which
    one dominates is itself a finding: for finished goods at a DC it is storage,
    not the cost of capital, and no amount of interest-rate discussion changes
    that.
    """
    out = nodes.copy()

    per_pallet = np.array([
        units_per_pallet(kind, matnr, materials)
        for kind, matnr in zip(out["kind"], out["matnr"])
    ], dtype=float)
    out["units_per_pallet"] = per_pallet

    storage_rate = out["echelon"].map(cfg.STORAGE_COST_PER_PALLET_YEAR).astype(float)
    obsolescence = out["kind"].map(cfg.OBSOLESCENCE_RATE).astype(float)

    out["capital_cost_unit_year"] = cfg.CAPITAL_COST_RATE * out["price_eur"]
    out["storage_cost_unit_year"] = storage_rate / np.maximum(per_pallet, 1e-9)
    out["obsolescence_cost_unit_year"] = obsolescence * out["price_eur"]
    out["holding_cost_unit_year"] = (out["capital_cost_unit_year"]
                                     + out["storage_cost_unit_year"]
                                     + out["obsolescence_cost_unit_year"])
    # The implied percentage, for anyone who wants to sanity-check it against
    # the usual rule of thumb. It ranges from under 10% to over 70% here.
    out["holding_rate_implied"] = np.where(
        out["price_eur"] > 0, out["holding_cost_unit_year"] / out["price_eur"], np.nan)
    return out


def attach_to_nodes(material_plant: pd.DataFrame, materials: pd.DataFrame,
                    plants: pd.DataFrame) -> pd.DataFrame:
    """Convenience wrapper: build the node table and cost it."""
    nodes = (material_plant.merge(materials[["matnr", "mtart"]], on="matnr", how="left")
             .merge(plants[["werks", "echelon"]], on="werks", how="left"))
    nodes["kind"] = np.select(
        [nodes["mtart"].eq("ROH"), nodes["mtart"].eq("HALB")],
        ["PKG", "CONC"], default="FG")
    return holding_cost_per_unit_year(nodes, materials)


if __name__ == "__main__":
    interim = cfg.DATA_INTERIM
    read = lambda n: pd.read_parquet(interim / f"{n}.parquet")  # noqa: E731
    costed = attach_to_nodes(read("material_plant"), read("materials"), read("plants"))

    print("Implied annual holding cost, as a percentage of unit value:\n")
    summary = (costed.groupby(["echelon", "kind"])
               .agg(nodes=("matnr", "size"),
                    median_rate=("holding_rate_implied", "median"),
                    capital=("capital_cost_unit_year", "median"),
                    storage=("storage_cost_unit_year", "median"),
                    obsolescence=("obsolescence_cost_unit_year", "median")))
    print(summary.round(3).to_string())
    print()
    print("The flat rule of thumb this replaces:", f"{cfg.HOLDING_COST_RATE:.0%}")
