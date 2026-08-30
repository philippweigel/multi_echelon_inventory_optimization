"""
Generate the synthetic SAP extract for the NordBev case study.

The output in data/raw/ is shaped like what you actually get when somebody runs
SE16 / MB51 against a production system and mails you the files: SAP table and
field names, mixed date and decimal formats, cp1252 encoding, header/item split
between MKPF and MSEG, 18-character material numbers in some tables and
unpadded ones in others, plus the usual master-data neglect.

Nothing here is a real company's data. The movement history is produced by
simulating the network under the *as-is* planning policy, so the numbers hang
together: goods receipts follow goods issues, stock levels are consistent with
the maintained safety stocks, and upstream demand is genuinely derived from
downstream ordering rather than invented independently.

Run:  python -m src.generate_sap_data
"""

from __future__ import annotations

import sys
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

MANDT = "800"


def alpha_pad(matnr: str) -> str:
    """SAP ALPHA conversion: numeric material numbers are stored 18-char padded."""
    return matnr.zfill(18) if matnr.isdigit() else matnr


def de_num(value: float, decimals: int = 3) -> str:
    """German decimal notation, as produced by a DACH-locale SAP export."""
    return f"{value:,.{decimals}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def sap_date(d: date) -> str:
    """SAP internal date format YYYYMMDD."""
    return d.strftime("%Y%m%d")


def de_date(d: date) -> str:
    """Date as maintained by hand in a Z-table."""
    return d.strftime("%d.%m.%Y")


# ---------------------------------------------------------------------------
# Material master
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MaterialDef:
    matnr: str
    mtart: str  # ROH | HALB | FERT
    meins: str  # KAR | L | ST
    matkl: str
    name_de: str
    name_en: str
    kind: str  # FG | CONC | PKG
    family: str | None
    price: float
    beskz: str  # E = in-house, F = external


def build_materials() -> dict[str, MaterialDef]:
    """Assign material numbers from the type-specific number ranges."""
    materials: dict[str, MaterialDef] = {}

    for i, fam in enumerate(cfg.FAMILIES):
        size = f"{fam.bottle_size_l:.2f}".replace(".", ",").rstrip("0").rstrip(",")
        fg = str(cfg.MATNR_RANGE_FERT + 13 * (i + 1))
        materials[fg] = MaterialDef(
            matnr=fg,
            mtart="FERT",
            meins="KAR",
            matkl=f"GETR-{fam.segment}",
            name_de=f"{fam.name_de} {size}L {fam.pack_size}er Träger",
            name_en=f"{fam.name_en} {size}L {fam.pack_size}-pack",
            kind="FG",
            family=fam.code,
            price=fam.price_fg_eur,
            beskz="E",
        )
        conc = str(cfg.MATNR_RANGE_HALB + 13 * (i + 1))
        materials[conc] = MaterialDef(
            matnr=conc,
            mtart="HALB",
            meins="L",
            matkl=f"KONZ-{fam.segment}",
            name_de=f"Konzentrat {fam.name_de}",
            name_en=f"Concentrate {fam.name_en}",
            kind="CONC",
            family=fam.code,
            price=fam.price_conc_eur,
            beskz="E",
        )

    for i, pkg in enumerate(cfg.PACKAGING):
        matnr = str(cfg.MATNR_RANGE_ROH + 17 * (i + 1))
        materials[matnr] = MaterialDef(
            matnr=matnr,
            mtart="ROH",
            meins="ST",
            matkl=pkg.matkl,
            name_de=pkg.name_de,
            name_en=pkg.name_en,
            kind="PKG",
            family=None,
            price=pkg.price_eur,
            beskz="F",
        )

    return materials


def material_index(materials: dict[str, MaterialDef]) -> dict[tuple[str, str], str]:
    """(kind, key) -> MATNR, where key is a family code or a packaging code."""
    idx: dict[tuple[str, str], str] = {}
    for m in materials.values():
        if m.kind in ("FG", "CONC"):
            idx[(m.kind, m.family)] = m.matnr
    for i, pkg in enumerate(cfg.PACKAGING):
        idx[("PKG", pkg.code)] = str(cfg.MATNR_RANGE_ROH + 17 * (i + 1))
    return idx


def bom_for_family(fam: cfg.Family, midx: dict[tuple[str, str], str]) -> list[tuple[str, float]]:
    """Components consumed per case of finished goods: (MATNR, quantity)."""
    preform = cfg.PREFORM_BY_SIZE[fam.bottle_size_l]
    closure = cfg.CLOSURE_BY_SEGMENT[fam.segment]
    label = cfg.LABEL_BY_SEGMENT[fam.segment]
    secondary = cfg.SECONDARY_BY_PACK[fam.pack_size]
    return [
        (midx[("CONC", fam.code)], fam.conc_l_per_case),
        (midx[("PKG", preform)], float(fam.pack_size)),
        (midx[("PKG", closure)], float(fam.pack_size)),
        (midx[("PKG", label)], float(fam.pack_size)),
        (midx[("PKG", secondary)], 1.0),
    ]


# ---------------------------------------------------------------------------
# Network of stocking nodes
# ---------------------------------------------------------------------------


@dataclass
class Node:
    """One stocking point: a material at a location."""

    key: str
    matnr: str
    werks: str
    echelon: str
    kind: str  # FG | CONC | PKG
    family: str | None
    supplier_key: str | None  # upstream node, None = external supplier
    replenishment: str  # STO | PRODUCTION | EXTERNAL
    # What the planner maintains (MARC-PLIFZ or MARC-DZEIT) and what physically
    # happens are two different numbers, and keeping them apart is the whole
    # point of measuring lead times from documents. For a stock transfer the
    # planned figure covers order-to-availability while the physical draw is
    # transit alone -- the wait for the next shipping day emerges from the
    # simulation rather than being assumed.
    lt_plan: int
    lt_physical: float
    lt_std: float
    review: int
    price: float
    meins: str
    components: list[tuple[str, float]] = field(default_factory=list)
    lot_size: float = 0.0
    moq: float = 0.0
    eisbe: float = 0.0  # maintained safety stock
    mean_est: float = 0.0  # provisional mean daily demand
    live_from: int = 0  # first simulation day this node exists


def node_key(matnr: str, werks: str) -> str:
    return f"{matnr}@{werks}"


def source_plant_for(dc: str, family: str) -> str:
    """First bottling plant in the DC's preference list that makes the family."""
    producers = cfg.FAMILY_PRODUCTION_PLANTS[family]
    for candidate in cfg.DC_SOURCING_PREFERENCE[dc]:
        if candidate in producers:
            return candidate
    raise ValueError(f"no source plant for {family} at {dc}")


