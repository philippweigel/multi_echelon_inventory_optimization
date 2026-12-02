"""The smallest network that still shows what MEIO decides: one DC, a few stores.

The second tab (`learning_example`) already needs a plant, a DC, three stores
and an objective choice. This module is one step simpler and exists for the
very first minutes with the topic: one distribution centre that buys from a
supplier and supplies ``n`` identical stores.

**The customer promise is fixed.** Stores serve customers at a service level
of 99% by default -- the probability that a store does not run out while it
waits for replenishment. Everything else is a means to that end. Two internal
decisions move the safety stock around without touching the promise:

1. **How many days the DC promises its stores** (``dc_promise``).

   * ``0`` days: the DC delivers from stock, so it buffers the supplier lead
     time for all stores together and every store only buffers its own short
     delivery leg.
   * the full supplier lead time: the DC is a pure cross-dock and every store
     buffers the whole chain on its own.

2. **How reliably the DC keeps that promise** (``dc_service_level``).

   A DC at 99% is almost never late. A DC at 70% is late now and then; the
   stores then wait for the shortfall, so they need a little more stock to
   keep *their* 99%. Whether that is a good trade is exactly what MEIO
   computes.

Three forces decide the answer, and the tab exists to make them visible:

* **Pooling.** The DC sees the stores' demand added up. Swings in one store
  partly cancel swings in another, so the combined swing is smaller than the
  sum: ``sigma_pooled = sigma * sqrt(n + n (n - 1) rho)`` for ``n`` stores with
  pairwise correlation ``rho``.
* **Splitting.** Safety stock grows with the *square root* of the days it must
  cover. Two buffers covering 14 + 2 days hold more than one covering 16.
* **Double buffering.** If the DC *and* the stores both aim for 99%, the stores
  are protected twice. Letting the DC run leaner usually costs the stores far
  less extra stock than it saves at the DC.

The model
---------

DC: base-stock policy over the days it must bridge, ``T = L - S``. Its safety
stock is ``z_DC * sigma_pooled * sqrt(T)``. Its shortfall at the moment an
order is due, ``B = max(D_T - base stock, 0)`` with normal ``D_T``, is a
censored normal; each store waits for its share ``B / n``.

Store: must bridge ``S + L_store`` days of its own demand **plus** its share of
the DC's shortfall. The two are independent (the DC's shortfall comes from
demand already seen, the store's risk from demand still to come), so the store
picks the base stock at which the *convolution* of a normal and a censored
normal reaches its service level. That is computed numerically, not with a
normal approximation: the shortfall has a point mass at zero and a long tail,
and a normal approximation lets the store miss 99% by up to a point at a lean
DC. `tests/test_intro_example.py` checks the result against a day-by-day
simulation.

When the DC's service level approaches 100%, the shortfall vanishes and the
model is the guaranteed-service model of `meio_gsm`. Simplifications: normal
demand, fixed lead times, identical stores, the DC rations shortfalls in
proportion to what each store ordered, and only safety stock is placed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.stats import norm

DC, STORES = "DC", "Stores"

STORE_SERVICE_LEVEL = 0.99

# DC service levels the optimiser and the chart try. 50% is the floor: below it
# the DC would hold negative safety stock.
DC_SERVICE_GRID = (0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90,
                   0.95, 0.97, 0.98, 0.99, 0.995)

# Integration grid for the DC's shortfall: standard-normal values above the
# DC's z, out to eight standard deviations.
_U = np.linspace(0.0, 8.0, 801)
_DU = float(_U[1] - _U[0])


@dataclass(frozen=True)
class IntroNetwork:
    """Every parameter of the intro example. Defaults are synthetic.

    The defaults start from what a company planning each site on its own
    typically does: every location aims for the same 99%. Moving the DC's
    service level down then shows the double buffer disappear.
    """

    n_stores: int = 4
    daily_mean: float = 100.0         # units per store and day (sets days of cover)
    daily_std: float = 30.0           # day-to-day swing per store
    correlation: float = 0.0          # 0 = independent stores, 1 = identical swings
    supplier_lead_time: int = 14      # days, supplier -> DC
    store_lead_time: int = 2          # days, DC -> every store
    store_service_level: float = STORE_SERVICE_LEVEL
    dc_service_level: float = STORE_SERVICE_LEVEL
    # Equal by default, so units and euros tell the same story on first
    # contact. The tab lets the user make the store more expensive.
    dc_holding_cost: float = 3.0      # € per unit and year
    store_holding_cost: float = 3.0   # € per unit and year

    def __post_init__(self) -> None:
        if self.n_stores < 1:
            raise ValueError("need at least one store")
        if not 0.0 <= self.correlation <= 1.0:
            raise ValueError("correlation must lie in [0, 1]")
        for level in (self.store_service_level, self.dc_service_level):
            if not 0.5 <= level < 1.0:
                raise ValueError("service levels must lie in [0.5, 1)")

    @property
    def store_z(self) -> float:
        return float(norm.ppf(self.store_service_level))

    @property
    def dc_z(self) -> float:
        return float(norm.ppf(self.dc_service_level))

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
    dc_promise: int             # days the DC promises its stores
    dc_service_level: float     # how often the DC keeps that promise
    dc_days: int                # days the DC must bridge from its own stock
    store_days: int             # days every store must bridge, before any wait
    dc_units: float
    store_units: float          # all stores together
    per_store_units: float
    total_units: float
    holding_cost: float         # € per year
    days_of_cover: float        # total safety stock in days of network demand
    expected_wait_days: float   # average extra wait a store order sees at the DC
    store_extra_units: float    # store stock that only covers the DC's lateness


def _store_buffer(net: IntroNetwork, store_days: int, dc_spread: float) -> float:
    """Safety stock one store needs to hold its service level.

    ``dc_spread`` is the standard deviation of the DC's demand over the days it
    bridges. The store must cover its own lead-time demand (normal) plus its
    share of the DC's shortfall (censored normal); this returns the quantile of
    that sum above its mean lead-time demand.
    """
    z_store = net.store_z
    b = net.daily_std * math.sqrt(store_days)
    if dc_spread <= 0.0:
        return z_store * b

    k = net.dc_z
    u = k + _U
    weight = norm.pdf(u)
    share = dc_spread * (u - k) / net.n_stores     # this store's wait, in units
    on_time = norm.cdf(k)
    b = max(b, 1e-9)

    def service(x: float) -> float:
        late = np.trapezoid(weight * norm.cdf((x - share) / b), dx=_DU)
        return on_time * norm.cdf(x / b) + late - net.store_service_level

    top = z_store * b + dc_spread * (8.0 + abs(k)) / net.n_stores + 1.0
    return float(brentq(service, -10.0 * b - 1.0, top, xtol=1e-6))


def evaluate(net: IntroNetwork, dc_promise: int) -> Placement:
    if not 0 <= dc_promise <= net.supplier_lead_time:
        raise ValueError("the DC can promise between 0 days and its supplier lead time")
    dc_days = net.supplier_lead_time - dc_promise
    store_days = dc_promise + net.store_lead_time
    spread = net.pooled_std * math.sqrt(dc_days)
    dc_units = net.dc_z * spread
    per_store = _store_buffer(net, store_days, spread)
    store_units = net.n_stores * per_store
    plain = net.n_stores * net.store_z * net.daily_std * math.sqrt(store_days)
    total = dc_units + store_units
    demand = net.n_stores * net.daily_mean
    k = net.dc_z
    expected_short = spread * (norm.pdf(k) - k * (1.0 - norm.cdf(k)))
    return Placement(
        dc_promise=dc_promise, dc_service_level=net.dc_service_level,
        dc_days=dc_days, store_days=store_days,
        dc_units=dc_units, store_units=store_units, per_store_units=per_store,
        total_units=total,
        holding_cost=dc_units * net.dc_holding_cost + store_units * net.store_holding_cost,
        days_of_cover=total / demand if demand > 0 else 0.0,
        expected_wait_days=expected_short / demand if demand > 0 else 0.0,
        store_extra_units=store_units - plain,
    )


def central(net: IntroNetwork) -> Placement:
    """The DC delivers from stock; every site covers its own lead time."""
    return evaluate(net, 0)


def at_the_stores(net: IntroNetwork) -> Placement:
    """The DC passes goods straight through; every store covers the whole chain."""
    return evaluate(net, net.supplier_lead_time)


def all_placements(net: IntroNetwork) -> list[Placement]:
    """Every promise, at the network's own DC service level."""
    return [evaluate(net, s) for s in range(net.supplier_lead_time + 1)]


