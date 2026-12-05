"""How SEIO and MEIO decide, step by step: the arithmetic behind the walkthrough.

One supplier delivers to a central warehouse in 14 days; the central warehouse
delivers to ``n`` identical stores in 5 days. Every store sells 100 units a day
with a typical swing of 30, and must reach 99 % service. That is all.

The rule for safety stock everywhere: ``z * swing * sqrt(days to cover)``.

* **SEIO** -- every location protects itself against its own delivery time:
  the central warehouse covers 14 days, every store covers 5.
* **MEIO** -- looks at the whole chain and asks *who* should cover the
  supplier's 14 days. Option A: the central warehouse (the same placement as
  SEIO). Option B: nobody in the middle; every store covers 14 + 5 days. It
  takes whichever needs less stock.

Two forces decide between A and B, and the walkthrough shows both:

* **Splitting costs extra.** ``sqrt(14) + sqrt(5) > sqrt(19)``: two buffers in a
  row hold more than one buffer over the same days. Favours B.
* **Sharing saves.** The central warehouse sees the stores' swings added up,
  and independent swings partly cancel: ``sqrt(n) * 30`` instead of ``n * 30``.
  Favours A, more so the more stores there are.

This is the same guaranteed-service logic as `guess_example`, cut down to
identical stores so every number can be checked by hand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from scipy.stats import norm

SERVICE_LEVEL = 0.99
SUPPLIER_DAYS = 14
STORE_DAYS = 5
DAILY_SALES = 100.0
DAILY_SWING = 30.0


def z() -> float:
    return float(norm.ppf(SERVICE_LEVEL))


def safety_stock(swing: float, days: float) -> float:
    """``z * swing * sqrt(days)``: the one formula on the page."""
    return z() * swing * math.sqrt(days)


def pooled_swing(n_stores: int, swing: float = DAILY_SWING) -> float:
    """The central warehouse's swing: independent swings partly cancel."""
    return swing * math.sqrt(n_stores)


@dataclass(frozen=True)
class Plan:
    name: str
    central_days: int        # days the central warehouse covers
    store_days: int          # days every store covers
    central_units: float
    per_store_units: float
    n_stores: int

    @property
    def store_units(self) -> float:
        return self.per_store_units * self.n_stores

    @property
    def total_units(self) -> float:
        return self.central_units + self.store_units


def plan(n_stores: int, central_days: int, name: str) -> Plan:
    store_days = SUPPLIER_DAYS - central_days + STORE_DAYS
    return Plan(name, central_days, store_days,
                safety_stock(pooled_swing(n_stores), central_days),
                safety_stock(DAILY_SWING, store_days), n_stores)


def option_a(n_stores: int) -> Plan:
    """Central warehouse covers the supplier's days; stores their own 5."""
    return plan(n_stores, SUPPLIER_DAYS, "A: buffer in the central warehouse")


def option_b(n_stores: int) -> Plan:
    """No buffer in the middle; every store covers the whole chain."""
    return plan(n_stores, 0, "B: buffer only in the stores")


def seio(n_stores: int) -> Plan:
    """Every location planned on its own -- always option A."""
    return option_a(n_stores)


def meio(n_stores: int) -> Plan:
    """The whole chain planned together: the option that needs less stock."""
    return min(option_a(n_stores), option_b(n_stores), key=lambda p: p.total_units)


def break_even_stores() -> int:
    """The smallest number of stores from which the central buffer wins."""
    n = 1
    while option_a(n).total_units >= option_b(n).total_units:
        n += 1
    return n