def build_network(materials: dict[str, MaterialDef], rng: np.random.Generator) -> dict[str, Node]:
    midx = material_index(materials)
    nodes: dict[str, Node] = {}

    warmup = cfg.WARMUP_DAYS

    def go_live_day(werks: str) -> int:
        gl = cfg.PLANT_GO_LIVE.get(werks)
        if gl is None:
            return 0
        return warmup + (gl - cfg.HISTORY_START).days

    # --- central concentrate stock at plant 1000 (produced in house) ---------
    for fam in cfg.FAMILIES:
        matnr = midx[("CONC", fam.code)]
        lo, hi = cfg.PRODUCTION_DAYS[cfg.ECHELON_CENTRAL]
        lt = int(rng.integers(lo, hi + 1))
        key = node_key(matnr, cfg.CENTRAL_WERKS)
        nodes[key] = Node(
            key=key,
            matnr=matnr,
            werks=cfg.CENTRAL_WERKS,
            echelon=cfg.ECHELON_CENTRAL,
            kind="CONC",
            family=fam.code,
            supplier_key=None,
            replenishment="PRODUCTION",
            lt_plan=lt,
            lt_physical=lt,
            lt_std=max(1.0, 0.18 * lt),
            review=cfg.REVIEW_PERIOD_DAYS[cfg.ECHELON_CENTRAL],
            price=fam.price_conc_eur,
            meins="L",
        )

    # --- concentrate and finished goods at the bottling plants --------------
    for fam in cfg.FAMILIES:
        conc_matnr = midx[("CONC", fam.code)]
        fg_matnr = midx[("FG", fam.code)]
        for werks in cfg.FAMILY_PRODUCTION_PLANTS[fam.code]:
            transit, transit_std = cfg.TRANSIT_DAYS[(cfg.CENTRAL_WERKS, werks)]
            ckey = node_key(conc_matnr, werks)
            nodes[ckey] = Node(
                key=ckey,
                matnr=conc_matnr,
                werks=werks,
                echelon=cfg.ECHELON_BOTTLING,
                kind="CONC",
                family=fam.code,
                supplier_key=node_key(conc_matnr, cfg.CENTRAL_WERKS),
                replenishment="STO",
                # Planned delivery time is order-to-availability, not transit:
                # the supplying plant needs a day to pick and load before the
                # truck leaves. Setting PLIFZ to bare transit time is a common
                # master-data error and makes every delivery look late.
                lt_plan=transit + 1,
                lt_physical=transit,
                lt_std=transit_std,
                review=cfg.REVIEW_PERIOD_DAYS[cfg.ECHELON_BOTTLING],
                price=fam.price_conc_eur,
                meins="L",
            )

            lo, hi = cfg.PRODUCTION_DAYS[cfg.ECHELON_BOTTLING]
            lt = int(rng.integers(lo, hi + 1))
            fkey = node_key(fg_matnr, werks)
            nodes[fkey] = Node(
                key=fkey,
                matnr=fg_matnr,
                werks=werks,
                echelon=cfg.ECHELON_BOTTLING,
                kind="FG",
                family=fam.code,
                supplier_key=None,
                replenishment="PRODUCTION",
                lt_plan=lt,
                lt_physical=lt,
                lt_std=max(0.6, 0.25 * lt),
                review=cfg.REVIEW_PERIOD_DAYS[cfg.ECHELON_BOTTLING],
                price=fam.price_fg_eur,
                meins="KAR",
                components=[
                    (node_key(c_matnr, werks), qty) for c_matnr, qty in bom_for_family(fam, midx)
                ],
            )

    # --- packaging at the bottling plants (bought in) -----------------------
    used_packaging: dict[str, set[str]] = defaultdict(set)
    for fam in cfg.FAMILIES:
        for werks in cfg.FAMILY_PRODUCTION_PLANTS[fam.code]:
            for c_matnr, _ in bom_for_family(fam, midx):
                if materials[c_matnr].kind == "PKG":
                    used_packaging[werks].add(c_matnr)

    for werks, matnrs in used_packaging.items():
        for matnr in sorted(matnrs):
            pkg = next(p for p in cfg.PACKAGING if materials[matnr].name_de == p.name_de)
            lo, hi = cfg.EXTERNAL_LT_PACKAGING
            lt = int(rng.integers(lo, hi + 1))
            key = node_key(matnr, werks)
            nodes[key] = Node(
                key=key,
                matnr=matnr,
                werks=werks,
                echelon=cfg.ECHELON_BOTTLING,
                kind="PKG",
                family=None,
                supplier_key=None,
                replenishment="EXTERNAL",
                lt_plan=lt,
                lt_physical=lt,
                lt_std=max(1.5, 0.20 * lt),
                review=cfg.REVIEW_PERIOD_DAYS[cfg.ECHELON_BOTTLING],
                price=pkg.price_eur,
                meins="ST",
                moq=float(pkg.moq),
            )

    # --- finished goods at the DCs ------------------------------------------
    for fam in cfg.FAMILIES:
        fg_matnr = midx[("FG", fam.code)]
        for dc in cfg.DC_WERKS:
            plant = source_plant_for(dc, fam.code)
            transit, transit_std = cfg.TRANSIT_DAYS[(plant, dc)]
            key = node_key(fg_matnr, dc)
            nodes[key] = Node(
                key=key,
                matnr=fg_matnr,
                werks=dc,
                echelon=cfg.ECHELON_DC,
                kind="FG",
                family=fam.code,
                supplier_key=node_key(fg_matnr, plant),
                replenishment="STO",
                lt_plan=transit + 1,  # see the comment on the concentrate nodes
                lt_physical=transit,
                lt_std=transit_std,
                review=cfg.REVIEW_PERIOD_DAYS[cfg.ECHELON_DC],
                price=fam.price_fg_eur,
                meins="KAR",
                live_from=go_live_day(dc),
            )

    return nodes


# ---------------------------------------------------------------------------
# Customer demand at the DCs
# ---------------------------------------------------------------------------


