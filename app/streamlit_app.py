"""NordBev scenario explorer.

A deployed link a prospect can open, which a .pbix is not. The tabs:

  -. the simplest hands-on version: type in safety days for a central
     warehouse and three local warehouses, then compare with the optimum
     (`guess_tab.py`)
  -. a game: guess how much of a safety stock budget belongs in the central
     warehouse, then a Monte Carlo simulation tries every split and explains
     the answer (`mc_game_tab.py`)
  -. how SEIO and MEIO decide, step by step (`how_tab.py`)
  0. the idea in two minutes: one DC, a few stores, a handful of sliders,
     showing where safety stock sits and what pooling does (`intro_tab.py`)
  1. a five-node teaching network: pick an objective (inventory, cost or
     cash) and watch the safety stock move (UI in `learning_tab.py`)
  2. a live scenario -- move the sliders, watch the euros move
  3. the finding that money cannot buy service
  4. what the method is, in plain language

All arithmetic lives in `src/scenario.py`, which is tested against the
pipeline's own output. This file is UI only.

    streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config as cfg  # noqa: E402
from src import scenario as sc  # noqa: E402
from app import guess_tab, how_tab, intro_tab, learning_tab, mc_game_tab  # noqa: E402

TEAL, RUST, SAND = "#0C6C6D", "#A95D18", "#C08A3E"
RED, INK_FAINT = "#98301F", "#6D7D84"
ECHELON_COLOURS = [SAND, RUST, TEAL]

REPO = "https://github.com/philippweigel/multi_echelon_inventory_optimization"
FULL_APP = "./"   # the same page without the query parameter


# `?view=guess` shows only the "guess the safety days" tab: a clean link to
# hand to someone as a first example. Without it, the full app.
GUESS_ONLY = st.query_params.get("view") == "guess"
# `?view=game` shows only the Monte Carlo placement game.
GAME_ONLY = st.query_params.get("view") == "game"

st.set_page_config(page_title="NordBev inventory scenarios",
                   page_icon="📦", layout="wide",
                   initial_sidebar_state="collapsed" if GUESS_ONLY or GAME_ONLY
                   else "auto")


@st.cache_data
def _nodes() -> pd.DataFrame:
    return sc.load_nodes()


@st.cache_data
def _sweep() -> pd.DataFrame:
    return sc.load_upstream_sweep()


@st.cache_data
def _ceiling() -> pd.DataFrame:
    return sc.load_service_ceiling()


@st.cache_data
def _explainer() -> str:
    return (ROOT / "docs" / "what_is_meio_en.md").read_text(encoding="utf-8")


def eur(value: float, decimals: int = 2) -> str:
    return f"€{value / 1e6:,.{decimals}f}M"


# ---------------------------------------------------------------- tab 2 ----


def _sidebar() -> sc.Scenario:
    st.sidebar.header("Scenario")

    st.sidebar.markdown("**The promise to the customer**")
    customer = st.sidebar.slider(
        "Service level at the regional DCs", 0.95, 0.999,
        float(cfg.CUSTOMER_SERVICE_LEVEL), 0.001, format="%.3f",
        help="The commitment the business has made. Everything in the study "
             "holds this fixed, because releasing capital by serving customers "
             "worse is trivial and worth nothing.")

    st.sidebar.markdown("**The dial that actually matters**")
    upstream = st.sidebar.slider(
        "Service level upstream (plants and works)", 0.50, 0.99, 0.50, 0.01,
        help="50% means no safety stock upstream at all — the stage still "
             "holds cycle stock, and that is what protects it.")

    with st.sidebar.expander("Cost assumptions"):
        st.caption(
            "The pallet rates are the first thing to replace with measured "
            "numbers on a real engagement. Try yours.")
        capital = st.slider("Cost of capital", 0.02, 0.20,
                            float(cfg.CAPITAL_COST_RATE), 0.01)
        rates = {}
        for echelon in sc.ECHELON_ORDER:
            rates[echelon] = st.slider(
                f"Storage, {sc.ECHELON_LABEL[echelon]} (€/pallet/year)",
                0.0, 400.0,
                float(cfg.STORAGE_COST_PER_PALLET_YEAR[echelon]), 5.0)

    with st.sidebar.expander("Lot sizes and data quality"):
        lot = st.slider(
            "Lot size, relative to today", 0.25, 1.0, 1.0, 0.05,
            help="Shrinking lots erodes the cycle stock that protects "
                 "unbuffered upstream stages. The recommendation depends on "
                 "this.")
        fix_gap = st.checkbox(
            "Fix the 36 records with no safety stock", value=True,
            help="Today, 36 of 226 records carry none at all. They cap the "
                 "whole network's service.")

    return sc.Scenario(
        customer_service_level=customer,
        upstream_service_level=upstream,
        capital_cost_rate=capital,
        storage_rates=rates,
        lot_size_multiplier=lot,
        fix_coverage_gap=fix_gap,
    )


def _placement_chart(scenario: sc.Scenario, nodes: pd.DataFrame):
    rows = []
    for name, scen in [("Today", sc.today(scenario)), ("Your scenario", scenario)]:
        grid = sc.by_echelon(sc.evaluate(nodes, scen))
        for echelon, value in grid["safety_stock_eur"].items():
            rows.append({"Scenario": name, "Echelon": echelon,
                         "Safety stock": float(value)})
    frame = pd.DataFrame(rows)

    return alt.Chart(frame).mark_bar().encode(
        y=alt.Y("Scenario:N", title=None, sort=["Today", "Your scenario"]),
        x=alt.X("Safety stock:Q", title="Safety stock",
                axis=alt.Axis(format="~s")),
        color=alt.Color("Echelon:N",
                        scale=alt.Scale(
                            domain=[sc.ECHELON_LABEL[e] for e in sc.ECHELON_ORDER],
                            range=ECHELON_COLOURS),
                        legend=alt.Legend(orient="top", title=None)),
        order=alt.Order("Echelon:N"),
        tooltip=["Scenario", "Echelon", alt.Tooltip("Safety stock:Q", format=",.0f")],
    ).properties(height=170)


def tab_scenario(scenario: sc.Scenario, nodes: pd.DataFrame, sweep: pd.DataFrame):
    result = sc.compare(nodes, scenario)
    fill = sc.interpolated_fill_rate(sweep, scenario.upstream_service_level)
    late = sc.interpolated_internal_late_share(sweep, scenario.upstream_service_level)

    a, b, c, d = st.columns(4)
    a.metric("Held today", eur(result["capital_today"]))
    b.metric("Your scenario", eur(result["capital_scenario"]))
    c.metric("Capital released", eur(result["capital_released"]),
             delta=f"{-result['capital_released'] / result['capital_today']:.0%}")
    d.metric("Holding cost saved p.a.", eur(result["holding_saved"]))

    st.caption(
        "These are **analytic** figures — safety stock plus cycle stock, "
        "recomputed live. The case study headlines €10.62M held today rather "
        "than the €9.87M above because those are **simulated** averages, and "
        "the closed form lands about 7% light overall: lumpy order streams "
        "overshoot the order-up-to level more than the formula allows. The bias "
        "is one-directional and applies to every scenario equally, so "
        "comparisons here hold; only the absolute level is conservative.")

    st.altair_chart(_placement_chart(scenario, nodes), width="stretch")

    left, right = st.columns([3, 2])
    with left:
        st.markdown("#### What the customer sees")
        st.metric("Simulated fill rate", f"{fill:.2%}")
        if sc.is_simulated_point(sweep, scenario.upstream_service_level):
            st.caption("This upstream level was simulated directly.")
        else:
            st.caption(
                "Interpolated between simulated points. The euros above are "
                "recomputed live; **fill rates are not** — measuring one takes "
                "64 replications of 365 days, minutes rather than "
                "milliseconds. Nothing here is extrapolated beyond what was "
                "actually run.")

    with right:
        st.markdown("#### What the plants see")
        st.metric("Internal delivery promises missed", f"{late:.1%}")
        if late > 0.02:
            st.warning(
                "No inventory model prices this. Customers never see it — the "
                "buffer at the DC absorbs it — but planners and plants see it "
                "every week, in expediting and rescheduling. **If internal "
                "on-time delivery is somebody's bonus, this is where the "
                "project dies.**")

    if scenario.lot_size_multiplier < 1.0:
        st.info(
            f"Lot sizes at {scenario.lot_size_multiplier:.0%} of today. "
            "Upstream stages with no safety stock are protected by cycle "
            "stock, which comes from the lot size — so a lot-size reduction "
            "programme running in parallel erodes exactly that protection.")

    if not scenario.fix_coverage_gap:
        st.error(
            "The coverage gap is left open: 36 records carry no safety stock, "
            "so no amount of inventory elsewhere lifts the service ceiling. "
            "See the next tab.")


# ---------------------------------------------------------------- tab 3 ----


def tab_ceiling(ceiling: pd.DataFrame):
    st.markdown(
        "#### Today's setup cannot reach 99.5% service at any inventory level")
    st.markdown(
        "36 of the 226 material/location records carry **no safety stock at "
        "all**. Scaling the policy multiplies zero by a constant, so those "
        "records fail regardless of what is held elsewhere — and they cap the "
        "entire network.")

    curve = ceiling.assign(
        fill_pct=ceiling["fill_rate"] * 100,
        label=ceiling["safety_multiplier"].map(
            lambda m: "today" if m == 1.0 else f"{m:g}× safety stock"))
    top = float(curve["fill_pct"].max())

    line = alt.Chart(curve).mark_line(color=TEAL, strokeWidth=3, point=alt.OverlayMarkDef(
        color="white", stroke=TEAL, strokeWidth=3, size=90)).encode(
        x=alt.X("inventory_eur:Q", title="Average inventory held",
                axis=alt.Axis(format="~s"),
                scale=alt.Scale(zero=False, nice=False, padding=24)),
        y=alt.Y("fill_pct:Q", title="Customer fill rate",
                scale=alt.Scale(domain=[98.6, 99.75]),
                axis=alt.Axis(format=".2f")),
        tooltip=[alt.Tooltip("label:N", title=""),
                 alt.Tooltip("inventory_eur:Q", title="Inventory", format=",.0f"),
                 alt.Tooltip("fill_rate:Q", title="Fill rate", format=".4%")])

    target = alt.Chart(pd.DataFrame({"y": [99.5]})).mark_rule(
        color=INK_FAINT, strokeDash=[3, 4]).encode(y="y:Q")
    cap = alt.Chart(pd.DataFrame({"y": [top]})).mark_rule(
        color=RED, strokeDash=[6, 4]).encode(y="y:Q")

    st.altair_chart((line + target + cap).properties(height=380),
                    width="stretch")

    flat = curve[curve["fill_rate"] >= curve["fill_rate"].max() - 1e-9]
    wasted = float(flat["inventory_eur"].max() - flat["inventory_eur"].min())

    a, b, c = st.columns(3)
    a.metric("The ceiling", f"{top:.4f}%")
    b.metric("Dashed target", "99.50%", delta="unreachable", delta_color="inverse")
    c.metric("Bought nothing at all", eur(wasted, 0))

    st.markdown(
        f"The curve does not flatten gradually — it **stops dead**. At five, "
        f"eight and twelve times today's safety stock the fill rate is "
        f"identical to seven digits. The last {eur(wasted, 0)} buys nothing "
        f"whatsoever.")
    st.success(
        "Setting a buffer on those 36 records costs a few thousand euros and "
        "buys more service than €69M of extra stock. **The problem is not the "
        "quantity of inventory. It is its placement, and no budget fixes "
        "placement.**")
    st.caption(
        "Worth carrying to your own network: before commissioning any "
        "optimisation, ask what fraction of your item/location records carry a "
        "safety stock of zero — and whether that was ever a decision.")


# ------------------------------------------------------------------ main ---


def main_guess_only() -> None:
    """The guess tab and its explainer, without the NordBev sidebar or the
    other tabs."""
    try_it, how = st.tabs(["Try it: guess the safety days", "How does it work?"])
    with try_it:
        guess_tab.render(show_sidebar_note=False)
    with how:
        how_tab.render()
    st.caption(f"[The full app, with more examples]({FULL_APP}) · "
               f"[Code and case study]({REPO})")


def main_game_only() -> None:
    """The Monte Carlo game on its own, as a link to hand to someone."""
    mc_game_tab.render()
    st.caption(f"[The full app, with more examples]({FULL_APP}) · "
               f"[Code and case study]({REPO})")


def main() -> None:
    if GUESS_ONLY:
        main_guess_only()
        return
    if GAME_ONLY:
        main_game_only()
        return
    nodes, sweep, ceiling = _nodes(), _sweep(), _ceiling()

    st.title("Where should the inventory sit?")
    st.markdown(
        "A three-echelon beverage network carrying **€10.6M** of inventory. "
        "Half of it is unnecessary — and the half that isn't sits in the wrong "
        "place. Move the sliders and watch it move."
    )
    st.caption(
        "All data is synthetic; NordBev does not exist. The SAP table shapes "
        "and data defects are modelled on real extracts, the numbers are "
        f"generated, and everything is reproducible — [full study and code]({REPO})."
    )

    scenario = _sidebar()
    guess, game, how, intro, learn, explore, ceiling_tab, explainer = st.tabs(
        ["Try it: guess the safety days", "Game: Monte Carlo placement",
         "How do SEIO and MEIO work?", "Start here: the idea in 2 minutes", "Next: a simple network",
         "Scenario", "What money can't buy", "What is MEIO?"])

    with guess:
        guess_tab.render()
    with game:
        mc_game_tab.render()
    with how:
        how_tab.render()
    with intro:
        intro_tab.render()
    with learn:
        learning_tab.render()
    with explore:
        tab_scenario(scenario, nodes, sweep)
    with ceiling_tab:
        tab_ceiling(ceiling)
    with explainer:
        st.markdown(_explainer())

    st.sidebar.divider()
    st.sidebar.caption(
        f"[Repository]({REPO}) · "
        f"[Assumptions and limitations]({REPO}/blob/main/docs/"
        "assumptions_and_limitations.md)")


if __name__ == "__main__":
    main()