def _key(measure: str):
    return {"cost": lambda p: p.holding_cost, "units": lambda p: p.total_units}[measure]


def optimise(net: IntroNetwork, measure: str = "cost") -> Placement:
    """Cheapest promise at the network's DC service level.

    Ties go to the shorter promise: delivering from stock is the better
    service to the stores at equal cost.
    """
    key = _key(measure)
    return min(all_placements(net), key=lambda p: (round(key(p), 6), p.dc_promise))


def optimise_both(net: IntroNetwork, measure: str = "cost") -> Placement:
    """Cheapest combination of promise and DC service level.

    Ties go to the higher DC service level, then the shorter promise: at equal
    cost, a more reliable DC is the better deal for the stores.
    """
    key = _key(measure)
    best = None
    for level in DC_SERVICE_GRID:
        for p in all_placements(replace(net, dc_service_level=level)):
            rank = (round(key(p), 6), -level, p.dc_promise)
            if best is None or rank < best[0]:
                best = (rank, p)
    return best[1]


def everyone_at_store_level(net: IntroNetwork, measure: str = "cost") -> Placement:
    """The single-site habit: the DC aims for the same service as the stores,
    and the cheaper of the two placements is picked."""
    return optimise(replace(net, dc_service_level=net.store_service_level), measure)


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


def service_curve(net: IntroNetwork, dc_promise: int) -> pd.DataFrame:
    """Safety stock at each level for every DC service level on the grid, at a
    fixed promise. The stores hold their own service level throughout."""
    rows = []
    for level in DC_SERVICE_GRID:
        p = evaluate(replace(net, dc_service_level=level), dc_promise)
        for location, units in ((DC, p.dc_units), (STORES, p.store_units)):
            rows.append({"dc_service_level": level, "location": location,
                         "units": units, "total_units": p.total_units,
                         "holding_cost": p.holding_cost})
    return pd.DataFrame(rows)