def generate_dc_demand(
    nodes: dict[str, Node], n_days: int, volume_scale: float, rng: np.random.Generator
) -> dict[str, np.ndarray]:
    """Daily customer demand per finished-goods node at a DC, in cases."""
    demand: dict[str, np.ndarray] = {}
    day0 = cfg.HISTORY_START - timedelta(days=cfg.WARMUP_DAYS)
    dates = [day0 + timedelta(days=t) for t in range(n_days)]
    doy = np.array([d.timetuple().tm_yday for d in dates], dtype=float)
    weekday = np.array([d.weekday() for d in dates])
    is_working = np.isin(weekday, cfg.WORKING_WEEKDAYS)
    t_years = (np.arange(n_days) - cfg.WARMUP_DAYS) / 365.0

    size_total = sum(p.size_factor for p in cfg.PLANTS if p.echelon == cfg.ECHELON_DC)

    for node in nodes.values():
        if node.echelon != cfg.ECHELON_DC:
            continue
        fam = cfg.FAMILIES_BY_CODE[node.family]
        plant = cfg.PLANTS_BY_WERKS[node.werks]

        mu = fam.base_daily_cases * volume_scale * plant.size_factor / size_total
        # daily rate spread over working days only
        mu_working = mu * 7.0 / len(cfg.WORKING_WEEKDAYS)

        level = mu_working * np.power(1.0 + fam.trend_per_year, t_years)
        season = 1.0 + fam.season_amplitude * np.cos(2 * np.pi * (doy - fam.season_peak_doy) / 365.0)
        season = np.clip(season, 0.05, None)

        # Weekly pattern: Monday and Friday are the heavy delivery days.
        weekly = np.array([1.15, 0.95, 0.90, 0.95, 1.05, 0.0, 0.0])
        weekly_factor = weekly[weekday]

        lam = level * season * weekly_factor
        lam = np.where(is_working, lam, 0.0)

        # Promotions: a raised plateau for a full week.
        promo = np.ones(n_days)
        t = 0
        while t < n_days:
            if rng.random() < fam.promo_rate / 7.0:
                uplift = rng.uniform(1.6, 3.2)
                promo[t : t + 7] = uplift
                t += 7
            t += 1
        lam = lam * promo

        # Lifecycle: launch and phase-out windows.
        launch = cfg.FAMILY_LAUNCH.get(fam.code)
        if launch is not None:
            lam[np.array([d < launch for d in dates])] = 0.0
        phase_out = cfg.FAMILY_PHASE_OUT.get(fam.code)
        if phase_out is not None:
            ramp = np.array(
                [1.0 if d < phase_out - timedelta(days=120) else max(0.0, (phase_out - d).days / 120.0)
                 for d in dates]
            )
            lam = lam * np.clip(ramp, 0.0, 1.0)

        # Location go-live.
        if node.live_from > 0:
            lam[: node.live_from] = 0.0

        # Draw demand with the family's coefficient of variation. A negative
        # binomial gives the over-dispersion that real beverage demand shows;
        # it degenerates to Poisson when the target CV is not achievable.
        values = np.zeros(n_days)
        active = lam > 0
        if active.any():
            m = lam[active]
            target_var = (fam.cv * m) ** 2
            over = target_var - m
            r = np.where(over > 1e-9, m**2 / np.maximum(over, 1e-9), np.inf)
            drawn = np.empty_like(m)
            finite = np.isfinite(r)
            if finite.any():
                p = r[finite] / (r[finite] + m[finite])
                drawn[finite] = rng.negative_binomial(np.maximum(r[finite], 1e-3), p)
            if (~finite).any():
                drawn[~finite] = rng.poisson(m[~finite])
            values[active] = drawn

        # Intermittent families simply do not sell every day.
        if fam.profile == cfg.PROFILE_INTERMITTENT:
            gate = rng.random(n_days) < 0.45
            values = np.where(gate, values * 2.2, 0.0)

        demand[node.key] = np.round(values)

    return demand


# ---------------------------------------------------------------------------
# Simulation of the as-is policy
# ---------------------------------------------------------------------------


@dataclass
class Movement:
    day: int
    bwart: str
    matnr: str
    werks: str
    qty: float
    meins: str
    price: float
    partner_werks: str = ""
    # Every goods movement in SAP points back at the document that caused it.
    # Without these, a goods receipt for a stock transfer and one for a
    # production order are both just "101" and cannot be told apart -- which
    # makes measuring actual lead times impossible.
    ebeln: str = ""  # purchasing document (stock transport or purchase order)
    ebelp: str = ""  # purchasing document item
    aufnr: str = ""  # production order


@dataclass
class PurchaseOrder:
    """A stock transport order (BSART 'UB') or an external purchase order ('NB')."""

    ebeln: str
    ebelp: str
    bsart: str
    created_day: int
    planned_delivery_day: int
    matnr: str
    werks: str  # receiving plant
    reswk: str  # supplying plant, for stock transport orders
    lifnr: str  # vendor, for external purchase orders
    qty: float
    meins: str


@dataclass
class ProductionOrder:
    """A production order header, as stored in AFKO.

    The release date is what makes a production lead time measurable. Deriving
    it from the first component consumption only works where components are
    backflushed -- at the concentrate plant there are none, so the movements
    alone would leave the entire central echelon unmeasurable.
    """

    aufnr: str
    matnr: str
    werks: str
    released_day: int
    planned_finish_day: int
    qty: float
    meins: str


@dataclass
class SimResult:
    movements: list[Movement]
    purchase_orders: list[PurchaseOrder]
    production_orders: list[ProductionOrder]
    demand_series: dict[str, np.ndarray]  # true demand placed on the node
    issued_series: dict[str, np.ndarray]  # what was actually posted as a movement
    onhand_series: dict[str, np.ndarray]
    onorder_series: dict[str, np.ndarray]  # quantity ordered but not yet received
    backlog_series: dict[str, np.ndarray]  # customer orders accepted but not yet shipped
    unmet_customer: dict[str, np.ndarray]


class _NodeState:
    __slots__ = ("on_hand", "on_order", "backlog", "forecast", "queue", "pipeline", "last_review")

    def __init__(self, on_hand: float, forecast: float):
        self.on_hand = on_hand
        self.on_order = 0.0
        self.backlog = 0.0
        self.forecast = forecast
        # open orders from customers: (customer node key, open qty, purchasing doc)
        self.queue: deque[tuple[str, float, str]] = deque()
        # arrivals: day -> [(qty, purchasing doc, production order)]
        self.pipeline: dict[int, list[tuple[float, str, str]]] = defaultdict(list)
        self.last_review = -999


class _DocumentNumbers:
    """SAP-style number ranges, one counter per document type."""

    def __init__(self):
        self._sto = 4_500_000_000
        self._po = 4_600_000_000
        self._order = 1_000_000

    def sto(self) -> str:
        self._sto += 1
        return str(self._sto)

    def po(self) -> str:
        self._po += 1
        return str(self._po)

    def production_order(self) -> str:
        self._order += 1
        return str(self._order)


