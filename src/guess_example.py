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

Safety stock at a location = ``z * sigma * sqrt(days to cover)``.

How a guess is read
-------------------
The guess is turned back into the same picture. The central warehouse's
safety stock is enough to bridge ``(SS_cw / (z sigma_cw))^2`` days at 99 %;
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
    central_holding_cost: float = 3.0     # € per unit and year
    local_holding_cost: float = 3.0       # € per unit and year

    def __post_init__(self) -> None:
        if not self.locals:
            raise ValueError("need at least one local warehouse")
        for loc in self.locals:
            if loc.lead_time < 0 or loc.daily_mean < 0 or loc.daily_std < 0:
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


def at_promise(net: GuessNetwork, promise: int, label: str = "") -> Setting:
    """The 99 %-everywhere stock for a given central promise."""
    if not 0 <= promise <= SUPPLIER_LEAD_TIME:
        raise ValueError("promise must lie between 0 and the supplier lead time")
    units = {CENTRAL: net.z * net.central_std * math.sqrt(SUPPLIER_LEAD_TIME - promise)}
    for loc in net.locals:
        units[loc.name] = net.z * loc.daily_std * math.sqrt(promise + loc.lead_time)
    return Setting(label or f"Promise {promise} d", float(promise), units,
                   {loc.name: SERVICE_LEVEL for loc in net.locals}, _cost(net, units))


def all_promises(net: GuessNetwork) -> list[Setting]:
    return [at_promise(net, s) for s in range(SUPPLIER_LEAD_TIME + 1)]


def optimum(net: GuessNetwork) -> Setting:
    """Cheapest by holding cost; ties go to the shorter promise."""
    best = min(all_promises(net), key=lambda s: (round(s.holding_cost, 9), s.promise))
    return Setting("Optimum", best.promise, best.units, best.service, best.holding_cost)


def rule_of_thumb(net: GuessNetwork) -> Setting:
    """Every location covers its own lead time at 99 % (planned in isolation)."""
    s = at_promise(net, 0)
    return Setting("Each covers its own lead time", 0.0, s.units, s.service, s.holding_cost)


def evaluate_guess(net: GuessNetwork, safety_days: dict[str, float],
                   label: str = "Your guess") -> Setting:
    """What a set of safety days actually delivers on this model."""
    units = {n: max(0.0, float(safety_days.get(n, 0.0))) * net.daily_mean(n)
             for n in net.names}
    sigma_cw = net.central_std
    if sigma_cw > 0:
        bridged = (units[CENTRAL] / (net.z * sigma_cw)) ** 2
    else:
        bridged = float(SUPPLIER_LEAD_TIME)
    delay = max(0.0, SUPPLIER_LEAD_TIME - bridged)
    service = {}
    for loc in net.locals:
        days = delay + loc.lead_time
        spread = loc.daily_std * math.sqrt(days)
        service[loc.name] = 1.0 if spread == 0 else float(norm.cdf(units[loc.name] / spread))
    return Setting(label, delay, units, service, _cost(net, units))


def comparison(net: GuessNetwork, guess: Setting, best: Setting) -> pd.DataFrame:
    """One row per location: guess vs optimum."""
    g_days, b_days = guess.safety_days(net), best.safety_days(net)
    rows = []
    for name in net.names:
        rows.append({
            "location": name,
            "guess_days": g_days[name], "optimal_days": b_days[name],
            "guess_units": guess.units[name], "optimal_units": best.units[name],
            "guess_service": guess.service.get(name),
            "optimal_service": best.service.get(name),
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
