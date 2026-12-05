"""Guess the safety days, then compare with the optimum.

The simplest hands-on version of the question MEIO answers. One supplier
delivers to a central warehouse in a fixed 14 days. The central warehouse
supplies three local warehouses whose own lead times differ widely (5, 14 and
90 days by default). Every local warehouse promises its customers 99 %.

The user does what a planner does today: types in **safety days** for every
location. The module then answers two questions:

1. **What does that guess deliver?** Its stock, its holding cost, and the
   service level each local warehouse actually reaches with it.
2. **What is the cheapest setting that reaches 99 % everywhere?** And how much
   stock the difference is.

The arithmetic is the guaranteed-service model of `meio_gsm`, cut down to one
decision, exactly as in `intro_example`: the number of days the central
warehouse *promises* its local warehouses (0 = always from stock, 14 = it holds
nothing and passes the supplier lead time on).

* central warehouse covers ``14 - promise`` days with the pooled swing
  ``sqrt(sum sigma_j^2)`` of the three local warehouses (independent demand);
* local warehouse ``j`` covers ``promise + L_j`` days with its own swing.

Safety stock at a location = ``z * sqrt(days * sigma_d^2 + d^2 * sigma_L^2)``:
the swing of demand over the days it covers, plus the swing of the lead time
itself (``sigma_L`` in days) times the daily demand. With ``sigma_L = 0`` this
is the familiar ``z * sigma_d * sqrt(days)``.

Who carries a lead-time swing: each local warehouse always carries its own.
The supplier's swing is carried by whoever covers the supplier lead time, in
proportion -- all by the central warehouse at promise 0, all passed on to the
local warehouses at promise 14. A teaching simplification, exact at both ends.

How a guess is read
-------------------
The guess is turned back into the same picture. The central warehouse's
safety stock is enough to bridge ``(SS_cw / z)^2 / v`` days at 99 %, where
``v`` is its variance per covered day;
whatever it cannot bridge of its 14 days becomes a delay the local warehouses
must absorb. Each local warehouse then has to cover that delay plus its own
lead time, and its service level is ``Phi(SS_j / (sigma_j sqrt(days)))``.
Central stock beyond 14 days of cover buys nothing.

This keeps the guess and the optimum on one consistent model, which is what
makes the comparison fair. It is a teaching simplification: normal demand,
fixed lead times, safety stock only (cycle stock from order sizes does not
depend on where the buffer sits), and "service level" meaning the chance of
not running out during a replenishment cycle.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd
from scipy.stats import norm

SUPPLIER_LEAD_TIME = 14      # days, supplier -> central warehouse (fixed)
SERVICE_LEVEL = 0.99         # at every local warehouse (fixed)
CENTRAL = "Central warehouse"


@dataclass(frozen=True)
class Local:
    name: str
    lead_time: int           # days, central warehouse -> this local warehouse
    daily_mean: float        # units per day
    daily_std: float         # standard deviation of daily demand
    lead_time_std: float = 0.0   # standard deviation of the lead time, days


def _default_locals() -> tuple[Local, ...]:
    return (
        Local("Local A", 5, 100.0, 30.0),
        Local("Local B", 14, 60.0, 25.0),
        Local("Local C", 90, 40.0, 20.0),
    )


@dataclass(frozen=True)
class GuessNetwork:
    """Everything the user can set. Defaults are synthetic."""

    locals: tuple[Local, ...] = field(default_factory=_default_locals)
    # Equal by default, so units and euros tell the same story at first.
    supplier_lead_time_std: float = 0.0   # days, supplier -> central warehouse
    central_holding_cost: float = 3.0     # € per unit and year
    local_holding_cost: float = 3.0       # € per unit and year

    def __post_init__(self) -> None:
        if not self.locals:
            raise ValueError("need at least one local warehouse")
        for loc in self.locals:
            if min(loc.lead_time, loc.daily_mean, loc.daily_std, loc.lead_time_std) < 0:
                raise ValueError(f"{loc.name}: values must not be negative")

    @property
    def z(self) -> float:
        return float(norm.ppf(SERVICE_LEVEL))

    @property
    def central_mean(self) -> float:
        return sum(loc.daily_mean for loc in self.locals)

    @property
    def central_std(self) -> float:
        """Pooled swing: independent local swings partly cancel."""
        return math.sqrt(sum(loc.daily_std ** 2 for loc in self.locals))

    @property
    def names(self) -> list[str]:
        return [CENTRAL] + [loc.name for loc in self.locals]

    def daily_mean(self, name: str) -> float:
        if name == CENTRAL:
            return self.central_mean
        return next(loc.daily_mean for loc in self.locals if loc.name == name)


@dataclass(frozen=True)
class Setting:
    """One way of placing the safety stock, and what it achieves."""

    label: str
    promise: float                 # days the central warehouse effectively promises
    units: dict[str, float]        # safety stock per location
    service: dict[str, float]      # reached service level per local warehouse
    holding_cost: float            # € per year

    @property
    def total_units(self) -> float:
        return sum(self.units.values())

    @property
    def min_service(self) -> float:
        return min(self.service.values())

    def safety_days(self, net: GuessNetwork) -> dict[str, float]:
        out = {}
        for name, u in self.units.items():
            mean = net.daily_mean(name)
            out[name] = u / mean if mean > 0 else 0.0
        return out


def _cost(net: GuessNetwork, units: dict[str, float]) -> float:
    return sum(u * (net.central_holding_cost if n == CENTRAL else net.local_holding_cost)
               for n, u in units.items())


def _central_variance(net: GuessNetwork, days: float) -> float:
    """Variance of central demand over ``days`` of the supplier lead time it covers.

    Demand part: ``days * sigma_cw^2``. Lead-time part: ``D^2 * sigma_L^2``,
    carried in proportion to the share of the supplier lead time the central
    warehouse covers (all of it at promise 0, none at promise 14).
    """
    share = days / SUPPLIER_LEAD_TIME
    return (days * net.central_std ** 2
            + share * (net.central_mean * net.supplier_lead_time_std) ** 2)


def _local_variance(net: GuessNetwork, loc: Local, delay: float) -> float:
    """Variance of a local warehouse's demand over the days it must cover.

    It covers its own lead time plus the central warehouse's delay, and carries
    its own lead-time swing plus the passed-on share of the supplier's.
    """
    share = delay / SUPPLIER_LEAD_TIME
    return ((delay + loc.lead_time) * loc.daily_std ** 2
            + loc.daily_mean ** 2 * (loc.lead_time_std ** 2
                                     + share * net.supplier_lead_time_std ** 2))


def at_promise(net: GuessNetwork, promise: int, label: str = "") -> Setting:
    """The 99 %-everywhere stock for a given central promise."""
    if not 0 <= promise <= SUPPLIER_LEAD_TIME:
        raise ValueError("promise must lie between 0 and the supplier lead time")
    units = {CENTRAL: net.z * math.sqrt(_central_variance(net, SUPPLIER_LEAD_TIME - promise))}
    for loc in net.locals:
        units[loc.name] = net.z * math.sqrt(_local_variance(net, loc, promise))
    return Setting(label or f"Promise {promise} d", float(promise), units,
                   {loc.name: SERVICE_LEVEL for loc in net.locals}, _cost(net, units))


def all_promises(net: GuessNetwork) -> list[Setting]:
    return [at_promise(net, s) for s in range(SUPPLIER_LEAD_TIME + 1)]


def optimum(net: GuessNetwork) -> Setting:
    """Cheapest by holding cost; ties go to the shorter promise."""
    best = min(all_promises(net), key=lambda s: (round(s.holding_cost, 9), s.promise))
    return Setting("Optimum", best.promise, best.units, best.service, best.holding_cost)


def single_echelon(net: GuessNetwork) -> Setting:
    """Single-echelon optimisation (SEIO): every location planned on its own.

    Each location sets the cheapest safety stock that reaches 99 % over its
    *own* replenishment lead time, as if its supplier always delivered on
    time: the central warehouse covers the supplier's 14 days, each local
    warehouse its own link. On this model that is the promise-0 setting --
    one of the two candidates MEIO compares, so MEIO can never do worse, and
    the gap is exactly what planning the network as a whole adds.
    """
    s = at_promise(net, 0)
    return Setting("Single-echelon (SEIO)", 0.0, s.units, s.service, s.holding_cost)


rule_of_thumb = single_echelon   # the earlier name


def evaluate_guess(net: GuessNetwork, safety_days: dict[str, float],
                   label: str = "Your guess") -> Setting:
    """What a set of safety days actually delivers on this model."""
    units = {n: max(0.0, float(safety_days.get(n, 0.0))) * net.daily_mean(n)
             for n in net.names}
    per_day = _central_variance(net, 1.0)   # the variance is linear in the days
    if per_day > 0:
        bridged = (units[CENTRAL] / net.z) ** 2 / per_day
    else:
        bridged = float(SUPPLIER_LEAD_TIME)
    delay = max(0.0, SUPPLIER_LEAD_TIME - bridged)
    service = {}
    for loc in net.locals:
        spread = math.sqrt(_local_variance(net, loc, delay))
        service[loc.name] = 1.0 if spread == 0 else float(norm.cdf(units[loc.name] / spread))
    return Setting(label, delay, units, service, _cost(net, units))


def comparison(net: GuessNetwork, settings: dict[str, Setting]) -> pd.DataFrame:
    """One row per location and setting: safety days, units, service."""
    rows = []
    for label, s in settings.items():
        days = s.safety_days(net)
        for name in net.names:
            rows.append({"setting": label, "location": name, "days": days[name],
                         "units": s.units[name], "service": s.service.get(name)})
    return pd.DataFrame(rows)


def summary(settings: dict[str, Setting], reference: str) -> pd.DataFrame:
    """One row per setting: totals, and how much more stock than ``reference``."""
    ref = settings[reference]
    rows = []
    for label, s in settings.items():
        rows.append({
            "setting": label, "units": s.total_units, "holding_cost": s.holding_cost,
            "min_service": s.min_service,
            "extra_units": s.total_units - ref.total_units,
            "extra_share": ((s.total_units - ref.total_units) / s.total_units
                            if s.total_units > 0 else 0.0),
        })
    return pd.DataFrame(rows)


def curve(net: GuessNetwork) -> pd.DataFrame:
    """Holding cost and units for every promise, split central vs local."""
    rows = []
    for s in all_promises(net):
        local = sum(u for n, u in s.units.items() if n != CENTRAL)
        rows.append({"promise": int(s.promise), "level": CENTRAL,
                     "units": s.units[CENTRAL], "holding_cost": s.holding_cost,
                     "total_units": s.total_units})
        rows.append({"promise": int(s.promise), "level": "Local warehouses",
                     "units": local, "holding_cost": s.holding_cost,
                     "total_units": s.total_units})
    return pd.DataFrame(rows)