def simulate(
    nodes: dict[str, Node],
    dc_demand: dict[str, np.ndarray],
    n_days: int,
    rng: np.random.Generator,
    collect_movements: bool = True,
) -> SimResult:
    """Run the network under the as-is (R, S) policy and record every movement."""

    # Topological order: DCs first, then bottling FG, then bottling components,
    # then the central plant. Orders placed on a day become demand upstream on
    # the same day, which is what a daily MRP run does.
    order_dc = [n for n in nodes.values() if n.echelon == cfg.ECHELON_DC]
    order_fg_plant = [n for n in nodes.values() if n.echelon == cfg.ECHELON_BOTTLING and n.kind == "FG"]
    order_comp = [
        n for n in nodes.values() if n.echelon == cfg.ECHELON_BOTTLING and n.kind in ("CONC", "PKG")
    ]
    order_central = [n for n in nodes.values() if n.echelon == cfg.ECHELON_CENTRAL]

    state: dict[str, _NodeState] = {}
    for node in nodes.values():
        s_level = node.mean_est * (node.lt_plan + node.review) + node.eisbe
        state[node.key] = _NodeState(on_hand=max(s_level, 0.0), forecast=node.mean_est)

    demand_series = {k: np.zeros(n_days) for k in nodes}
    issued_series = {k: np.zeros(n_days) for k in nodes}
    onhand_series = {k: np.zeros(n_days) for k in nodes}
    onorder_series = {k: np.zeros(n_days) for k in nodes}
    backlog_series = {k: np.zeros(n_days) for k in nodes}
    unmet_customer = {k: np.zeros(n_days) for k in dc_demand}
    movements: list[Movement] = []
    purchase_orders: list[PurchaseOrder] = []
    production_orders: list[ProductionOrder] = []
    docs = _DocumentNumbers()

    def emit(day, bwart, node: Node, qty, partner="", ebeln="", aufnr=""):
        if collect_movements and qty > 0:
            movements.append(
                Movement(day, bwart, node.matnr, node.werks, qty, node.meins, node.price,
                         partner, ebeln, "00010" if ebeln else "", aufnr)
            )

    day0 = cfg.HISTORY_START - timedelta(days=cfg.WARMUP_DAYS)

    for t in range(n_days):
        current = day0 + timedelta(days=t)
        working = current.weekday() in cfg.WORKING_WEEKDAYS

        # 1. Goods receipts ---------------------------------------------------
        for node in nodes.values():
            st = state[node.key]
            for qty, ebeln, aufnr in st.pipeline.pop(t, ()):
                if qty <= 0:
                    continue
                st.on_hand += qty
                st.on_order -= qty
                emit(t, cfg.BWART_GOODS_RECEIPT_PRODUCTION, node, qty, ebeln=ebeln, aufnr=aufnr)

        # 2. Shipments against open stock transport orders --------------------
        if working:
            for node in list(order_fg_plant) + list(order_central):
                st = state[node.key]
                while st.queue and st.on_hand > 0:
                    cust_key, open_qty, ebeln = st.queue[0]
                    ship = min(open_qty, st.on_hand)
                    if ship <= 0:
                        break
                    st.on_hand -= ship
                    st.backlog -= ship
                    issued_series[node.key][t] += ship
                    cust = nodes[cust_key]
                    emit(t, cfg.BWART_STO_ISSUE, node, ship, partner=cust.werks, ebeln=ebeln)
                    lt = max(1, int(round(rng.normal(cust.lt_physical, cust.lt_std))))
                    state[cust_key].pipeline[t + lt].append((ship, ebeln, ""))
                    if ship >= open_qty - 1e-9:
                        st.queue.popleft()
                    else:
                        st.queue[0] = (cust_key, open_qty - ship, ebeln)

        # 3. Customer demand at the DCs ---------------------------------------
        for node in order_dc:
            st = state[node.key]
            d = dc_demand[node.key][t]
            demand_series[node.key][t] = d
            if d > 0:
                # Lost sales, not backorders: what the customer wanted but did
                # not get simply never becomes a movement. This is why an ERP
                # demand history is a censored observation of real demand.
                issued = min(d, st.on_hand)
                st.on_hand -= issued
                issued_series[node.key][t] = issued
                unmet_customer[node.key][t] = d - issued
                emit(t, cfg.BWART_SALES_ISSUE, node, issued)

        # 4. Reviews: order and production release ----------------------------
        if working:
            for node in order_dc:
                if t < node.live_from:
                    continue
                _review_and_order(node, nodes, state, t, demand_series, rng, docs, purchase_orders)

            for node in order_fg_plant:
                _review_and_produce(node, nodes, state, t, demand_series, issued_series, rng,
                                    emit, docs, production_orders)

            for node in order_comp:
                _review_and_order(node, nodes, state, t, demand_series, rng, docs, purchase_orders)

            for node in order_central:
                _review_and_produce(node, nodes, state, t, demand_series, issued_series, rng,
                                    emit, docs, production_orders)

        # 5. End-of-day stock --------------------------------------------------
        for node in nodes.values():
            st = state[node.key]
            onhand_series[node.key][t] = st.on_hand
            onorder_series[node.key][t] = st.on_order
            backlog_series[node.key][t] = st.backlog

    return SimResult(movements, purchase_orders, production_orders, demand_series,
                     issued_series, onhand_series, onorder_series, backlog_series,
                     unmet_customer)


def _update_forecast(node: Node, st: _NodeState, t: int, demand_series, alpha: float = 0.25) -> None:
    """Exponential smoothing on the demand seen since the last review."""
    window = demand_series[node.key][max(0, t - node.review) : t]
    if window.size:
        observed = float(window.mean())
        st.forecast = alpha * observed + (1 - alpha) * st.forecast


def _order_up_to(node: Node, st: _NodeState) -> float:
    return st.forecast * (node.lt_plan + node.review) + node.eisbe


def _round_up_lot(qty: float, node: Node) -> float:
    if node.moq > 0:
        return float(np.ceil(qty / node.moq) * node.moq)
    if node.lot_size > 0:
        return float(np.ceil(qty / node.lot_size) * node.lot_size)
    return float(np.ceil(qty))


def _review_and_order(node, nodes, state, t, demand_series, rng, docs, purchase_orders) -> None:
    """Replenishment by stock transfer or purchase order."""
    st = state[node.key]
    if t - st.last_review < node.review:
        return
    st.last_review = t
    _update_forecast(node, st, t, demand_series)

    position = st.on_hand + st.on_order - st.backlog
    target = _order_up_to(node, st)
    if position >= target:
        return
    qty = _round_up_lot(target - position, node)
    if qty <= 0:
        return

    st.on_order += qty
    if node.replenishment == "EXTERNAL":
        ebeln = docs.po()
        purchase_orders.append(
            PurchaseOrder(ebeln, "00010", "NB", t, t + node.lt_plan, node.matnr, node.werks,
                          "", f"L{abs(hash(node.matnr)) % 90000 + 10000}", qty, node.meins)
        )
        lt = max(1, int(round(rng.normal(node.lt_physical, node.lt_std))))
        st.pipeline[t + lt].append((qty, ebeln, ""))
    else:
        ebeln = docs.sto()
        supplier = nodes[node.supplier_key]
        purchase_orders.append(
            PurchaseOrder(ebeln, "00010", "UB", t, t + node.lt_plan, node.matnr, node.werks,
                          supplier.werks, "", qty, node.meins)
        )
        sup = state[node.supplier_key]
        sup.queue.append((node.key, qty, ebeln))
        sup.backlog += qty
        demand_series[node.supplier_key][t] += qty


def _review_and_produce(node, nodes, state, t, demand_series, issued_series, rng, emit,
                        docs, production_orders) -> None:
    """Replenishment by a production order, consuming components on release."""
    st = state[node.key]
    if t - st.last_review < node.review:
        return
    st.last_review = t
    _update_forecast(node, st, t, demand_series)

    position = st.on_hand + st.on_order - st.backlog
    target = _order_up_to(node, st)
    if position >= target:
        return
    qty = _round_up_lot(target - position, node)
    if qty <= 0:
        return

    # A production order can only be released for the quantity the components
    # cover. Short components mean a partially confirmed order, not a delay.
    for comp_key, per_unit in node.components:
        available = state[comp_key].on_hand
        if per_unit > 0:
            qty = min(qty, available / per_unit)
    qty = float(np.floor(qty))
    if qty <= 0:
        return

    # One production order ties the component consumption to the goods receipt
    # it produced -- the same way AUFNR does in a real system.
    aufnr = docs.production_order()
    for comp_key, per_unit in node.components:
        used = qty * per_unit
        state[comp_key].on_hand -= used
        demand_series[comp_key][t] += used
        issued_series[comp_key][t] += used
        emit(t, cfg.BWART_CONSUMPTION_ORDER, nodes[comp_key], used, aufnr=aufnr)

    st.on_order += qty
    lt = max(1, int(round(rng.normal(node.lt_physical, node.lt_std))))
    st.pipeline[t + lt].append((qty, "", aufnr))
    production_orders.append(
        ProductionOrder(aufnr, node.matnr, node.werks, t, t + node.lt_plan, qty, node.meins)
    )


