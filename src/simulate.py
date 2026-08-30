"""
Put every policy in front of the same demand and measure what actually happens.

Milestones 3 and 4 produced five policies and a number for each. Every one of
those numbers rests on a formula that assumes something -- normal demand, a
supplier that delivers on time, variability that scales in a particular way. A
simulation does not care what was assumed. It runs the material flow and reports
what came out.

Three design decisions make the comparison fair, and each matters:

1. **Common random numbers.** Every policy sees byte-identical demand and
   byte-identical lead-time realisations. A difference between two policies is
   therefore a difference between the policies, not between two draws of noise.

2. **An engine written for this job, not the one that made the data.** Reusing
   `generate_sap_data.simulate` would validate the pipeline against its own
   assumptions. This engine is separate, and the two agree only because the
   physics is the same.

3. **Demand comes from the observed history, not from a model.** Replications
   are built by moving-block bootstrap over the real series, with block
   positions drawn *once per replication and applied to every location*, so
   promotions and seasons still line up across DCs the way they do in reality.

The question this milestone exists to settle: the judgement profile from
milestone 3 is the cheapest policy on the page, and it plans a DC at 99% while
planning that DC's supplier at 95%. Does it deliver 99% to customers or not?

Run:  python -m src.simulate
"""

from __future__ import annotations

import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402
from src import meio_gsm as gsm  # noqa: E402

REPLICATIONS = 64
HORIZON_DAYS = 365
WARMUP_DAYS = 90
BOOTSTRAP_BLOCK = 28

POLICIES = ("AS_MAINTAINED", "MEASURED_SIGMA", "JUDGEMENT_PROFILE", "DC_BUFFERED",
            "GSM_ORDER_SIGMA", "GSM_POOLED_SIGMA")

# Upstream service levels traced by `upstream_service_sweep`. 0.50 is z = 0:
# no upstream safety stock at all, only cycle and lot-size stock.
UPSTREAM_LEVELS = (0.99, 0.975, 0.95, 0.90, 0.80, 0.70, 0.60, 0.50)


# ---------------------------------------------------------------------------
# Policies
# ---------------------------------------------------------------------------


@dataclass
class Policy:
    """Everything the simulation needs to run one way of planning the network."""

    name: str
    safety_stock: dict[str, float]
    service_time: dict[str, int]  # days a stage waits before shipping to its customer
    order_up_to: dict[str, float] = field(default_factory=dict)


def build_policies(stages: dict[str, gsm.Stage], baseline: pd.DataFrame,
                   meio: pd.DataFrame, review: dict[str, int]) -> list[Policy]:
    """Turn each recommendation into an operating policy.

    Every stage runs a periodic-review order-up-to policy. The single-echelon
    policies quote no service time, so each stage covers its own full
    replenishment lead time. The multi-echelon policies quote the service times
    the optimiser chose, so a stage covers only the net replenishment time and
    delays its customer by the rest -- which is the promise it made.
    """
    policies: list[Policy] = []

    for name in POLICIES:
        if name.startswith("GSM"):
            rows = meio[meio["variant"] == name]
            service = {f"{r.matnr}@{r.werks}": int(r.service_time) for r in rows.itertuples()}
        else:
            rows = baseline[baseline["variant"] == name]
            service = {f"{r.matnr}@{r.werks}": 0 for r in rows.itertuples()}
        safety = {f"{r.matnr}@{r.werks}": float(r.safety_stock) for r in rows.itertuples()}

        policy = Policy(name=name, safety_stock=safety, service_time=service)
        _set_order_up_to(policy, stages, review)
        policies.append(policy)

    return policies


def _set_order_up_to(policy: Policy, stages: dict[str, gsm.Stage],
                     review: dict[str, int]) -> None:
    """Order-up-to level = expected demand over what the stage must cover.

    The stage covers its net replenishment time: the supplier's quoted service
    time, plus its own replenishment time, plus the review period it has to wait
    before it can order again, less whatever service time it quotes onward.

    `stage.lead_time` already carries the review period -- see `Stage` -- so it
    must not be added a second time here. It was, in a first version, and the
    result was a simulation holding roughly twice the stock the policy called
    for.
    """
    for key, stage in stages.items():
        si = policy.service_time.get(stage.supplier_key, 0) if stage.supplier_key else 0
        s = policy.service_time.get(key, 0)
        nrt = max(0.0, si + stage.lead_time - s)
        policy.order_up_to[key] = stage.mu["ORDER"] * nrt + policy.safety_stock.get(key, 0.0)


