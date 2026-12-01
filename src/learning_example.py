"""A five-node teaching network: one plant, one DC, three stores.

The NordBev study runs on 226 material/location records, measured scaling
exponents and two variability bases. That is the point of it, and it is also
too much to learn the method from. This module is the opposite: a network small
enough to check on paper, with synthetic numbers chosen so that the three
objectives a business might pursue -- **least inventory, least cost, least
cash** -- each put the safety stock somewhere different.

The model is the same guaranteed-service model as `meio_gsm`, stripped to its
skeleton:

* every stage quotes an outbound **service time** `S` to the stage below it;
* it receives an inbound service time `SI` from its supplier and needs `T` days
  to replenish, so it must buffer a **net replenishment time**
  ``NRT = SI + T - S``;
* safety stock is ``z * sigma * sqrt(NRT)``, with the same service level at
  every stage -- reliability is never traded away upstream, only *who holds
  the buffer* changes.

The stores face the customer and must quote ``S = 0``. The plant buys from a
supplier assumed always to deliver (``SI = 0``). That leaves two decisions --
the plant's and the DC's service time -- and with integer days the whole space
is a few hundred points, so it is enumerated rather than solved. Enumeration is
also easier to trust when the purpose is teaching.

Simplifications, stated so nobody mistakes this for the real model: demand is
normal and independent across stores, lead times are deterministic, the square
root rule holds, there is no capacity limit and only safety stock is placed --
cycle stock depends on lot sizes, which placement does not touch.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd
from scipy.stats import norm

PLANT, DC = "Plant", "DC"

# The three ways to score the same network. The optimiser is identical; only
# what it counts per unit at each location changes.
OBJECTIVES = {
    "inventory": "Minimise inventory (units)",
    "cost": "Minimise total holding cost (€/year)",
    "cash": "Prioritise cash (€ tied up)",
}

KPI_COLUMNS = {
    "inventory": "safety_stock_units",
    "cost": "holding_cost_eur_year",
    "cash": "capital_eur",
}


@dataclass(frozen=True)
class Store:
    name: str
    daily_mean: float
    daily_std: float


def _default_stores() -> tuple[Store, ...]:
    # A big steady store, a medium one, a small erratic one. The coefficients
    # of variation rise as the stores shrink, which is what real store data
    # usually looks like.
    return (
        Store("Store A", 40.0, 12.0),
        Store("Store B", 25.0, 10.0),
        Store("Store C", 10.0, 7.0),
    )


@dataclass(frozen=True)
class ToyNetwork:
    """Every parameter of the teaching example, with defaults.

    The defaults are synthetic and deliberately chosen so that each objective
    produces a different placement. Move any of them and watch the answer move.
    """

    stores: tuple[Store, ...] = field(default_factory=_default_stores)

    # Replenishment times, in days.
    plant_lead_time: int = 20   # production lead time incl. quality release
    dc_lead_time: int = 3       # plant -> DC transport
    store_lead_time: int = 1    # DC -> store delivery

    # What one unit is worth at each location (€). Value grows downstream as
    # freight, duty and handling are added to the product.
    plant_unit_value: float = 20.0
    dc_unit_value: float = 30.0
    store_unit_value: float = 35.0

    # Physical holding cost per unit per year (€): space, handling, insurance.
    # The plant uses its own cheap warehouse, the DC is a rented 3PL, the
    # store back room is already paid for.
    plant_storage_cost: float = 0.5
    dc_storage_cost: float = 5.0
    store_storage_cost: float = 1.0

    cost_of_capital: float = 0.10   # per year, applied to the unit value
    service_level: float = 0.98     # cycle service level, same at every stage

    @property
    def z(self) -> float:
        return float(norm.ppf(self.service_level))

    @property
    def pooled_std(self) -> float:
        """Daily standard deviation of the three stores' demand added together.

        With independent stores the variances add, not the standard deviations
        -- this one line is the whole of risk pooling.
        """
        return float(np.sqrt(sum(s.daily_std**2 for s in self.stores)))

    @property
    def pooled_mean(self) -> float:
        return float(sum(s.daily_mean for s in self.stores))

    def unit_value(self, node: str) -> float:
        return {PLANT: self.plant_unit_value, DC: self.dc_unit_value}.get(
            node, self.store_unit_value)

    def storage_cost(self, node: str) -> float:
        return {PLANT: self.plant_storage_cost, DC: self.dc_storage_cost}.get(
            node, self.store_storage_cost)

    def holding_cost_rate(self, node: str) -> float:
        """€ per unit per year: capital cost on the value plus physical storage."""
        return self.unit_value(node) * self.cost_of_capital + self.storage_cost(node)

    def node_names(self) -> list[str]:
        return [PLANT, DC] + [s.name for s in self.stores]


def objective_weights(net: ToyNetwork) -> pd.DataFrame:
    """What each objective charges for one unit of safety stock, by location.

    This table is the whole difference between the objectives. The optimiser
    is the same; it just sees a different price tag per unit at each place.
    """
    rows = []
    for node in [PLANT, DC, "Stores"]:
        rows.append({
            "node": node,
            "inventory": 1.0,
            "cost": net.holding_cost_rate(node),
            "cash": net.unit_value(node),
        })
    return pd.DataFrame(rows).set_index("node")


def evaluate(net: ToyNetwork, plant_service_time: int, dc_service_time: int) -> pd.DataFrame:
    """Safety stock and its price at every node for one pair of service times.

    `plant_service_time` is the number of days the plant promises the DC;
    `dc_service_time` the number of days the DC promises each store.
    """
    if not 0 <= plant_service_time <= net.plant_lead_time:
        raise ValueError("plant service time must lie in [0, plant lead time]")
    if not 0 <= dc_service_time <= plant_service_time + net.dc_lead_time:
        raise ValueError("DC service time must lie in [0, plant S + DC lead time]")

    z = net.z
    rows = [
        {"node": PLANT, "echelon": "Plant", "inbound_service_time": 0,
         "lead_time": net.plant_lead_time, "service_time": plant_service_time,
         "daily_mean": net.pooled_mean, "daily_std": net.pooled_std},
        {"node": DC, "echelon": "DC", "inbound_service_time": plant_service_time,
         "lead_time": net.dc_lead_time, "service_time": dc_service_time,
         "daily_mean": net.pooled_mean, "daily_std": net.pooled_std},
    ]
    for s in net.stores:
        rows.append({"node": s.name, "echelon": "Store",
                     "inbound_service_time": dc_service_time,
                     "lead_time": net.store_lead_time, "service_time": 0,
                     "daily_mean": s.daily_mean, "daily_std": s.daily_std})

    frame = pd.DataFrame(rows)
    frame["net_replenishment_time"] = (
        frame["inbound_service_time"] + frame["lead_time"] - frame["service_time"])
    frame["safety_stock_units"] = (
        z * frame["daily_std"] * np.sqrt(frame["net_replenishment_time"].clip(lower=0)))
    frame["days_of_cover"] = np.where(
        frame["daily_mean"] > 0, frame["safety_stock_units"] / frame["daily_mean"], 0.0)
    frame["unit_value"] = frame["node"].map(net.unit_value)
    frame["capital_eur"] = frame["safety_stock_units"] * frame["unit_value"]
    frame["holding_cost_eur_year"] = (
        frame["safety_stock_units"] * frame["node"].map(net.holding_cost_rate))
    return frame


def kpis(frame: pd.DataFrame) -> dict[str, float]:
    return {key: float(frame[col].sum()) for key, col in KPI_COLUMNS.items()}


@dataclass(frozen=True)
class Placement:
    objective: str
    plant_service_time: int
    dc_service_time: int
    nodes: pd.DataFrame
    kpis: dict[str, float]


def candidate_service_times(net: ToyNetwork):
    for s_plant in range(net.plant_lead_time + 1):
        for s_dc in range(s_plant + net.dc_lead_time + 1):
            yield s_plant, s_dc


def optimise(net: ToyNetwork, objective: str) -> Placement:
    """Enumerate every feasible pair of service times and keep the best.

    Ties on the chosen objective are broken by the other two, in a fixed order,
    so the answer never depends on loop order.
    """
    if objective not in OBJECTIVES:
        raise ValueError(f"unknown objective {objective!r}")
    others = [k for k in OBJECTIVES if k != objective]

    best_key, best = None, None
    for s_plant, s_dc in candidate_service_times(net):
        frame = evaluate(net, s_plant, s_dc)
        k = kpis(frame)
        key = tuple(round(k[o], 6) for o in [objective, *others])
        if best_key is None or key < best_key:
            best_key, best = key, (s_plant, s_dc, frame, k)
    s_plant, s_dc, frame, k = best
    return Placement(objective, s_plant, s_dc, frame, k)


def every_stage_for_itself(net: ToyNetwork) -> Placement:
    """Each stage promises immediate delivery and buffers its own lead time.

    This is what uncoordinated planning converges to: nobody relies on anybody
    else's stock. It is the natural reference point for what coordination buys.
    """
    frame = evaluate(net, 0, 0)
    return Placement("baseline", 0, 0, frame, kpis(frame))


def strategy_name(net: ToyNetwork, placement: Placement) -> str:
    """Name the shape of a placement the way a planner would describe it."""
    holds = placement.nodes.set_index("node")["safety_stock_units"] > 1e-9
    plant, dc = bool(holds[PLANT]), bool(holds[DC])
    store_days = placement.dc_service_time + net.store_lead_time
    if not plant and dc and placement.dc_service_time == 0:
        return "Central buffer at the DC"
    if plant and not dc:
        return "Plant buffer, DC as cross-dock, stores buffer the gap"
    if plant and dc and placement.plant_service_time == 0 and placement.dc_service_time == 0:
        return "Every stage buffers its own lead time"
    if not plant and not dc:
        return "Stores carry everything"
    parts = [n for n, h in ((PLANT, plant), (DC, dc)) if h]
    return f"Buffers at {' and '.join(parts)}, stores cover {store_days} days"


def compare(net: ToyNetwork) -> pd.DataFrame:
    """One row per objective plus the uncoordinated baseline, all three KPIs."""
    rows = []
    for key, label in OBJECTIVES.items():
        p = optimise(net, key)
        rows.append({"objective": key, "label": label,
                     "strategy": strategy_name(net, p),
                     "plant_service_time": p.plant_service_time,
                     "dc_service_time": p.dc_service_time, **p.kpis})
    base = every_stage_for_itself(net)
    rows.append({"objective": "baseline", "label": "Every stage for itself (no coordination)",
                 "strategy": strategy_name(net, base),
                 "plant_service_time": 0, "dc_service_time": 0, **base.kpis})
    return pd.DataFrame(rows).set_index("objective")


def placement_by_objective(net: ToyNetwork) -> pd.DataFrame:
    """Long table: safety stock per node per objective, for a grouped chart."""
    frames = []
    for key, label in OBJECTIVES.items():
        p = optimise(net, key)
        frames.append(p.nodes.assign(objective=key, objective_label=label))
    return pd.concat(frames, ignore_index=True)


def with_store(net: ToyNetwork, index: int, **changes) -> ToyNetwork:
    """Return a copy of the network with one store's demand changed."""
    stores = list(net.stores)
    stores[index] = replace(stores[index], **changes)
    return replace(net, stores=tuple(stores))