# ---------------------------------------------------------------------------
# As-is safety stock (MARC-EISBE)
# ---------------------------------------------------------------------------


def provisional_means(nodes: dict[str, Node], dc_demand: dict[str, np.ndarray]) -> None:
    """Rough mean daily demand per node, propagated analytically upstream.

    Only needed to get the first simulation pass off the ground; the real
    figures come from the simulated demand series.
    """
    hist = slice(cfg.WARMUP_DAYS, None)
    for node in nodes.values():
        node.mean_est = 0.0

    for key, series in dc_demand.items():
        nodes[key].mean_est = float(series[hist].mean())

    # DC demand rolls up into the plant that supplies it.
    for node in nodes.values():
        if node.echelon == cfg.ECHELON_DC and node.supplier_key:
            nodes[node.supplier_key].mean_est += node.mean_est

    # Plant production pulls components.
    for node in list(nodes.values()):
        if node.kind == "FG" and node.echelon == cfg.ECHELON_BOTTLING:
            for comp_key, per_unit in node.components:
                nodes[comp_key].mean_est += node.mean_est * per_unit

    # Plant concentrate demand rolls up to the central plant.
    for node in nodes.values():
        if node.kind == "CONC" and node.echelon == cfg.ECHELON_BOTTLING and node.supplier_key:
            nodes[node.supplier_key].mean_est += node.mean_est


def set_lot_sizes(nodes: dict[str, Node]) -> None:
    for node in nodes.values():
        if node.moq > 0:
            continue
        cover = cfg.LOT_SIZE_COVERAGE_DAYS[node.echelon]
        node.lot_size = max(1.0, float(np.ceil(node.mean_est * cover)))


def maintained_safety_stock(
    nodes: dict[str, Node], demand_series: dict[str, np.ndarray], rng: np.random.Generator
) -> None:
    """Derive MARC-EISBE the way the fictional company did: once, per location,
    from its own full lead time -- then leave it to rot.

    This is the single-echelon baseline made concrete, including the neglect
    that milestone 3 has to report on.
    """
    z = norm.ppf(cfg.LEGACY_SERVICE_LEVEL_ASSUMPTION)
    hist = slice(cfg.WARMUP_DAYS, None)

    for node in nodes.values():
        series = demand_series[node.key][hist]
        active = series[series > 0]
        sigma = float(series.std()) if series.size else 0.0
        node.mean_est = float(series.mean()) if series.size else 0.0
        if active.size < 5:
            sigma = max(sigma, node.mean_est * 0.5)

        textbook = z * sigma * np.sqrt(node.lt_plan + node.review)

        roll = rng.random()
        if roll < cfg.DQ["eisbe_never_maintained"]:
            node.eisbe = 0.0  # nobody ever maintained it
        elif roll < cfg.DQ["eisbe_never_maintained"] + cfg.DQ["eisbe_stale_factor_share"]:
            # set years ago against a different demand level and never revisited
            node.eisbe = float(np.round(textbook * rng.uniform(1.6, 3.1)))
        else:
            node.eisbe = float(np.round(textbook * rng.uniform(0.9, 1.25)))


# ---------------------------------------------------------------------------
# Volume calibration
# ---------------------------------------------------------------------------


def average_inventory_value(nodes: dict[str, Node], result: SimResult) -> float:
    hist = slice(cfg.WARMUP_DAYS, None)
    total = 0.0
    for key, node in nodes.items():
        total += float(result.onhand_series[key][hist].mean()) * node.price
    return total


def build_world(volume_scale: float, seed: int) -> tuple[dict[str, Node], SimResult, dict[str, MaterialDef]]:
    """One complete pass: masters, network, demand, as-is EISBE, simulation."""
    n_days = cfg.WARMUP_DAYS + cfg.HISTORY_DAYS
    ss = np.random.SeedSequence(seed)
    rng_net, rng_dem, rng_ss, rng_sim1, rng_sim2 = (
        np.random.default_rng(s) for s in ss.spawn(5)
    )

    materials = build_materials()
    nodes = build_network(materials, rng_net)
    dc_demand = generate_dc_demand(nodes, n_days, volume_scale, rng_dem)

    # Pass 1: provisional parameters, only to observe realistic upstream demand.
    provisional_means(nodes, dc_demand)
    set_lot_sizes(nodes)
    for node in nodes.values():
        node.eisbe = float(np.round(node.mean_est * 0.5 * np.sqrt(node.lt_plan + node.review)))
    warm = simulate(nodes, dc_demand, n_days, rng_sim1, collect_movements=False)

    # Pass 2: EISBE as actually maintained, then the run we publish.
    maintained_safety_stock(nodes, warm.demand_series, rng_ss)
    set_lot_sizes(nodes)
    result = simulate(nodes, dc_demand, n_days, rng_sim2, collect_movements=True)
    return nodes, result, materials


def calibrate_volume_scale(seed: int) -> float:
    """Scale demand so average inventory value lands inside the target band.

    Inventory value is close to linear in demand volume, so one Newton step
    from a unit-scale probe run is enough; the result is verified afterwards.
    """
    nodes, result, _ = build_world(1.0, seed)
    value = average_inventory_value(nodes, result)
    scale = cfg.TARGET_BASELINE_INVENTORY_EUR / value
    print(f"  probe run: EUR {value:,.0f} at scale 1.0  ->  scale {scale:.3f}")
    return scale


# ---------------------------------------------------------------------------
# Writing the SAP-shaped extract
# ---------------------------------------------------------------------------