# ---------------------------------------------------------------------------
# Demand: bootstrap replications from the observed history
# ---------------------------------------------------------------------------


def bootstrap_demand(demand_daily: pd.DataFrame, dc_keys: list[str],
                     rng: np.random.Generator) -> np.ndarray:
    """Moving-block bootstrap, shape (locations, replications, days).

    Block start positions are drawn once per replication and reused for every
    location. Drawing them independently would break the correlation between
    DCs -- a hot fortnight lifts demand everywhere at once, and a simulation
    that loses that correlation understates how much stock a network needs.
    """
    series = {}
    length = 0
    for key in dc_keys:
        matnr, werks = key.split("@")
        grp = demand_daily[(demand_daily["matnr"] == matnr) & (demand_daily["werks"] == werks)]
        values = grp.sort_values("budat")["demand_qty"].to_numpy(dtype=np.float32)
        series[key] = values
        length = max(length, values.size)

    total_days = WARMUP_DAYS + HORIZON_DAYS
    n_blocks = int(np.ceil(total_days / BOOTSTRAP_BLOCK))
    out = np.zeros((len(dc_keys), REPLICATIONS, total_days), dtype=np.float32)

    for rep in range(REPLICATIONS):
        starts = rng.integers(0, max(1, length - BOOTSTRAP_BLOCK), size=n_blocks)
        for i, key in enumerate(dc_keys):
            values = series[key]
            if values.size == 0:
                continue
            path = []
            for start in starts:
                begin = int(start) % max(1, values.size - BOOTSTRAP_BLOCK)
                path.append(values[begin:begin + BOOTSTRAP_BLOCK])
            joined = np.concatenate(path)[:total_days]
            if joined.size < total_days:
                joined = np.pad(joined, (0, total_days - joined.size))
            out[i, rep] = joined

    return out


def draw_lead_times(stages: dict[str, gsm.Stage], keys: list[str],
                    rng: np.random.Generator) -> dict[str, np.ndarray]:
    """One lead-time realisation per stage, replication and order day.

    Pre-drawn so that every policy sees exactly the same supply behaviour. If
    these were drawn as orders were placed, two policies ordering on different
    days would get different luck and the comparison would be contaminated.
    """
    total_days = WARMUP_DAYS + HORIZON_DAYS
    draws: dict[str, np.ndarray] = {}
    for key in keys:
        stage = stages[key]
        base = max(1.0, float(stage.replenishment_days))
        spread = max(0.3, stage.sigma_lead_time)
        sample = rng.normal(base, spread, size=(REPLICATIONS, total_days))
        draws[key] = np.clip(np.rint(sample), 1, None).astype(np.int16)
    return draws


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


@dataclass
class Metrics:
    policy: str
    fill_rate: np.ndarray  # per replication, customer-facing
    on_hand_value: np.ndarray  # per replication, average EUR of capital
    holding_cost: np.ndarray  # per replication, EUR a year to hold it
    stockout_days: np.ndarray
    internal_late_share: np.ndarray  # share of internal shipments missed
    per_node: pd.DataFrame


