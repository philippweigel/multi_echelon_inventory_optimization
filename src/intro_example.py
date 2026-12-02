"""The smallest network that still shows what MEIO decides: one DC, a few stores.

The "Start here" tab (`learning_example`) already needs a plant, a DC, three
stores and an objective choice. This module is one step simpler and exists for
the very first minutes with the topic: one distribution centre that buys from a
supplier and supplies ``n`` identical stores. There is a single decision --
**how many days the DC promises its stores** -- and that decision alone moves
the safety stock between the two levels:

* the DC promises **0 days** ("always from stock"): the DC buffers the
  supplier lead time for all stores together, every store only buffers its own
  short delivery leg. This is also what you get when every site plans for
  itself and covers its own lead time.
* the DC promises **the full supplier lead time**: the DC is a pure
  cross-dock and every store buffers the whole chain on its own.

Two forces decide which end is cheaper, and the tab exists to make them
visible:

* **Pooling.** The DC sees the stores' demand added up. Swings in one store
  partly cancel swings in another, so the combined swing is smaller than the
  sum: ``sigma_pooled = sigma * sqrt(n + n (n - 1) rho)`` for ``n`` stores with
  pairwise correlation ``rho``. Central stock is the cheaper way to cover the
  same days.
* **Splitting.** Safety stock grows with the *square root* of the days it must
  cover. Two buffers covering 14 + 2 days hold more than one buffer covering 16,
  because ``sqrt(14) + sqrt(2) > sqrt(16)``.

Few stores, demand that moves together or a short supplier lead time make the
split cost more than pooling saves; many independent stores make pooling win.

The arithmetic is the guaranteed-service model of `meio_gsm` with the same
simplifications as `learning_example` (normal demand, fixed lead times, safety
stock only, one service level everywhere). Total stock is concave in the DC's
promise, so the optimum always sits at one of the two ends -- the tab says so
rather than hiding it, because it is a genuinely useful thing to know.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd
from scipy.stats import norm

DC, STORES = "DC", "Stores"


@dataclass(frozen=True)
class IntroNetwork:
    """Every parameter of the intro example. Defaults are synthetic.

    With the defaults, pooling wins clearly (four independent stores, a long
    supplier lead time). Two stores, or demand that moves together, flip the
    answer -- which is the lesson.
    """

    n_stores: int = 4
    daily_mean: float = 100.0         # units per store and day (sets days of cover)
    daily_std: float = 30.0           # day-to-day swing per store
    correlation: float = 0.0          # 0 = independent stores, 1 = identical swings
    supplier_lead_time: int = 14      # days, supplier -> DC
    store_lead_time: int = 2          # days, DC -> every store
    service_level: float = 0.98
    # Equal by default, so units and euros tell the same story on first
    # contact. The tab lets the user make the store more expensive.
    dc_holding_cost: float = 3.0      # € per unit and year
    store_holding_cost: float = 3.0   # € per unit and year

    def __post_init__(self) -> None:
        if self.n_stores < 1:
            raise ValueError("need at least one store")
        if not 0.0 <= self.correlation <= 1.0:
            raise ValueError("correlation must lie in [0, 1]")
        if not 0.5 <= self.service_level < 1.0:
            raise ValueError("service level must lie in [0.5, 1)")

    @property
    def z(self) -> float:
        return float(norm.ppf(self.service_level))

    @property
    def summed_std(self) -> float:
        """What the stores' swings add up to if nothing cancels."""
        return self.n_stores * self.daily_std

    @property
    def pooled_std(self) -> float:
        """The swing of the DC's combined demand."""
        n, rho = self.n_stores, self.correlation
        return self.daily_std * math.sqrt(n + n * (n - 1) * rho)

    @property
    def pooling_reduction(self) -> float:
        """Share of the summed swing that cancels out at the DC."""
        if self.summed_std == 0:
            return 0.0
        return 1.0 - self.pooled_std / self.summed_std


@dataclass(frozen=True)
class Placement:
    dc_promise: int        # days the DC promises its stores
    dc_days: int           # days the DC must bridge from its own stock
    store_days: int        # days every store must bridge
    dc_units: float
    store_units: float     # all stores together
    per_store_units: float
    total_units: float
    holding_cost: float    # € per year
    days_of_cover: float   # total safety stock in days of network demand


def evaluate(net: IntroNetwork, dc_promise: int) -> Placement:
    if not 0 <= dc_promise <= net.supplier_lead_time:
        raise ValueError("the DC can promise between 0 days and its supplier lead time")
    dc_days = net.supplier_lead_time - dc_promise
    store_days = dc_promise + net.store_lead_time
    dc_units = net.z * net.pooled_std * math.sqrt(dc_days)
    per_store = net.z * net.daily_std * math.sqrt(store_days)
    store_units = net.n_stores * per_store
    total = dc_units + store_units
    demand = net.n_stores * net.daily_mean
    return Placement(
        dc_promise=dc_promise, dc_days=dc_days, store_days=store_days,
        dc_units=dc_units, store_units=store_units, per_store_units=per_store,
        total_units=total,
        holding_cost=dc_units * net.dc_holding_cost + store_units * net.store_holding_cost,
        days_of_cover=total / demand if demand > 0 else 0.0,
    )


def central(net: IntroNetwork) -> Placement:
    """The DC always delivers from stock; every site covers its own lead time."""
    return evaluate(net, 0)


def at_the_stores(net: IntroNetwork) -> Placement:
    """The DC passes goods straight through; every store covers the whole chain."""
    return evaluate(net, net.supplier_lead_time)


def all_placements(net: IntroNetwork) -> list[Placement]:
    return [evaluate(net, s) for s in range(net.supplier_lead_time + 1)]


def optimise(net: IntroNetwork, measure: str = "cost") -> Placement:
    """Cheapest promise by holding cost (``"cost"``) or by units (``"units"``).

    Ties go to the shorter promise: delivering from stock is the better
    service to the stores at equal cost.
    """
    key = {"cost": lambda p: p.holding_cost, "units": lambda p: p.total_units}[measure]
    return min(all_placements(net), key=lambda p: (round(key(p), 9), p.dc_promise))


def strategy_name(net: IntroNetwork, p: Placement) -> str:
    if p.dc_promise == 0:
        return "Central buffer at the DC"
    if p.dc_promise == net.supplier_lead_time:
        return "Every store for itself"
    return "Split between DC and stores"


def curve(net: IntroNetwork) -> pd.DataFrame:
    """Safety stock at each level for every promise the DC could make."""
    rows = []
    for p in all_placements(net):
        rows.append({"dc_promise": p.dc_promise, "location": DC,
                     "units": p.dc_units, "total_units": p.total_units,
                     "holding_cost": p.holding_cost})
        rows.append({"dc_promise": p.dc_promise, "location": STORES,
                     "units": p.store_units, "total_units": p.total_units,
                     "holding_cost": p.holding_cost})
    return pd.DataFrame(rows)
