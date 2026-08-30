"""
Multi-echelon optimisation by the guaranteed-service model (Graves & Willems).

The idea in one paragraph. Every stage quotes an outbound **service time** `S`:
the number of days it promises to take to fill an order from the stage below it.
It receives an inbound service time `SI` from its own supplier, and needs `T`
days to replenish itself. It therefore has to hold stock covering a **net
replenishment time**

    NRT = SI + T - S

and nothing more. A stage that promises to deliver instantly (`S = 0`) carries
the whole of `SI + T`; a stage allowed to quote a longer service time carries
less, and pushes the coverage onto whoever quoted it. Choosing the `S` values
across the network is the optimisation, and the answer is where in the chain the
decoupling points should sit.

**What this model does not do is lower the service level upstream.** Every stage
holds enough to honour its promise with the same 99% confidence the customer is
promised. That distinction is the whole argument against the judgement profile
in milestone 3: lowering an upstream service level makes the downstream
calculation wrong, because the downstream stage was sized assuming replenishment
arrives on time. Lowering an upstream *service time* changes nothing about
reliability -- it is an explicit, costed decision about who holds the buffer,
and the model accounts for it on both sides.

Two variability bases are optimised, because they answer different questions:

- `GSM_ORDER_SIGMA` uses the variability each stage actually observes today --
  the lumpy order stream from milestone 2. Implementable by changing safety
  stock values in SAP and nothing else.
- `GSM_POOLED_SIGMA` uses the end-customer demand each stage ultimately serves,
  aggregated through the network. This is the textbook input, and it captures
  risk pooling across DCs. It requires the planning process to change, not just
  the master data -- and saying so is the difference between a proposal and a
  sales pitch.

**What this model ignores**, and it matters when reading the recommendation:
there is no capacity constraint anywhere in it. The optimiser is free to tell a
bottling plant to hold no finished goods and produce every order on demand,
because nothing in the formulation knows about changeover times, minimum run
lengths or a filling line already at 80% utilisation. A real implementation
would have to check every make-to-order stage against the production plan, and
some would not survive that check. The figure below is therefore an upper bound
on what is achievable, not a plan that can be executed as it stands.

Run:  python -m src.meio_gsm
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402

# Window lengths used to measure how variability grows with the interval.
VARIANCE_WINDOWS = (1, 2, 3, 5, 7, 10, 14, 21, 28, 42, 60)

# The scaling exponent is bounded to keep extrapolation sane. 0.5 is the
# textbook square root; the data lands either side of it depending on echelon.
HURST_BOUNDS = (0.25, 0.95)

MAX_SERVICE_TIME = 120  # days; larger than any path through this network


# ---------------------------------------------------------------------------
# Stages and the network between them
# ---------------------------------------------------------------------------


@dataclass
class Stage:
    """One stocking point in the guaranteed-service network."""

    key: str
    matnr: str
    werks: str
    echelon: str
    kind: str
    supplier_key: str | None
    customers: list[str] = field(default_factory=list)
    multiplier_to_supplier: float = 1.0  # units of this stage per unit of customer

    # What one unit costs to hold for a year at this location, in this form.
    # The optimiser minimises holding cost, not inventory value: a euro of
    # concentrate at the plant and a euro of finished goods at a DC are not the
    # same liability, and using value alone cannot see the difference.
    holding_cost_unit_year: float = 0.0

    lead_time: int = 0  # T as the model uses it: replenishment time plus review
    # The physical part alone -- transit or production, without the review
    # period. The optimisation wants the two together; a simulation of the
    # material flow needs them apart, because goods move on the physical time
    # and orders are placed on the review cycle.
    replenishment_days: int = 0
    price_eur: float = 0.0
    sigma_lead_time: float = 0.0  # measured standard deviation of T, in days

    # Demand seen by this stage, on each of the two bases.
    mu: dict[str, float] = field(default_factory=dict)
    sigma_1: dict[str, float] = field(default_factory=dict)
    hurst: dict[str, float] = field(default_factory=dict)

    committed_service_time: int | None = None  # 0 at the customer-facing stages
    is_external_root: bool = False

    def sigma_over(self, days: float, basis: str) -> float:
        """Demand variability over an interval of `days`, on the given basis.

        Uses the measured scaling exponent rather than a square root. Milestone 2
        showed the square-root rule understates variability at the DCs by about a
        third and overstates it upstream by about half; baking that error into
        the optimiser would simply move the error around the network.
        """
        if days <= 0:
            return 0.0
        return self.sigma_1[basis] * (days ** self.hurst[basis])

    def safety_stock(self, nrt: float, pipeline: float, basis: str, z: float) -> float:
        """Safety stock needed to cover the net replenishment time.

        Includes the lead-time variance term, on the same basis as the milestone
        3 baseline -- otherwise the comparison would flatter this model by
        quietly dropping a cost the baseline carries.

        The lead-time term is scaled by the share of the replenishment pipeline
        this stage actually buffers. A stage that fully decouples (`NRT = 0`,
        meaning it quotes a service time equal to its whole replenishment time)
        holds no stock at all: it absorbs a late delivery by delivering late in
        turn, which is exactly what its quoted service time says it will do.
        Leaving the term unscaled would charge such a stage for a buffer it does
        not hold, and did in an earlier version of this model.
        """
        if nrt <= 0:
            return 0.0
        demand_var = self.sigma_over(nrt, basis) ** 2
        exposure = nrt / pipeline if pipeline > 0 else 0.0
        lead_time_var = (self.mu[basis] ** 2) * (self.sigma_lead_time**2) * exposure
        return z * float(np.sqrt(demand_var + lead_time_var))


def build_stages(
    material_plant: pd.DataFrame,
    plants: pd.DataFrame,
    purchase_orders: pd.DataFrame,
    bom: pd.DataFrame,
    demand_stats: pd.DataFrame,
) -> dict[str, Stage]:
    """Derive the network from the extract -- never from the generator.

    Supply relationships come from the purchasing documents: a stock transport
    order records the supplying plant (EKKO-RESWK) and the receiving one. The
    bill of material supplies the production relationships. Nothing here reads
    the simulation's own network definition.
    """
    nodes = material_plant.merge(plants[["werks", "echelon"]], on="werks", how="left")
    stats = demand_stats.set_index(["matnr", "werks"])

    from src.holding_cost import attach_to_nodes

    costed = attach_to_nodes(material_plant, demand_stats[["matnr", "mtart"]].drop_duplicates(),
                             plants).set_index(["matnr", "werks"])["holding_cost_unit_year"]

    stages: dict[str, Stage] = {}
    for row in nodes.itertuples():
        key = f"{row.matnr}@{row.werks}"
        try:
            s = stats.loc[(row.matnr, row.werks)]
        except KeyError:
            continue
        mtart = s["mtart"]
        review = int(s["review_days"])
        measured_lt = s["lt_actual_mean"]
        lead_time = int(round(measured_lt if pd.notna(measured_lt) else row.planned_lt_days))
        stages[key] = Stage(
            key=key,
            matnr=row.matnr,
            werks=row.werks,
            echelon=row.echelon,
            kind="PKG" if mtart == "ROH" else ("CONC" if mtart == "HALB" else "FG"),
            supplier_key=None,
            lead_time=max(1, lead_time + review),
            replenishment_days=max(1, lead_time),
            price_eur=float(row.price_eur) if pd.notna(row.price_eur) else 0.0,
            holding_cost_unit_year=float(costed.get((row.matnr, row.werks), 0.0)),
            sigma_lead_time=float(s["lt_actual_std"]) if pd.notna(s["lt_actual_std"]) else 0.0,
        )

    # --- stock transfers: supplying plant -> receiving plant, same material ---
    transfers = (
        purchase_orders[purchase_orders["is_stock_transfer"]]
        [["matnr", "werks", "supplying_werks"]]
        .drop_duplicates()
    )
    for row in transfers.itertuples():
        customer = f"{row.matnr}@{row.werks}"
        supplier = f"{row.matnr}@{row.supplying_werks}"
        if customer in stages and supplier in stages:
            stages[customer].supplier_key = supplier
            stages[supplier].customers.append(customer)

    # --- production: a finished good is supplied by its components -----------
    # The concentrate is the material flow; packaging is handled separately
    # (see `PACKAGING_DECOUPLED` below), so only the concentrate link is
    # modelled as the parent's supplier.
    conc = bom.merge(
        material_plant[["matnr", "werks"]].rename(columns={"matnr": "component"}),
        on=["component", "werks"], how="inner",
    )
    conc = conc.merge(
        demand_stats[["matnr", "werks"]].rename(columns={"matnr": "component"}),
        on=["component", "werks"], how="inner",
    ).drop_duplicates(subset=["matnr", "werks", "component"])

    for row in conc.itertuples():
        parent = f"{row.matnr}@{row.werks}"
        component = f"{row.component}@{row.werks}"
        if parent not in stages or component not in stages:
            continue
        if stages[component].kind != "CONC":
            continue
        stages[parent].supplier_key = component
        stages[component].customers.append(parent)
        stages[parent].multiplier_to_supplier = float(row.qty_per_unit)

    # --- roles ---------------------------------------------------------------
    for stage in stages.values():
        if stage.echelon == cfg.ECHELON_DC:
            stage.committed_service_time = 0  # the customer promise
        if stage.kind == "PKG":
            # Packaging is bought in and feeds bottling directly. It is pinned to
            # a zero service time, which means it holds its full lead time and a
            # production run is never held up waiting for a label.
            #
            # This is a modelling decision, not an oversight, and it is what
            # keeps the network a tree: a preform is shared by every family in
            # that bottle size, so linking it to each parent would create cycles
            # and the exact dynamic programme below would no longer apply.
            # `packaging_decoupling_margin()` checks the decision holds
            # economically -- packaging is roughly two orders of magnitude
            # cheaper per unit than the finished goods it protects, so buffering
            # it here rather than downstream is not a close call.
            stage.committed_service_time = 0
        if stage.supplier_key is None:
            stage.is_external_root = True

    return stages


def packaging_decoupling_margin(stages: dict[str, Stage], basis: str) -> pd.DataFrame:
    """How much cheaper it is to buffer a day of cover in packaging than in FG.

    Pinning packaging to a zero service time is only right if holding stock
    there is cheaper than the alternative, which is delaying bottling and
    covering the delay downstream in finished goods. This quantifies the
    margin instead of asserting it.
    """
    fg_by_plant: dict[str, list[Stage]] = {}
    for stage in stages.values():
        if stage.kind == "FG" and stage.echelon != cfg.ECHELON_DC:
            fg_by_plant.setdefault(stage.werks, []).append(stage)

    rows = []
    for stage in stages.values():
        if stage.kind != "PKG":
            continue
        pkg_day = (stage.sigma_over(stage.lead_time + 1, basis)
                   - stage.sigma_over(stage.lead_time, basis)) * stage.price_eur
        downstream = fg_by_plant.get(stage.werks, [])
        fg_day = sum(
            (f.sigma_over(f.lead_time + 1, basis) - f.sigma_over(f.lead_time, basis))
            * f.price_eur for f in downstream
        )
        rows.append({"stage": stage.key, "werks": stage.werks,
                     "eur_per_day_at_packaging": pkg_day,
                     "eur_per_day_at_finished_goods": fg_day,
                     "ratio": fg_day / pkg_day if pkg_day > 0 else np.inf})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Demand: what each stage actually has to buffer against
# ---------------------------------------------------------------------------


def _fit_variability(series: np.ndarray) -> tuple[float, float, float]:
    """Return (mu, sigma over one day, scaling exponent).

    The exponent is fitted by regressing log(standard deviation of rolling
    window sums) on log(window length). A value of 0.5 reproduces the textbook
    square-root rule exactly; the fitted values sit either side of it, which is
    the milestone 2 finding expressed as a single number per stage.
    """
    n = series.size
    if n < 40:
        sigma = float(series.std(ddof=1)) if n > 1 else 0.0
        return float(series.mean() if n else 0.0), sigma, 0.5

    logs_w, logs_s = [], []
    s = pd.Series(series)
    for w in VARIANCE_WINDOWS:
        if w >= n // 3:
            break
        sums = s.rolling(w).sum().dropna()
        sd = float(sums.std(ddof=1))
        if sd > 0:
            logs_w.append(np.log(w))
            logs_s.append(np.log(sd))

    mu = float(series.mean())
    if len(logs_w) < 3:
        return mu, float(series.std(ddof=1)), 0.5

    slope, intercept = np.polyfit(np.asarray(logs_w), np.asarray(logs_s), 1)
    hurst = float(np.clip(slope, *HURST_BOUNDS))
    sigma_1 = float(np.exp(intercept))
    return mu, sigma_1, hurst


def attach_demand(stages: dict[str, Stage], demand_daily: pd.DataFrame) -> None:
    """Fit both variability bases for every stage.

    ORDER  -- the series the stage sees today: its own goods issues, order
              batches and all. What a planner could act on without changing
              anything else.
    POOLED -- the end-customer demand the stage ultimately serves, aggregated
              down the network. The textbook multi-echelon input, and only
              achievable if the stages actually share demand information.
    """
    observed = {
        f"{m}@{w}": grp.sort_values("budat")["demand_qty"].to_numpy(dtype=float)
        for (m, w), grp in demand_daily.groupby(["matnr", "werks"], sort=False)
    }

    # Common calendar, so that series from different stages can be added.
    calendar = pd.date_range(demand_daily["budat"].min(), demand_daily["budat"].max(), freq="D")
    aligned: dict[str, np.ndarray] = {}
    for (m, w), grp in demand_daily.groupby(["matnr", "werks"], sort=False):
        s = grp.set_index("budat")["demand_qty"].reindex(calendar).fillna(0.0)
        aligned[f"{m}@{w}"] = s.to_numpy(dtype=float)

    def pooled(key: str) -> np.ndarray:
        stage = stages[key]
        if stage.committed_service_time == 0 or not stage.customers:
            return aligned.get(key, np.zeros(len(calendar)))
        total = np.zeros(len(calendar))
        for child_key in stage.customers:
            child = stages[child_key]
            total = total + pooled(child_key) * child.multiplier_to_supplier
        return total

    for key, stage in stages.items():
        own = observed.get(key, np.zeros(1))
        mu, sigma_1, hurst = _fit_variability(own)
        stage.mu["ORDER"], stage.sigma_1["ORDER"], stage.hurst["ORDER"] = mu, sigma_1, hurst

        pooled_series = pooled(key)
        mu_p, sigma_p, hurst_p = _fit_variability(pooled_series)
        stage.mu["POOLED"], stage.sigma_1["POOLED"], stage.hurst["POOLED"] = mu_p, sigma_p, hurst_p


# ---------------------------------------------------------------------------
# The optimisation
# ---------------------------------------------------------------------------


@dataclass
class Solution:
    service_time: dict[str, int]
    inbound_service_time: dict[str, int]
    net_replenishment_time: dict[str, float]
    safety_stock: dict[str, float]
    total_cost_eur: float


def solve_network(stages: dict[str, Stage], basis: str, z: float) -> Solution:
    """Dynamic programme over the supply tree.

    For every stage and every inbound service time it might face, find the
    outbound service time that minimises the cost of that stage plus everything
    it supplies. Because each stage has a single supplier here, the recursion is
    exact rather than a heuristic.
    """
    children = {k: list(s.customers) for k, s in stages.items()}
    roots = [k for k, s in stages.items() if s.is_external_root]

    def stage_cost(key: str, nrt: float, pipeline: float) -> float:
        """Annual holding cost, not inventory value.

        This is the change that lets the model see that a pallet of finished
        bottles and a pallet-equivalent of concentrate are worth wildly
        different amounts and cost the same to store.
        """
        stage = stages[key]
        return stage.safety_stock(nrt, pipeline, basis, z) * stage.holding_cost_unit_year

    @lru_cache(maxsize=None)
    def best(key: str, si: int) -> tuple[float, int]:
        """Minimum cost of the subtree at `key`, given inbound service time `si`."""
        stage = stages[key]
        max_s = si + stage.lead_time

        if stage.committed_service_time is not None:
            candidates = [stage.committed_service_time]
        else:
            candidates = range(0, min(max_s, MAX_SERVICE_TIME) + 1)

        best_cost, best_s = float("inf"), 0
        for s in candidates:
            if s > max_s:
                continue
            nrt = si + stage.lead_time - s
            cost = stage_cost(key, nrt, si + stage.lead_time)
            for child in children[key]:
                cost += best(child, s)[0]
            if cost < best_cost:
                best_cost, best_s = cost, s
        return best_cost, best_s

    service_time: dict[str, int] = {}
    inbound: dict[str, int] = {}
    nrt: dict[str, float] = {}
    safety: dict[str, float] = {}

    def unroll(key: str, si: int) -> None:
        _, s = best(key, si)
        stage = stages[key]
        service_time[key] = s
        inbound[key] = si
        interval = si + stage.lead_time - s
        nrt[key] = interval
        safety[key] = stage.safety_stock(interval, si + stage.lead_time, basis, z)
        for child in children[key]:
            unroll(child, s)

    total = 0.0
    for root in roots:
        cost, _ = best(root, 0)
        total += cost
        unroll(root, 0)

    return Solution(service_time, inbound, nrt, safety, total)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def solution_frame(stages: dict[str, Stage], solution: Solution, basis: str,
                   variant: str) -> pd.DataFrame:
    rows = []
    for key, stage in stages.items():
        if key not in solution.safety_stock:
            continue
        ss = solution.safety_stock[key]
        rows.append({
            "variant": variant,
            "matnr": stage.matnr,
            "werks": stage.werks,
            "echelon": stage.echelon,
            "kind": stage.kind,
            "lead_time_days": stage.lead_time,
            "inbound_service_time": solution.inbound_service_time[key],
            "service_time": solution.service_time[key],
            "net_replenishment_days": solution.net_replenishment_time[key],
            "sigma_1": stage.sigma_1[basis],
            "hurst": stage.hurst[basis],
            "mu": stage.mu[basis],
            "safety_stock": ss,
            "price_eur": stage.price_eur,
            "safety_stock_eur": ss * stage.price_eur,
            "holding_cost_unit_year": stage.holding_cost_unit_year,
            "holding_cost_eur_year": ss * stage.holding_cost_unit_year,
        })
    return pd.DataFrame(rows)


def run_gsm() -> dict[str, pd.DataFrame]:
    interim = cfg.DATA_INTERIM
    read = lambda n: pd.read_parquet(interim / f"{n}.parquet")  # noqa: E731

    material_plant = read("material_plant")
    plants = read("plants")
    purchase_orders = read("purchase_orders")
    bom = read("bom")
    demand_stats = read("demand_stats")
    demand_daily = read("demand_daily")

    print("Building the guaranteed-service network from the extract ...")
    stages = build_stages(material_plant, plants, purchase_orders, bom, demand_stats)
    linked = sum(1 for s in stages.values() if s.supplier_key)
    print(f"  {len(stages)} stages, {linked} internal supply links, "
          f"{sum(1 for s in stages.values() if s.is_external_root)} externally supplied")

    print("Fitting demand variability on both bases ...")
    attach_demand(stages, demand_daily)

    z = float(norm.ppf(cfg.CUSTOMER_SERVICE_LEVEL))
    print(f"  every stage held to {cfg.CUSTOMER_SERVICE_LEVEL:.0%} (z = {z:.3f}) -- "
          f"the model moves service *times*, never service levels")

    frames = []
    solutions = {}
    for basis, variant in (("ORDER", "GSM_ORDER_SIGMA"), ("POOLED", "GSM_POOLED_SIGMA")):
        print(f"Optimising service times on the {basis} basis ...")
        solution = solve_network(stages, basis, z)
        solutions[variant] = solution
        frames.append(solution_frame(stages, solution, basis, variant))
        value = frames[-1]["safety_stock_eur"].sum()
        print(f"  safety stock EUR {value:,.0f} of capital, "
              f"EUR {solution.total_cost_eur:,.0f} a year to hold")

    result = pd.concat(frames, ignore_index=True)
    path = interim / "meio_policy.parquet"
    result.to_parquet(path, index=False)
    print(f"\n  meio_policy.parquet   {len(result):>8,} rows  "
          f"{path.stat().st_size / 1_048_576:.2f} MB")

    _print_headline(result, stages)
    return {"meio_policy": result}


def _print_headline(result: pd.DataFrame, stages: dict[str, Stage]) -> None:
    baseline_path = cfg.DATA_INTERIM / "baseline_policy.parquet"
    print("\nSafety stock by echelon (EUR):")
    pivot = result.pivot_table(index="echelon", columns="variant",
                               values="safety_stock_eur", aggfunc="sum")
    pivot = pivot.reindex([cfg.ECHELON_DC, cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL])
    print("  " + "".join(f"{c:>20}" for c in ["echelon", *pivot.columns]))
    for ech, row in pivot.iterrows():
        print(f"  {ech:>20}" + "".join(f"{v:>20,.0f}" for v in row))
    print("  " + "".join(f"{c:>20}" for c in ["TOTAL", *[f"{v:,.0f}" for v in pivot.sum()]]))

    if baseline_path.exists():
        base = pd.read_parquet(baseline_path)
        bench = base.groupby("variant")["safety_stock_eur"].sum()
        print("\nAgainst the milestone 3 ladder:")
        for variant in ("AS_MAINTAINED", "MEASURED_SIGMA", "JUDGEMENT_PROFILE"):
            print(f"  {variant:<20} EUR {bench[variant]:>12,.0f}")
        for variant in result["variant"].unique():
            total = result[result["variant"] == variant]["safety_stock_eur"].sum()
            vs_judgement = total / bench["JUDGEMENT_PROFILE"] - 1
            print(f"  {variant:<20} EUR {total:>12,.0f}   "
                  f"{vs_judgement:+.1%} vs the judgement profile")

    print("\nWhere the decoupling points land (service time quoted, days):")
    for variant in result["variant"].unique():
        grp = result[result["variant"] == variant]
        summary = grp.groupby("echelon")["service_time"].mean().reindex(
            [cfg.ECHELON_DC, cfg.ECHELON_BOTTLING, cfg.ECHELON_CENTRAL])
        print(f"  {variant:<20}" + "".join(f"{v:>8.1f}" for v in summary))


if __name__ == "__main__":
    run_gsm()