def simulate_policy(policy: Policy, stages: dict[str, gsm.Stage], review: dict[str, int],
                    lot_size: dict[str, float], dc_keys: list[str],
                    demand: np.ndarray, lead_times: dict[str, np.ndarray]) -> Metrics:
    """Run one policy across all replications simultaneously.

    State is held as arrays over replications, so the whole comparison is a few
    hundred thousand vector operations rather than tens of millions of scalar
    ones. Open orders are tracked per customer, not pooled per supplier: a
    supplier with three customers has to allocate one pile of stock between
    them, and pooling them lets the same units be shipped three times over.
    """
    total_days = WARMUP_DAYS + HORIZON_DAYS
    R = REPLICATIONS
    keys = list(stages)
    order = _topological_order(stages)
    dc_index = {k: i for i, k in enumerate(dc_keys)}

    on_hand = {k: np.zeros(R) for k in keys}
    on_order = {k: np.zeros(R) for k in keys}
    arrivals: dict[str, dict[int, np.ndarray]] = {k: {} for k in keys}
    # supplier -> list of [customer, due day, outstanding quantity in supplier units]
    open_orders: dict[str, list[list]] = {k: [] for k in keys}
    unshipped = {k: np.zeros(R) for k in keys}
    last_review = {k: -999 for k in keys}

    demanded = np.zeros(R)
    served = np.zeros(R)
    holding_cost_sum = np.zeros(R)
    stockouts = np.zeros(R)
    internal_promised = np.zeros(R)
    internal_late = np.zeros(R)
    onhand_value_sum = np.zeros(R)
    node_onhand = {k: np.zeros(R) for k in keys}
    node_served = {k: np.zeros(R) for k in keys}
    node_demanded = {k: np.zeros(R) for k in keys}
    # Stockout days count how long a location is short; stockout *events* count
    # how often it goes short. Separating them answers whether a change
    # prevents shortages or merely shortens them.
    node_short_days = {k: np.zeros(R) for k in dc_keys}
    node_short_events = {k: np.zeros(R) for k in dc_keys}
    was_short = {k: np.zeros(R, dtype=bool) for k in dc_keys}

    for key in keys:
        on_hand[key][:] = policy.order_up_to.get(key, 0.0)

    def deliver(customer: str, quantity: np.ndarray, day: int) -> None:
        """Put a shipment into the customer's inbound pipeline.

        `on_order` is *not* touched here: it was credited when the order was
        placed. Crediting it on shipment instead means a stage sees nothing on
        order during its supplier's quoted service time, and re-orders the same
        quantity at every review until the goods appear. That inflated the
        multi-echelon policies by roughly a factor of two and left the
        single-echelon ones untouched, because those quote no service time and
        ship the same day.
        """
        lt = lead_times[customer][:, day]
        for delay in np.unique(lt):
            target = day + int(delay)
            portion = np.where(lt == delay, quantity, 0.0)
            if target in arrivals[customer]:
                arrivals[customer][target] = arrivals[customer][target] + portion
            else:
                arrivals[customer][target] = portion

    for t in range(total_days):
        measuring = t >= WARMUP_DAYS

        # 1. Goods receipts.
        for key in keys:
            incoming = arrivals[key].pop(t, None)
            if incoming is not None:
                on_hand[key] += incoming
                on_order[key] -= incoming

        # 2. Customer demand at the DCs -- lost sales, exactly as in reality.
        for key in dc_keys:
            d = demand[dc_index[key], :, t].astype(np.float64)
            issued = np.minimum(d, on_hand[key])
            on_hand[key] -= issued
            short = d > issued + 1e-9
            if measuring:
                demanded += d
                served += issued
                stockouts += short
                node_demanded[key] += d
                node_served[key] += issued
                node_short_days[key] += short
                node_short_events[key] += short & ~was_short[key]
            was_short[key] = short

        # 3. Reviews, downstream first so orders cascade upstream on the same day.
        for key in order[::-1]:
            stage = stages[key]
            r = review.get(key, 7)
            if t - last_review[key] < r:
                continue
            last_review[key] = t
            position = on_hand[key] + on_order[key] - unshipped[key]
            qty = np.maximum(policy.order_up_to.get(key, 0.0) - position, 0.0)
            lot = lot_size.get(key, 0.0)
            if lot > 0:
                qty = np.ceil(qty / lot) * lot
            if not np.any(qty > 0):
                continue

            supplier = stage.supplier_key
            on_order[key] += qty
            if supplier is None:
                deliver(key, qty, t)
            else:
                # A stage that quotes no service time fills the order today; one
                # that quotes S days fills it S days from now, which is exactly
                # the promise the optimiser priced.
                promised = t + policy.service_time.get(supplier, 0)
                need = qty * _share(stages, supplier, key)
                open_orders[supplier].append([key, promised, need])
                unshipped[supplier] += need

        # 4. Ship what is due, allocating one stock pile across customers in turn.
        for key in order:
            queue = open_orders[key]
            if not queue:
                continue
            stock = on_hand[key]
            still_open = []
            for entry in queue:
                customer, due, qty = entry
                if due > t:
                    still_open.append(entry)
                    continue
                ship = np.minimum(qty, stock)
                stock = stock - ship
                remaining = qty - ship
                unshipped[key] -= ship
                if measuring:
                    internal_promised += qty
                    internal_late += remaining
                # The customer receives its own units, not the supplier's.
                deliver(customer, ship / _share(stages, key, customer), t)
                if np.any(remaining > 1e-9):
                    still_open.append([customer, due, remaining])
            on_hand[key] = stock
            open_orders[key] = still_open

        # 5. Record.
        if measuring:
            for key in keys:
                onhand_value_sum += on_hand[key] * stages[key].price_eur
                holding_cost_sum += on_hand[key] * stages[key].holding_cost_unit_year
                node_onhand[key] += on_hand[key]

    days = HORIZON_DAYS
    fill = np.where(demanded > 0, served / np.maximum(demanded, 1e-9), 1.0)
    per_node = pd.DataFrame([
        {
            "policy": policy.name,
            "matnr": stages[k].matnr,
            "werks": stages[k].werks,
            "echelon": stages[k].echelon,
            "kind": stages[k].kind,
            "avg_on_hand": float(node_onhand[k].mean() / days),
            "avg_on_hand_eur": float(node_onhand[k].mean() / days * stages[k].price_eur),
            "holding_cost_eur_year": float(node_onhand[k].mean() / days
                                           * stages[k].holding_cost_unit_year),
            # A fill rate is a ratio and cannot be summed. Storing the two
            # quantities behind it lets a report compute the rate correctly at
            # any grain -- one material, one plant, or the whole network --
            # instead of averaging node-level ratios, which weights a corner
            # shop the same as the largest DC.
            "demand_units": float(node_demanded[k].mean()) if k in dc_index else np.nan,
            "served_units": float(node_served[k].mean()) if k in dc_index else np.nan,
            "fill_rate": float(np.mean(np.where(node_demanded[k] > 0,
                                                node_served[k] / np.maximum(node_demanded[k], 1e-9),
                                                np.nan)))
            if k in dc_index else np.nan,
            "stockout_days": float(node_short_days[k].mean()) if k in dc_index else np.nan,
            "stockout_events": float(node_short_events[k].mean()) if k in dc_index else np.nan,
        }
        for k in keys
    ])

    return Metrics(
        policy=policy.name,
        fill_rate=fill,
        on_hand_value=onhand_value_sum / days,
        holding_cost=holding_cost_sum / days,
        stockout_days=stockouts / days,
        internal_late_share=np.where(internal_promised > 0,
                                     internal_late / np.maximum(internal_promised, 1e-9), 0.0),
        per_node=per_node,
    )