def _write(df: pd.DataFrame, path: Path, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    compression = "gzip" if path.suffix == ".gz" else None
    df.to_csv(path, sep=";", index=False, encoding=encoding, compression=compression)
    size = path.stat().st_size / 1_048_576
    print(f"  {path.name:<20} {len(df):>9,} rows  {size:>7.2f} MB  [{encoding}]")


def write_t001w(path: Path) -> None:
    rows = [
        {
            "MANDT": MANDT,
            "WERKS": p.werks,
            "NAME1": p.name,
            "ORT01": cfg.PLANT_CITY[p.werks],
            "LAND1": p.country,
            "ZZWERKSTYP": p.echelon,
        }
        for p in cfg.PLANTS
    ]
    _write(pd.DataFrame(rows), path, encoding="cp1252")


def write_mara_makt(materials: dict[str, MaterialDef], raw: Path, rng) -> None:
    mara_rows, makt_rows = [], []
    for m in materials.values():
        mara_rows.append(
            {
                "MANDT": MANDT,
                "MATNR": m.matnr,  # unpadded here, padded in MARC and MSEG
                "MTART": m.mtart,
                "MBRSH": "M",
                "MEINS": m.meins,
                "MATKL": m.matkl,
                "BRGEW": f"{rng.uniform(0.4, 14.0):.3f}",
                "GEWEI": "KG",
                "ERSDA": sap_date(cfg.HISTORY_START - timedelta(days=int(rng.integers(400, 2500)))),
                "LVORM": "",
            }
        )
        makt_rows.append({"MANDT": MANDT, "MATNR": m.matnr, "SPRAS": "D", "MAKTX": m.name_de})
        makt_rows.append({"MANDT": MANDT, "MATNR": m.matnr, "SPRAS": "E", "MAKTX": m.name_en})

    _write(pd.DataFrame(mara_rows), raw / "mara.csv")
    _write(pd.DataFrame(makt_rows), raw / "makt.csv", encoding="cp1252")


def write_marc(nodes: dict[str, Node], materials, path: Path, rng) -> None:
    rows = []
    for node in nodes.values():
        m = materials[node.matnr]
        external = node.replenishment == "EXTERNAL"
        in_house = node.replenishment == "PRODUCTION"
        plifz = 0 if in_house else node.lt_plan
        if external and rng.random() < cfg.DQ["plifz_missing_share"]:
            plifz = 0  # externally procured but no planned delivery time maintained
        rows.append(
            {
                "MANDT": MANDT,
                "MATNR": alpha_pad(node.matnr),
                "WERKS": node.werks,
                "DISMM": "PD" if node.kind != "PKG" else "VB",
                "DISPO": {"1000": "K01", "2000": "B01", "2001": "L01", "2002": "R01", "2003": "W01"}.get(
                    node.werks, "D01"
                ),
                "DISLS": "FX" if node.moq > 0 else "HB",
                "BESKZ": "E" if in_house else "F",
                "SOBSL": "40" if node.replenishment == "STO" else "",
                "EISBE": de_num(node.eisbe, 3),
                "PLIFZ": plifz,
                # Goods receipt processing time is not maintained anywhere in
                # this system -- extremely common, and it means PLIFZ alone has
                # to carry the whole order-to-availability time.
                "WEBAZ": 0,
                "DZEIT": node.lt_plan if in_house else 0,
                "BSTRF": de_num(node.moq if node.moq > 0 else node.lot_size, 3),
                "MINBE": de_num(max(0.0, node.mean_est * node.lt_plan), 3),
                "LGPRO": "0001",
                "MEINS": m.meins,
            }
        )
    _write(pd.DataFrame(rows), path)


def write_mbew(nodes: dict[str, Node], materials, path: Path) -> None:
    seen, rows = set(), []
    for node in nodes.values():
        if (node.matnr, node.werks) in seen:
            continue
        seen.add((node.matnr, node.werks))
        rows.append(
            {
                "MANDT": MANDT,
                "MATNR": alpha_pad(node.matnr),
                "BWKEY": node.werks,
                "BWTAR": "",
                "VPRSV": "S",
                "STPRS": f"{node.price:.2f}",  # dot decimals: different export, different locale
                "VERPR": f"{node.price * 1.02:.2f}",
                "PEINH": 1,
                "WAERS": "EUR",
            }
        )
    _write(pd.DataFrame(rows), path)


def write_bom(materials, midx, path_mast: Path, path_stpo: Path) -> None:
    mast_rows, stpo_rows = [], []
    stlnr = 100000
    for fam in cfg.FAMILIES:
        fg = midx[("FG", fam.code)]
        for werks in cfg.FAMILY_PRODUCTION_PLANTS[fam.code]:
            stlnr += 1
            mast_rows.append(
                {
                    "MANDT": MANDT,
                    "MATNR": alpha_pad(fg),
                    "WERKS": werks,
                    "STLAN": "1",
                    "STLNR": str(stlnr),
                    "STLAL": "01",
                }
            )
            for pos, (comp, qty) in enumerate(bom_for_family(fam, midx), start=1):
                stpo_rows.append(
                    {
                        "MANDT": MANDT,
                        "STLNR": str(stlnr),
                        "STLKN": f"{pos * 10:04d}",
                        "IDNRK": alpha_pad(comp),
                        "MENGE": de_num(qty, 3),
                        "MEINS": materials[comp].meins,
                        "POSTP": "L",
                    }
                )
    _write(pd.DataFrame(mast_rows), path_mast)
    _write(pd.DataFrame(stpo_rows), path_stpo)


def write_zroute(path: Path) -> None:
    rows = [
        {
            "MANDT": MANDT,
            "WERKS_VON": src,
            "WERKS_NACH": dst,
            "TRANSIT_TAGE": days,
            "TRANSIT_STDABW": de_num(std, 2),
            "GUELTIG_AB": de_date(cfg.HISTORY_START - timedelta(days=365)),
        }
        for (src, dst), (days, std) in cfg.TRANSIT_DAYS.items()
    ]
    _write(pd.DataFrame(rows), path)


def write_purchase_orders(orders: list[PurchaseOrder], raw: Path) -> None:
    """Emit EKKO / EKPO / EKET.

    Lead time cannot be measured from goods movements alone: the movement tells
    you when stock arrived, not when it was ordered. The ordering date lives in
    the purchasing document, and the date it was *promised* for lives in the
    schedule line (EKET-EINDT). Any real lead-time analysis pulls these three
    tables; leaving them out would make the exercise unrealistically easy.
    """
    day0 = cfg.HISTORY_START - timedelta(days=cfg.WARMUP_DAYS)
    published = [o for o in orders if o.created_day >= cfg.WARMUP_DAYS]

    ekko, ekpo, eket = [], [], []
    seen_header = set()
    for o in published:
        created = day0 + timedelta(days=o.created_day)
        if o.ebeln not in seen_header:
            seen_header.add(o.ebeln)
            ekko.append(
                {
                    "MANDT": MANDT,
                    "EBELN": o.ebeln,
                    "BSART": o.bsart,
                    "BUKRS": "1000",
                    "LIFNR": o.lifnr,
                    "RESWK": o.reswk,
                    "AEDAT": sap_date(created),
                    "WAERS": "EUR",
                }
            )
        ekpo.append(
            {
                "MANDT": MANDT,
                "EBELN": o.ebeln,
                "EBELP": o.ebelp,
                "MATNR": alpha_pad(o.matnr),
                "WERKS": o.werks,
                "MENGE": de_num(o.qty, 3),
                "MEINS": o.meins,
                "LOEKZ": "",
            }
        )
        eket.append(
            {
                "MANDT": MANDT,
                "EBELN": o.ebeln,
                "EBELP": o.ebelp,
                "ETENR": "0001",
                "EINDT": sap_date(day0 + timedelta(days=o.planned_delivery_day)),
                "MENGE": de_num(o.qty, 3),
            }
        )

    _write(pd.DataFrame(ekko), raw / "ekko.csv")
    _write(pd.DataFrame(ekpo), raw / "ekpo.csv")
    _write(pd.DataFrame(eket), raw / "eket.csv")


def write_production_orders(orders: list[ProductionOrder], raw: Path) -> None:
    """Emit AFKO, the production order header.

    GSTRI is when the order was actually released, GLTRP when it was planned to
    finish. Without this table, production lead time can only be inferred from
    backflushed component consumption -- which does not exist for the
    concentrate plant, because its own inputs are outside the modelled network.
    """
    day0 = cfg.HISTORY_START - timedelta(days=cfg.WARMUP_DAYS)
    published = [o for o in orders if o.released_day >= cfg.WARMUP_DAYS]
    rows = [
        {
            "MANDT": MANDT,
            "AUFNR": o.aufnr,
            "PLNBEZ": alpha_pad(o.matnr),
            "WERKS": o.werks,
            "GAMNG": de_num(o.qty, 3),
            "GMEIN": o.meins,
            "GSTRI": sap_date(day0 + timedelta(days=o.released_day)),
            "GLTRP": sap_date(day0 + timedelta(days=o.planned_finish_day)),
        }
        for o in published
    ]
    _write(pd.DataFrame(rows), raw / "afko.csv")


def write_movements(
    movements: list[Movement], materials, raw: Path, rng: np.random.Generator
) -> None:
    """Split movements into an MKPF header and an MSEG item table, then dirty it."""
    day0 = cfg.HISTORY_START - timedelta(days=cfg.WARMUP_DAYS)
    published = [m for m in movements if m.day >= cfg.WARMUP_DAYS]

    # One material document per posting date, plant and movement type -- the way
    # a collective goods issue actually posts.
    grouped: dict[tuple[int, str, str], list[Movement]] = defaultdict(list)
    for m in published:
        grouped[(m.day, m.werks, m.bwart)].append(m)

    users = ["MRP_BATCH", "K.SCHNEIDER", "A.NOWAK", "WM_IDOC", "T.BERGER"]
    mkpf_rows, mseg_rows = [], []
    doc_no = 4_900_000_000

    for (day, werks, bwart), items in sorted(grouped.items()):
        doc_no += 1
        mblnr = str(doc_no)
        posting = day0 + timedelta(days=day)
        mjahr = posting.year
        mkpf_rows.append(
            {
                "MANDT": MANDT,
                "MBLNR": mblnr,
                "MJAHR": mjahr,
                "BLART": "WA" if bwart.startswith(("2", "6", "5")) else "WE",
                "BLDAT": sap_date(posting),
                "BUDAT": sap_date(posting),
                "CPUDT": sap_date(posting),
                "USNAM": users[doc_no % len(users)],
                "XBLNR": f"{werks}/{posting.strftime('%y%m%d')}",
            }
        )
        for zeile, m in enumerate(items, start=1):
            debit_credit = "S" if m.bwart in (cfg.BWART_GOODS_RECEIPT_PRODUCTION,) else "H"
            mseg_rows.append(
                {
                    "MANDT": MANDT,
                    "MBLNR": mblnr,
                    "MJAHR": mjahr,
                    "ZEILE": f"{zeile:04d}",
                    "BWART": m.bwart,
                    "MATNR": alpha_pad(m.matnr),
                    "WERKS": m.werks,
                    "LGORT": "" if rng.random() < cfg.DQ["blank_lgort_share"] else "0001",
                    "SHKZG": debit_credit,
                    "MENGE": de_num(m.qty, 3),
                    "MEINS": m.meins,
                    "DMBTR": de_num(m.qty * m.price, 2),
                    "WAERS": "EUR",
                    "UMWRK": m.partner_werks,
                    # The document that caused the movement. A 101 with EBELN is
                    # a receipt against a purchase or stock transport order; a
                    # 101 with AUFNR is a production receipt. Same movement
                    # type, completely different lead time question.
                    "EBELN": m.ebeln,
                    "EBELP": m.ebelp,
                    "AUFNR": m.aufnr,
                    # Reference to the document this one reverses. Filled only
                    # on cancellation movements -- this is how a reversal is
                    # matched to its original in a real system.
                    "SMBLN": "",
                    "SJAHR": "",
                    "SMBLP": "",
                }
            )

    mseg = pd.DataFrame(mseg_rows)
    mkpf = pd.DataFrame(mkpf_rows)
    mseg, mkpf = _inject_noise(mseg, mkpf, materials, rng)

    _write(mkpf, raw / "mkpf.csv")
    _write(mseg, raw / "mseg.csv.gz")


def _inject_noise(mseg: pd.DataFrame, mkpf: pd.DataFrame, materials, rng) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Add the defects that any real extract carries.

    Every one of these is handled in src/extract.py and listed in
    docs/data_quality.md. They are not decoration: cancelled documents and
    non-demand movement types change the demand statistics materially if you
    do not filter them.
    """
    n = len(mseg)

    # Posting date of each existing document, so that every document we add can
    # be dated relative to the one it refers to.
    budat_of = dict(zip(mkpf["MBLNR"], mkpf["BUDAT"]))
    new_headers: dict[str, str] = {}  # MBLNR -> BUDAT

    def offset_budat(mblnr: str, days: int) -> str:
        d = date(int(budat_of[mblnr][:4]), int(budat_of[mblnr][4:6]), int(budat_of[mblnr][6:]))
        d = min(d + timedelta(days=days), cfg.HISTORY_START + timedelta(days=cfg.HISTORY_DAYS - 1))
        return sap_date(d)

    def with_header(row: dict, mblnr: str, budat: str) -> dict:
        """Keep the document year on the item in step with its header.

        MBLNR is only unique within MJAHR, so both sides have to agree or the
        header/item join drops the row.
        """
        new_headers[mblnr] = budat
        return {**row, "MBLNR": mblnr, "MJAHR": budat[:4], "ZEILE": "0001"}

    # a) Movements that are not demand at all: samples to a cost centre,
    #    scrapping, material-to-material rebooking.
    noise_rows = []
    doc = 4_800_000_000
    for _ in range(int(n * 0.012)):
        doc += 1
        src = mseg.iloc[int(rng.integers(0, n))]
        budat = offset_budat(src["MBLNR"], int(rng.integers(0, 5)))
        # Samples and scrapping scale with throughput: a few percent of a normal
        # movement for that material, not a flat handful of units. A fixed
        # quantity would be absurd for packaging that moves in hundreds of
        # thousands of pieces.
        base_qty = float(str(src["MENGE"]).replace(".", "").replace(",", "."))
        qty = max(1.0, round(base_qty * rng.uniform(0.02, 0.12)))
        noise_rows.append(
            {
                **with_header(src.to_dict(), str(doc), budat),
                "BWART": str(rng.choice([cfg.BWART_COST_CENTRE_ISSUE, cfg.BWART_SCRAPPING,
                                         cfg.BWART_TRANSFER_MAT_TO_MAT])),
                "MENGE": de_num(qty, 3),
                "SHKZG": "H",
            }
        )

    # b) Cancelled goods issues: the original plus its reversal. Netting these
    #    out is the difference between a right and a wrong demand history.
    issue_mask = mseg["BWART"].isin([cfg.BWART_SALES_ISSUE, cfg.BWART_STO_ISSUE,
                                     cfg.BWART_CONSUMPTION_ORDER])
    issue_idx = np.flatnonzero(issue_mask.to_numpy())
    n_rev = int(len(issue_idx) * cfg.DQ["reversal_share"])
    chosen = rng.choice(issue_idx, size=n_rev, replace=False) if n_rev else []
    reversal_for = {original: reversal for reversal, original in cfg.REVERSAL_OF.items()}
    for i in chosen:
        doc += 1
        src = mseg.iloc[int(i)]
        # A cancellation is posted on the same day or shortly after the original,
        # never before it.
        budat = offset_budat(src["MBLNR"], int(rng.integers(0, 3)))
        noise_rows.append(
            {
                **with_header(src.to_dict(), str(doc), budat),
                "BWART": reversal_for[src["BWART"]],
                "SHKZG": "S",
                "SMBLN": src["MBLNR"],
                "SJAHR": src["MJAHR"],
                "SMBLP": src["ZEILE"],
            }
        )

    # c) Movements for materials that are no longer in the material master.
    for _ in range(int(n * cfg.DQ["orphan_movement_share"])):
        doc += 1
        src = mseg.iloc[int(rng.integers(0, n))]
        noise_rows.append(
            {
                **with_header(src.to_dict(), str(doc), budat_of[src["MBLNR"]]),
                "MATNR": alpha_pad(str(int(rng.integers(30_900_000, 30_999_999)))),
            }
        )

    if noise_rows:
        mseg = pd.concat([mseg, pd.DataFrame(noise_rows)], ignore_index=True)

    # d) Headers for the added documents, so the join still works.
    template = mkpf.iloc[0].to_dict()
    extra_hdr = []
    for mblnr, budat in new_headers.items():
        extra_hdr.append(
            {
                **template,
                "MBLNR": mblnr,
                "MJAHR": budat[:4],
                "BLART": "WA",
                "BLDAT": budat,
                "BUDAT": budat,
                "CPUDT": budat,
                "USNAM": "K.SCHNEIDER",
                "XBLNR": "",
            }
        )
    if extra_hdr:
        mkpf = pd.concat([mkpf, pd.DataFrame(extra_hdr)], ignore_index=True)

    # e) Exact duplicate rows, the classic artefact of a re-run export.
    n_dup = int(len(mseg) * cfg.DQ["duplicate_row_share"])
    if n_dup:
        dup_idx = rng.choice(len(mseg), size=n_dup, replace=False)
        mseg = pd.concat([mseg, mseg.iloc[dup_idx]], ignore_index=True)

    # f) Trailing blanks on key fields, courtesy of the export layer.
    pad_idx = rng.choice(len(mseg), size=int(len(mseg) * 0.05), replace=False)
    mseg.loc[pad_idx, "WERKS"] = mseg.loc[pad_idx, "WERKS"].astype(str) + " "

    mseg = mseg.sample(frac=1.0, random_state=7).reset_index(drop=True)
    return mseg, mkpf


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    raw = cfg.DATA_RAW
    raw.mkdir(parents=True, exist_ok=True)

    print("Calibrating demand volume to the target inventory band ...")
    scale = calibrate_volume_scale(cfg.RANDOM_SEED)

    print("Building the published run ...")
    nodes, result, materials = build_world(scale, cfg.RANDOM_SEED)
    value = average_inventory_value(nodes, result)
    lo, hi = cfg.TARGET_BASELINE_BAND_EUR
    status = "OK" if lo <= value <= hi else "OUT OF BAND"
    print(f"  average as-is inventory value: EUR {value:,.0f}  [{status}]")

    hist = slice(cfg.WARMUP_DAYS, None)
    served = sum(
        (result.demand_series[k][hist] - result.unmet_customer[k][hist]).sum()
        for k in result.unmet_customer
    )
    total = sum(result.demand_series[k][hist].sum() for k in result.unmet_customer)
    print(f"  as-is customer fill rate:      {served / total:.3%}")
    print(f"  stocking nodes:                {len(nodes)}")
    print(f"  movements in history window:   {sum(1 for m in result.movements if m.day >= cfg.WARMUP_DAYS):,}")

    rng = np.random.default_rng(cfg.RANDOM_SEED + 99)
    midx = material_index(materials)

    print("Writing SAP-shaped extract to data/raw ...")
    write_t001w(raw / "t001w.csv")
    write_mara_makt(materials, raw, rng)
    write_marc(nodes, materials, raw / "marc.csv", rng)
    write_mbew(nodes, materials, raw / "mbew.csv")
    write_bom(materials, midx, raw / "mast.csv", raw / "stpo.csv")
    write_zroute(raw / "zroute.csv")
    write_purchase_orders(result.purchase_orders, raw)
    write_production_orders(result.production_orders, raw)
    write_movements(result.movements, materials, raw, rng)

    # The ground truth is kept out of data/raw: it is what the extract layer is
    # not allowed to know. Used only to check the pipeline reconstructs reality.
    #
    # Two demand figures are recorded on purpose. `mean_daily_demand` is what
    # customers and downstream stages actually asked for; `mean_daily_issued`
    # is what was posted as a goods movement. They differ by the unfilled
    # demand, and only the second one is visible in SAP. Every demand history
    # taken from an ERP system is censored this way.
    def window_mean(series: np.ndarray) -> float:
        s = series[hist]
        nz = np.flatnonzero(s > 0)
        if nz.size == 0:
            return 0.0
        return float(s[nz[0] : nz[-1] + 1].mean())

    truth = pd.DataFrame(
        [
            {
                "matnr": n.matnr,
                "werks": n.werks,
                "echelon": n.echelon,
                "kind": n.kind,
                "family": n.family,
                "supplier_key": n.supplier_key or "",
                "replenishment": n.replenishment,
                "lt_plan": n.lt_plan,
                "lt_std": round(n.lt_std, 3),
                "review": n.review,
                "eisbe": round(n.eisbe, 3),
                "planning_mean": round(n.mean_est, 4),
                "mean_daily_demand": round(window_mean(result.demand_series[n.key]), 4),
                "mean_daily_issued": round(window_mean(result.issued_series[n.key]), 4),
                "price_eur": n.price,
                "avg_onhand": round(float(result.onhand_series[n.key][hist].mean()), 2),
                "avg_on_order": round(float(result.onorder_series[n.key][hist].mean()), 2),
                "avg_backlog": round(float(result.backlog_series[n.key][hist].mean()), 2),
                "lot_size": round(n.moq if n.moq > 0 else n.lot_size, 2),
            }
            for n in nodes.values()
        ]
    )
    cfg.DATA_INTERIM.mkdir(parents=True, exist_ok=True)
    truth.to_csv(cfg.DATA_INTERIM / "ground_truth_nodes.csv", sep=";", index=False)
    print(f"  ground_truth_nodes.csv {len(truth):>6,} rows  (validation only, not an input)")
    print("Done.")


if __name__ == "__main__":
    main()
