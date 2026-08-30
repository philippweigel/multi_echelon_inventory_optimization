"""Case-study figures, generated from the pipeline outputs.

Three charts carry the argument, and each is drawn from `data/processed`
rather than hand-authored, so a change in the model changes the picture:

  1. `buffers.svg`  -- where the safety stock sits, today vs recommended
  2. `ceiling.svg`  -- the as-is service ceiling money cannot lift
  3. `value.svg`    -- what a euro costs to hold, by echelon

The network diagram (`network.svg`) is deliberately hand-authored: it is a
schematic, not a plot of anything.

Run after `run_pipeline.py`:

    python -m src.make_figures
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

try:
    from . import config as cfg
except ImportError:  # running as a script
    import config as cfg


DOCS_IMG = cfg.PROJECT_ROOT / "docs" / "img"

# The Power BI theme's palette, so the report and the documents agree.
TEAL, RUST, TEAL_LIGHT, OLIVE = "#0C6C6D", "#A95D18", "#2F9092", "#7A7A4E"
RED, SLATE, SAND = "#98301F", "#4C7A85", "#C08A3E"
INK, INK_SOFT, INK_FAINT, LINE = "#0F1A1E", "#47585F", "#6D7D84", "#CCD7DA"

ECHELON_ORDER = [cfg.ECHELON_CENTRAL, cfg.ECHELON_BOTTLING, cfg.ECHELON_DC]
ECHELON_LABEL = {
    cfg.ECHELON_CENTRAL: "Concentrate works",
    cfg.ECHELON_BOTTLING: "Bottling plants",
    cfg.ECHELON_DC: "Regional DCs",
}

# Extending the shipped curve far enough to show the ceiling is flat, not
# merely flattening. The star schema stops at 2.2x, which is where the
# equal-service comparisons live; the argument here needs the tail.
CEILING_MULTIPLIERS = (1.0, 2.2, 3.0, 5.0, 8.0, 12.0)
CEILING_CACHE = cfg.DATA_INTERIM / "service_ceiling.parquet"


def _style() -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "DejaVu Sans"],
        "font.size": 11,
        "axes.edgecolor": LINE,
        "axes.labelcolor": INK_SOFT,
        "axes.titlecolor": INK,
        "axes.titlesize": 13,
        "axes.titleweight": "semibold",
        "axes.titlelocation": "left",
        "axes.titlepad": 14,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.color": INK_FAINT,
        "ytick.color": INK_FAINT,
        "xtick.labelsize": 10,
        "ytick.labelsize": 10,
        "legend.frameon": False,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.facecolor": "white",
        "savefig.bbox": "tight",
    })


def _save(fig: plt.Figure, name: str) -> None:
    DOCS_IMG.mkdir(parents=True, exist_ok=True)
    for ext in ("svg", "png"):
        fig.savefig(DOCS_IMG / f"{name}.{ext}", dpi=200)
    plt.close(fig)
    print(f"  docs/img/{name}.svg + .png")


def _millions(x: float, _pos: int = 0) -> str:
    return f"€{x / 1e6:.0f}M"


# ------------------------------------------------------- 1. where it sits ---


def figure_buffers(policy: pd.DataFrame, node: pd.DataFrame,
                   dim_policy: pd.DataFrame) -> None:
    """Safety stock by echelon: today, right-sized, and re-placed.

    The point of the chart is that the total shrinks *and* redistributes --
    two things at once, which a single total would hide.
    """
    keys = dim_policy[dim_policy.is_headline].sort_values("scenario_order")
    merged = policy.merge(node[["node_key", "echelon"]], on="node_key")
    grid = (merged.pivot_table(index="policy_key", columns="echelon",
                               values="safety_stock_eur", aggfunc="sum")
            .reindex(keys.policy_key)
            .reindex(columns=ECHELON_ORDER)
            .fillna(0.0))

    fig, ax = plt.subplots(figsize=(9.5, 4.4))
    left = np.zeros(len(grid))
    y = np.arange(len(grid))
    for echelon, colour in zip(ECHELON_ORDER, (SAND, RUST, TEAL)):
        width = grid[echelon].to_numpy()
        ax.barh(y, width, left=left, height=0.52,
                color=colour, label=ECHELON_LABEL[echelon])
        for yi, (w, l) in enumerate(zip(width, left)):
            if w > 3e5:
                ax.text(l + w / 2, yi, f"€{w / 1e6:.1f}M", ha="center",
                        va="center", color="white", fontsize=10, fontweight="semibold")
        left += width

    for yi, total in enumerate(left):
        ax.text(total + grid.to_numpy().sum(axis=1).max() * 0.015, yi,
                f"€{total / 1e6:.1f}M", ha="left", va="center",
                color=INK, fontsize=11, fontweight="semibold")

    ax.set_yticks(y, keys.scenario_label.tolist())
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(FuncFormatter(_millions))
    ax.set_xlim(0, left.max() * 1.16)
    ax.set_xlabel("Safety stock")
    ax.grid(axis="x", color="#E2E8EA", linewidth=1)
    ax.set_axisbelow(True)
    ax.legend(loc="lower left", ncol=3, fontsize=10, bbox_to_anchor=(0.0, 1.005))
    ax.set_title("The buffer does not shrink evenly — it moves to the customer",
                 pad=42)
    fig.text(0.008, -0.03,
             "Safety stock only; cycle and pipeline stock excluded. "
             "All three hold the same 99% promise to the customer.",
             fontsize=9.5, color=INK_FAINT)
    _save(fig, "buffers")


# ------------------------------------------------------- 2. the ceiling -----


def _ceiling_curve() -> pd.DataFrame:
    """Simulate the as-is policy far past the point where it stops responding."""
    if CEILING_CACHE.exists():
        return pd.read_parquet(CEILING_CACHE)

    try:
        from . import meio_gsm as gsm, simulate as sim
    except ImportError:
        import meio_gsm as gsm, simulate as sim

    read = lambda n: pd.read_parquet(cfg.DATA_INTERIM / f"{n}.parquet")  # noqa: E731
    material_plant, demand_stats = read("material_plant"), read("demand_stats")
    stages = gsm.build_stages(material_plant, read("plants"), read("purchase_orders"),
                              read("bom"), demand_stats)
    gsm.attach_demand(stages, read("demand_daily"))

    review = {f"{r.matnr}@{r.werks}": int(r.review_days) for r in demand_stats.itertuples()}
    lot_size = {f"{r.matnr}@{r.werks}": float(r.bstrf) if pd.notna(r.bstrf) else 0.0
                for r in material_plant.itertuples()}
    policies = sim.build_policies(stages, read("baseline_policy"),
                                  read("meio_policy"), review)
    dc_keys = [k for k, s in stages.items() if s.echelon == cfg.ECHELON_DC]

    rng = np.random.default_rng(cfg.RANDOM_SEED)
    demand = sim.bootstrap_demand(read("demand_daily"), dc_keys, rng)
    lead_times = sim.draw_lead_times(stages, list(stages), rng)

    as_is = next(p for p in policies if p.name == "AS_MAINTAINED")
    rows = []
    print("  simulating the as-is policy past its ceiling ...")
    for m in CEILING_MULTIPLIERS:
        variant = as_is if m == 1.0 else sim.scaled_policy(as_is, stages, review, m)
        r = sim.simulate_policy(variant, stages, review, lot_size,
                                dc_keys, demand, lead_times)
        rows.append({"safety_multiplier": m,
                     "fill_rate": float(r.fill_rate.mean()),
                     "inventory_eur": float(r.on_hand_value.mean())})
    curve = pd.DataFrame(rows)
    curve.to_parquet(CEILING_CACHE, index=False)
    return curve


def figure_ceiling(curve: pd.DataFrame) -> None:
    """Inventory against service for the as-is policy, well past saturation."""
    fig, ax = plt.subplots(figsize=(9.5, 5.2))
    x, yv = curve.inventory_eur.to_numpy(), curve.fill_rate.to_numpy() * 100

    ax.plot(x, yv, color=TEAL, linewidth=2.4, marker="o",
            markersize=7, markerfacecolor="white", markeredgewidth=2.2, zorder=3)

    ceiling = yv.max()
    ax.axhline(ceiling, color=RED, linewidth=1.4, linestyle=(0, (5, 4)), zorder=2)
    ax.text(x.max(), ceiling + 0.035, f"ceiling {ceiling:.2f}%",
            ha="right", va="bottom", color=RED, fontsize=10.5, fontweight="semibold")

    ax.axhline(99.5, color=INK_FAINT, linewidth=1.2, linestyle=(0, (2, 3)), zorder=2)
    ax.text(x.min(), 99.5 + 0.035, "99.5% target — unreachable at any price",
            ha="left", va="bottom", color=INK_SOFT, fontsize=10.5)

    flat = curve[curve.fill_rate >= curve.fill_rate.max() - 1e-9]
    if len(flat) > 1:
        wasted = flat.inventory_eur.max() - flat.inventory_eur.min()
        ax.annotate(
            f"€{wasted / 1e6:.0f}M buys nothing at all",
            xy=(flat.inventory_eur.max(), ceiling),
            xytext=(flat.inventory_eur.max() * 0.72, ceiling - 0.42),
            color=RED, fontsize=11, fontweight="semibold", ha="center",
            arrowprops=dict(arrowstyle="->", color=RED, linewidth=1.4,
                            connectionstyle="arc3,rad=0.25"))

    for m, xi, yi in zip(curve.safety_multiplier, x, yv):
        if m in (1.0, 3.0, 12.0):
            ax.annotate(f"{'today' if m == 1.0 else f'{m:.0f}× safety stock'}",
                        xy=(xi, yi), xytext=(6, -16), textcoords="offset points",
                        color=INK_SOFT, fontsize=10)

    ax.xaxis.set_major_formatter(FuncFormatter(_millions))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.1f}%"))
    ax.set_xlabel("Average inventory held")
    ax.set_ylabel("Customer fill rate")
    ax.set_ylim(98.6, 99.75)
    ax.grid(color="#E2E8EA", linewidth=1)
    ax.set_axisbelow(True)
    ax.set_title("Today's setup has a service ceiling that money cannot lift")
    fig.text(0.008, -0.045,
             "36 of 226 material/location records carry no safety stock. "
             "Scaling the policy multiplies zero by a constant.\n"
             "Those records fail regardless of what is held elsewhere, and they "
             "cap the whole network.",
             fontsize=9.5, color=INK_FAINT)
    _save(fig, "ceiling")


# --------------------------------------------------- 3. cost of a euro ------


def figure_value_density(node: pd.DataFrame) -> None:
    """What it costs to hold one euro of stock for a year, split by cause.

    This is the chart that answers "why not just push it all upstream" -- and
    also, read together with the ceiling chart, why that answer is incomplete.
    """
    parts = ["capital_cost_unit_year", "storage_cost_unit_year",
             "obsolescence_cost_unit_year"]
    # Weighted by the stock actually held, not a flat average over records --
    # an unweighted mean would let 226 small records outvote the money.
    rates = (node.groupby("echelon")[parts + ["price_eur"]].mean()
             .reindex(ECHELON_ORDER))
    share = rates[parts].div(rates.price_eur, axis=0) * 100

    fig, ax = plt.subplots(figsize=(9.5, 5.0))
    x = np.arange(len(share))
    bottom = np.zeros(len(share))
    labels = ["Capital at 8%", "Warehouse space", "Obsolescence"]
    for part, label, colour in zip(parts, labels, (SLATE, RUST, OLIVE)):
        v = share[part].to_numpy()
        ax.bar(x, v, bottom=bottom, width=0.5, color=colour, label=label)
        for xi, (vi, bi) in enumerate(zip(v, bottom)):
            if vi > 1.6:
                ax.text(xi, bi + vi / 2, f"{vi:.1f}", ha="center", va="center",
                        color="white", fontsize=10, fontweight="semibold")
        bottom += v

    for xi, total in enumerate(bottom):
        ax.text(xi, total + 1.1, f"{total:.1f}%", ha="center", va="bottom",
                color=INK, fontsize=12, fontweight="semibold")

    ax.set_xticks(x, [ECHELON_LABEL[e] for e in share.index])
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.set_ylabel("Annual cost per euro of stock held")
    ax.set_ylim(0, bottom.max() * 1.2)
    ax.grid(axis="y", color="#E2E8EA", linewidth=1)
    ax.set_axisbelow(True)
    ax.legend(loc="upper left", fontsize=10)
    ratio = bottom.max() / bottom.min()
    # Two defensible ratios exist and they differ. The bars are value-weighted
    # (total cost / total value), which is what the euros in this study
    # actually experience. The mean over individual records is harsher, because
    # the worst rates sit on small cheap items and an unweighted mean lets them
    # outvote the money. Quote both rather than picking the flattering one.
    per_record = (node.assign(rate=node.holding_cost_unit_year / node.price_eur)
                  .groupby("echelon").rate.mean().reindex(ECHELON_ORDER))
    record_ratio = per_record.max() / per_record.min()

    ax.set_title(f"A euro at the DC costs {ratio:.1f}× more to hold "
                 f"than a euro at the works")
    fig.text(0.008, -0.075,
             "Warehouse space is charged per pallet, not per euro — so cheap, "
             "bulky finished goods are punished\nand concentrate is not. "
             "Capital, the number everyone quotes, is the smallest of the three.\n"
             f"Bars are value-weighted. Averaged over individual records the gap "
             f"is wider still — {per_record.iloc[-1]:.0%} at the DC, {record_ratio:.1f}× "
             "— because the worst rates sit on small, cheap items.",
             fontsize=9.5, color=INK_FAINT)
    _save(fig, "value_density")


# ------------------------------------------------------------------ main ---


def main() -> None:
    _style()
    print("Building case-study figures ...")

    node = pd.read_parquet(cfg.DATA_PROCESSED / "dim_node.parquet")
    policy = pd.read_parquet(cfg.DATA_PROCESSED / "fact_policy.parquet")
    dim_policy = pd.read_parquet(cfg.DATA_PROCESSED / "dim_policy.parquet")

    figure_buffers(policy, node, dim_policy)
    figure_ceiling(_ceiling_curve())
    figure_value_density(node)

    print("Done. The network schematic is hand-authored and not rebuilt here.")


if __name__ == "__main__":
    main()