def _share(stages: dict[str, gsm.Stage], supplier: str, customer: str) -> float:
    """Units of the supplier's material consumed per unit of the customer's.

    One case of finished goods takes `conc_l_per_case` litres of concentrate, so
    an order for N cases becomes an order for N * factor litres, and a shipment
    of M litres arrives as M / factor cases. Getting this the wrong way round
    silently rescales the entire upstream network.
    """
    return stages[customer].multiplier_to_supplier or 1.0


def _topological_order(stages: dict[str, gsm.Stage]) -> list[str]:
    """Suppliers before the stages they supply."""
    order: list[str] = []
    seen: set[str] = set()

    def visit(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        order.append(key)
        for child in stages[key].customers:
            visit(child)

    for key, stage in stages.items():
        if stage.is_external_root:
            visit(key)
    for key in stages:
        visit(key)
    return order


# ---------------------------------------------------------------------------
# The efficient frontier
# ---------------------------------------------------------------------------

SAFETY_MULTIPLIERS = (0.4, 0.6, 0.8, 1.0, 1.3, 1.7, 2.2)


def scaled_policy(policy: Policy, stages: dict[str, gsm.Stage], review: dict[str, int],
                  multiplier: float) -> Policy:
    """The same policy with every safety stock scaled by a constant.

    Scaling preserves the *shape* of a policy -- where it puts stock relative to
    everywhere else -- while moving it up and down the service curve. That is
    what makes two policies comparable: read each curve at the same service
    level and the difference in inventory is attributable to the shape alone.
    """
    scaled = Policy(
        name=policy.name,
        safety_stock={k: v * multiplier for k, v in policy.safety_stock.items()},
        service_time=dict(policy.service_time),
    )
    _set_order_up_to(scaled, stages, review)
    return scaled


def inventory_at_service(curve: pd.DataFrame, target: float) -> float:
    """Interpolate the inventory a policy needs to reach a given fill rate.

    Comparing policies at their own natural operating points compares two
    things at once -- cost and service. This holds service fixed so that only
    cost varies, which is the only comparison that answers "is this policy
    better".
    """
    curve = curve.sort_values("fill_rate")
    if target <= curve["fill_rate"].iloc[0]:
        return float(curve["inventory_eur"].iloc[0])
    if target >= curve["fill_rate"].iloc[-1]:
        return float("nan")  # never reaches it in the range tested
    return float(np.interp(target, curve["fill_rate"], curve["inventory_eur"]))


# ---------------------------------------------------------------------------
# How much upstream protection is actually worth
# ---------------------------------------------------------------------------


def upstream_service_sweep(stages, review, lot_size, dc_keys, demand, lead_times,
                           baseline: pd.DataFrame) -> pd.DataFrame:
    """Hold the customer commitment fixed; vary only the upstream service level.

    The judgement profile in milestone 3 lowered the upstream target to 95% and
    cost the customer nothing. That immediately raises the obvious question:
    why 95%? This traces the whole range down to 50% -- a safety factor of zero,
    meaning no upstream safety stock whatsoever -- and measures what each step
    costs in customer service.

    The answer is the most surprising result in the project, and it is the
    reason `DC_BUFFERED` exists as a policy at all.
    """
    from scipy.stats import norm

    from src.policy_baseline import safety_stock_measured

    stats = pd.read_parquet(cfg.DATA_INTERIM / "demand_stats.parquet")
    indexed = stats.set_index(["matnr", "werks"])
    sigma = indexed["sigma_lt_empirical"].fillna(indexed["sigma_lt_sqrt_rule"])
    z_customer = float(norm.ppf(cfg.CUSTOMER_SERVICE_LEVEL))

    rows = []
    for level in UPSTREAM_LEVELS:
        z_upstream = float(norm.ppf(level)) if level > 0.5 else 0.0
        safety = {}
        for key, stage in stages.items():
            idx = (stage.matnr, stage.werks)
            if idx not in indexed.index:
                continue
            row = indexed.loc[idx]
            z = z_customer if stage.echelon == cfg.ECHELON_DC else z_upstream
            value = safety_stock_measured(
                pd.Series([sigma.loc[idx]]),
                pd.Series([row["mean_calendar_day"]]),
                pd.Series([row["lt_actual_std"] if pd.notna(row["lt_actual_std"]) else 0.0]),
                z,
            ).iloc[0]
            safety[key] = max(0.0, float(value))

        policy = Policy(name=f"upstream_{level:.3f}", safety_stock=safety,
                        service_time={k: 0 for k in stages})
        _set_order_up_to(policy, stages, review)
        metrics = simulate_policy(policy, stages, review, lot_size, dc_keys, demand, lead_times)

        upstream_value = sum(v * stages[k].price_eur for k, v in safety.items()
                             if stages[k].echelon != cfg.ECHELON_DC)
        rows.append({
            "upstream_service_level": level,
            "upstream_safety_eur": upstream_value,
            "inventory_eur": float(metrics.on_hand_value.mean()),
            "holding_cost_eur_year": float(metrics.holding_cost.mean()),
            "customer_fill_rate": float(metrics.fill_rate.mean()),
            "worst_replication": float(metrics.fill_rate.min()),
            "internal_late_share": float(metrics.internal_late_share.mean()),
        })
        print(f"  upstream {level:>6.1%}  customer fill {rows[-1]['customer_fill_rate']:.3%}  "
              f"inventory EUR {rows[-1]['inventory_eur']:>11,.0f}")

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


CEILING_MULTIPLIERS = (1.0, 2.2, 3.0, 5.0, 8.0, 12.0)


def service_ceiling_sweep(stages, review, lot_size, dc_keys, demand, lead_times,
                          policies) -> pd.DataFrame:
    """Scale the as-is safety stock far past saturation and watch it stop.

    `SAFETY_MULTIPLIERS` stops at 2.2x, which is where the equal-service
    comparisons live. That range shows the curve bending but not what it does
    afterwards, and the difference matters: a curve that flattens gradually
    invites "so buy a bit more", while one that stops dead does not.

    36 of the 226 records carry no safety stock at all. Scaling multiplies zero
    by a constant, so those records never gain protection however much is spent
    elsewhere -- and they cap the network. Twelve times today's safety stock is
    roughly EUR 80M and buys the same fill rate as five times.

    Only the as-is policy is swept. The other policies have no coverage gap, so
    there is nothing to demonstrate.
    """
    as_is = next(p for p in policies if p.name == "AS_MAINTAINED")
    rows = []
    for multiplier in CEILING_MULTIPLIERS:
        variant = (as_is if multiplier == 1.0
                   else scaled_policy(as_is, stages, review, multiplier))
        m = simulate_policy(variant, stages, review, lot_size, dc_keys,
                            demand, lead_times)
        rows.append({
            "policy": as_is.name,
            "safety_multiplier": multiplier,
            "fill_rate": float(m.fill_rate.mean()),
            "inventory_eur": float(m.on_hand_value.mean()),
            "holding_cost_eur_year": float(m.holding_cost.mean()),
        })
        print(f"  {multiplier:>5.1f}x  fill {rows[-1]['fill_rate']:.4%}  "
              f"EUR {rows[-1]['inventory_eur']:>12,.0f}")
    return pd.DataFrame(rows)


def run_simulation() -> dict[str, pd.DataFrame]:
    interim = cfg.DATA_INTERIM
    read = lambda n: pd.read_parquet(interim / f"{n}.parquet")  # noqa: E731

    material_plant = read("material_plant")
    demand_stats = read("demand_stats")
    stages = gsm.build_stages(material_plant, read("plants"), read("purchase_orders"),
                              read("bom"), demand_stats)
    gsm.attach_demand(stages, read("demand_daily"))

    review = {f"{r.matnr}@{r.werks}": int(r.review_days) for r in demand_stats.itertuples()}
    lot_size = {f"{r.matnr}@{r.werks}": float(r.bstrf) if pd.notna(r.bstrf) else 0.0
                for r in material_plant.itertuples()}

    policies = build_policies(stages, read("baseline_policy"), read("meio_policy"), review)
    dc_keys = [k for k, s in stages.items() if s.echelon == cfg.ECHELON_DC]

    print(f"Building {REPLICATIONS} replications of {HORIZON_DAYS} days "
          f"by moving-block bootstrap ...")
    rng = np.random.default_rng(cfg.RANDOM_SEED)
    demand = bootstrap_demand(read("demand_daily"), dc_keys, rng)
    lead_times = draw_lead_times(stages, list(stages), rng)
    print(f"  identical demand and lead times for every policy "
          f"({demand.nbytes / 1e6:.0f} MB)")

    results, node_frames = [], []
    for policy in policies:
        print(f"Simulating {policy.name} ...")
        metrics = simulate_policy(policy, stages, review, lot_size, dc_keys, demand, lead_times)
        node_frames.append(metrics.per_node)
        results.append({
            "policy": policy.name,
            "fill_rate_mean": float(metrics.fill_rate.mean()),
            "fill_rate_p05": float(np.percentile(metrics.fill_rate, 5)),
            "fill_rate_min": float(metrics.fill_rate.min()),
            "stockout_day_share": float(metrics.stockout_days.mean()),
            "internal_late_share": float(metrics.internal_late_share.mean()),
            "avg_inventory_eur": float(metrics.on_hand_value.mean()),
            "holding_cost_eur_year": float(metrics.holding_cost.mean()),
        })
        print(f"  fill rate {results[-1]['fill_rate_mean']:.2%}   "
              f"inventory EUR {results[-1]['avg_inventory_eur']:,.0f}")

    summary = pd.DataFrame(results)
    per_node = pd.concat(node_frames, ignore_index=True)
    summary.to_parquet(interim / "simulation_summary.parquet", index=False)
    per_node.to_parquet(interim / "simulation_per_node.parquet", index=False)

    print(f"\nSweeping {len(SAFETY_MULTIPLIERS)} safety-stock levels per policy to trace")
    print("the service/inventory curve, so the policies can be read off at equal service ...")
    curve_rows = []
    for policy in policies:
        for multiplier in SAFETY_MULTIPLIERS:
            variant = (policy if multiplier == 1.0
                       else scaled_policy(policy, stages, review, multiplier))
            m = simulate_policy(variant, stages, review, lot_size, dc_keys, demand, lead_times)
            curve_rows.append({
                "policy": policy.name,
                "safety_multiplier": multiplier,
                "fill_rate": float(m.fill_rate.mean()),
                "inventory_eur": float(m.on_hand_value.mean()),
                "holding_cost_eur_year": float(m.holding_cost.mean()),
            })
        print(f"  {policy.name:<20} traced")

    frontier = pd.DataFrame(curve_rows)
    frontier.to_parquet(interim / "simulation_frontier.parquet", index=False)

    print("\nHolding the customer commitment fixed and varying only the upstream")
    print("service level, to find out what upstream protection is actually worth ...")
    sweep = upstream_service_sweep(stages, review, lot_size, dc_keys, demand, lead_times,
                                   read("baseline_policy"))
    sweep.to_parquet(interim / "upstream_sweep.parquet", index=False)

    print("\nPushing the as-is policy far past the point where it stops responding,")
    print("to establish that its service ceiling is flat rather than merely flattening ...")
    ceiling = service_ceiling_sweep(stages, review, lot_size, dc_keys, demand,
                                    lead_times, policies)
    ceiling.to_parquet(interim / "service_ceiling.parquet", index=False)

    _print_verdict(summary, frontier, sweep)
    return {"simulation_summary": summary, "simulation_per_node": per_node,
            "simulation_frontier": frontier, "upstream_sweep": sweep,
            "service_ceiling": ceiling}


def _print_verdict(summary: pd.DataFrame, frontier: pd.DataFrame,
                   sweep: pd.DataFrame) -> None:
    print(f"\n{'policy':<22}{'fill rate':>11}{'capital':>14}{'holding /yr':>14}"
          f"{'internal miss':>15}")
    for row in summary.itertuples():
        print(f"  {row.policy:<20}{row.fill_rate_mean:>11.2%}"
              f"{row.avg_inventory_eur:>14,.0f}{row.holding_cost_eur_year:>14,.0f}"
              f"{row.internal_late_share:>15.1%}")

    print("\nThe policies do not land on the same service level, so comparing their")
    print("costs directly compares two things at once. Read instead off the curve:")

    target = float(summary["fill_rate_mean"].min())
    target = max(target, 0.985)
    print(f"\nInventory required to deliver a {target:.2%} fill rate:")
    at_equal = {}
    for policy, grp in frontier.groupby("policy"):
        value = inventory_at_service(grp, target)
        at_equal[policy] = value
        shown = f"EUR {value:>12,.0f}" if value == value else "not reachable"
        print(f"  {policy:<22}{shown}")

    usable = {k: v for k, v in at_equal.items() if v == v}
    if usable:
        best = min(usable, key=usable.get)
        worst = max(usable, key=usable.get)
        print(f"\n  cheapest at equal service: {best} "
              f"(EUR {usable[best]:,.0f})")
        print(f"  most expensive:            {worst} "
              f"(EUR {usable[worst]:,.0f})")
        print(f"  spread:                    EUR {usable[worst] - usable[best]:,.0f}")

    top, bottom = sweep.iloc[0], sweep.iloc[-1]
    print("\nWhat upstream safety stock is worth, with the customer commitment fixed:")
    print(f"  upstream at {top['upstream_service_level']:.0%}: "
          f"customer fill {top['customer_fill_rate']:.3%}, "
          f"inventory EUR {top['inventory_eur']:,.0f}")
    print(f"  upstream at {bottom['upstream_service_level']:.0%} (no safety stock at all): "
          f"customer fill {bottom['customer_fill_rate']:.3%}, "
          f"inventory EUR {bottom['inventory_eur']:,.0f}")
    print(f"  -> removing every euro of upstream safety stock costs "
          f"{(top['customer_fill_rate'] - bottom['customer_fill_rate']) * 100:.2f} points of")
    print(f"     customer fill rate and releases EUR "
          f"{top['inventory_eur'] - bottom['inventory_eur']:,.0f}.")


if __name__ == "__main__":
    run_simulation()
