"""How SEIO and MEIO decide: a step-by-step walkthrough for newcomers.

UI only. Every number comes from `src/how_example.py`, which is tested. One
central warehouse and one store first, then more stores, every number small
enough to check by hand.
"""

from __future__ import annotations

import math

import altair as alt
import pandas as pd
import streamlit as st

from src import how_example as hx

TEAL, RUST, SAND, GREY, INK_FAINT = "#0C6C6D", "#A95D18", "#C08A3E", "#B9C3C7", "#6D7D84"
STORES_KEY = "how_stores"


def _chain_dot(n_stores: int) -> str:
    lines = ['digraph { rankdir=LR; bgcolor="transparent";',
             'node [shape=box, style="rounded", fontname="sans-serif", fontsize=11];',
             'edge [fontname="sans-serif", fontsize=10, color="#6D7D84"];',
             f'"Supplier" [color="{GREY}"];',
             f'"Central warehouse" [color="{RUST}"];',
             f'"Supplier" -> "Central warehouse" [label="{hx.SUPPLIER_DAYS} days"];']
    for i in range(n_stores):
        name = "Store" if n_stores == 1 else f"Store {chr(65 + i)}"
        lines.append(f'"{name}" [label=<<b>{name}</b><br/>sells {hx.DAILY_SALES:.0f} ± '
                     f'{hx.DAILY_SWING:.0f} per day>, color="{TEAL}"];')
        lines.append(f'"Central warehouse" -> "{name}" [label="{hx.STORE_DAYS} days"];')
    lines.append("}")
    return "\n".join(lines)


def _plans_chart(plans: list[hx.Plan]):
    rows = []
    for p in plans:
        rows.append({"plan": p.name, "where": "Central warehouse", "units": p.central_units})
        rows.append({"plan": p.name, "where": "Store(s)", "units": p.store_units})
    data = pd.DataFrame(rows)
    return alt.Chart(data).mark_bar().encode(
        y=alt.Y("plan:N", title=None, sort=[p.name for p in plans]),
        x=alt.X("units:Q", title="Safety stock (units)", stack=True),
        color=alt.Color("where:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=["Central warehouse", "Store(s)"],
                                        range=[RUST, TEAL])),
        tooltip=["plan", "where", alt.Tooltip("units:Q", format=",.0f")],
    ).properties(height=60 * len(plans) + 30)


def _stores_chart(selected: int):
    rows = []
    for n in range(1, 9):
        rows.append({"stores": n, "option": "A: buffer in the central warehouse",
                     "units": hx.option_a(n).total_units})
        rows.append({"stores": n, "option": "B: buffer only in the stores",
                     "units": hx.option_b(n).total_units})
    data = pd.DataFrame(rows)
    lines = alt.Chart(data).mark_line(point=True).encode(
        x=alt.X("stores:O", title="Number of stores", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("units:Q", title="Total safety stock (units)"),
        color=alt.Color("option:N", title=None, legend=alt.Legend(orient="top", columns=1, labelLimit=0),
                        scale=alt.Scale(range=[RUST, TEAL])),
        tooltip=["stores", "option", alt.Tooltip("units:Q", format=",.0f")])
    rule = alt.Chart(pd.DataFrame({"stores": [selected]})).mark_rule(
        color=INK_FAINT, strokeDash=[4, 4]).encode(x="stores:O")
    return (lines + rule).properties(height=260)


def render() -> None:
    z = hx.z()
    st.markdown("#### How do SEIO and MEIO decide? A step-by-step example")
    st.info(
        "**In one sentence:** SEIO lets every warehouse protect itself; MEIO looks "
        "at the whole chain and asks *who* should hold the protection. Same service "
        "for the customer, often less stock.")

    # 1 ------------------------------------------------------------------
    st.markdown("##### Step 1 · The smallest possible example")
    st.markdown(
        f"A supplier needs **{hx.SUPPLIER_DAYS} days** to deliver to a central "
        f"warehouse. The central warehouse needs **{hx.STORE_DAYS} days** to deliver "
        f"to one store. The store sells **{hx.DAILY_SALES:.0f} units a day** on "
        f"average, but some days more, some less: typically **± "
        f"{hx.DAILY_SWING:.0f}**. The store must have the product on the shelf "
        f"**{hx.SERVICE_LEVEL:.0%} of the time**.")
    pic, _ = st.columns([3, 1])
    pic.graphviz_chart(_chain_dot(1), width="stretch")

    # 2 ------------------------------------------------------------------
    st.markdown("##### Step 2 · One rule for safety stock")
    st.markdown(
        "While you wait for a delivery, sales can run higher than usual. Safety "
        "stock covers that. Both approaches use the same rule:")
    st.markdown(
        f"> **Safety stock = {z:.2f} × daily swing × √(days you have to cover)**")
    left, right = st.columns([3, 2])
    with left:
        st.markdown(
            f"- **{z:.2f}** is the safety factor for {hx.SERVICE_LEVEL:.0%}. A higher "
            "target needs a bigger factor.\n"
            "- **Daily swing** is how much sales jump around (± "
            f"{hx.DAILY_SWING:.0f} here).\n"
            "- **√ days:** twice the waiting time does *not* need twice the stock. "
            "Over more days, busy and quiet days partly balance out. This square "
            "root is the reason MEIO can save stock.")
    with right:
        st.dataframe(pd.DataFrame({
            "Days to cover": [1, 4, 9, 16, 25],
            "Stock needed (× one day)": [1, 2, 3, 4, 5]}),
            hide_index=True, width="stretch")

    # 3 ------------------------------------------------------------------
    st.markdown("##### Step 3 · SEIO: every location protects itself")
    a1 = hx.option_a(1)
    st.markdown(
        "*Single-echelon* means each location plans on its own, looking only at its "
        "own delivery time and assuming its supplier always delivers on time.")
    st.markdown(
        f"| Location | Covers | Calculation | Safety stock |\n"
        f"|---|---|---|---|\n"
        f"| Central warehouse | its {hx.SUPPLIER_DAYS} days from the supplier | "
        f"{z:.2f} × {hx.DAILY_SWING:.0f} × √{hx.SUPPLIER_DAYS} | "
        f"**{a1.central_units:,.0f}** |\n"
        f"| Store | its {hx.STORE_DAYS} days from the central warehouse | "
        f"{z:.2f} × {hx.DAILY_SWING:.0f} × √{hx.STORE_DAYS} | "
        f"**{a1.per_store_units:,.0f}** |\n"
        f"| **Total** | | | **{a1.total_units:,.0f}** |")
    st.caption("Each number is correct on its own. Nobody asked whether the chain "
               "needs both buffers.")

    # 4 ------------------------------------------------------------------
    st.markdown("##### Step 4 · MEIO: who should cover the supplier's days?")
    b1 = hx.option_b(1)
    st.markdown(
        f"*Multi-echelon* plans the chain as a whole. The customer only cares about "
        f"the store. Someone has to cover the supplier's {hx.SUPPLIER_DAYS} days, but "
        f"it does not have to be the central warehouse. MEIO compares the options:")
    st.markdown(
        f"- **Option A**: the central warehouse covers the {hx.SUPPLIER_DAYS} days, "
        f"the store its {hx.STORE_DAYS}. This is exactly what SEIO did: "
        f"**{a1.total_units:,.0f} units**.\n"
        f"- **Option B**: the central warehouse holds nothing and passes goods "
        f"straight on. The store covers the whole chain, {hx.SUPPLIER_DAYS} + "
        f"{hx.STORE_DAYS} = {b1.store_days} days: {z:.2f} × {hx.DAILY_SWING:.0f} × "
        f"√{b1.store_days} = **{b1.total_units:,.0f} units**.")
    st.altair_chart(_plans_chart([a1, b1]), width="stretch")
    saved = a1.total_units - b1.total_units
    st.success(
        f"MEIO picks **option B**: {saved:,.0f} units less ({saved / a1.total_units:.0%}), "
        f"same {hx.SERVICE_LEVEL:.0%} for the customer.")
    st.markdown(
        f"**Why?** Because of the square root: one buffer over {b1.store_days} days "
        f"needs √{b1.store_days} = {math.sqrt(b1.store_days):.2f}, two buffers over "
        f"{hx.SUPPLIER_DAYS} and {hx.STORE_DAYS} days need √{hx.SUPPLIER_DAYS} + "
        f"√{hx.STORE_DAYS} = {math.sqrt(hx.SUPPLIER_DAYS) + math.sqrt(hx.STORE_DAYS):.2f}. "
        "**Splitting the protection into two buffers costs extra.**")

    # 5 ------------------------------------------------------------------
    st.markdown("##### Step 5 · More stores: sharing changes the answer")
    st.markdown(
        "With several stores, the central warehouse serves all of them. A busy day "
        "in one store is often a quiet day in another, so their swings partly "
        f"cancel out. With *n* stores the central warehouse sees a swing of "
        f"√n × {hx.DAILY_SWING:.0f}, not n × {hx.DAILY_SWING:.0f}. "
        "**One shared buffer protects several stores cheaply.**")
    n = st.slider("Number of stores", 1, 8, 4, key=STORES_KEY)
    a, b, best = hx.option_a(n), hx.option_b(n), hx.meio(n)
    pic, chart = st.columns([2, 3])
    with pic:
        st.graphviz_chart(_chain_dot(n), width="stretch")
    with chart:
        st.altair_chart(_stores_chart(n), width="stretch")
    sw = hx.DAILY_SWING
    terms = " + ".join([f"{sw:.0f}²"] * n) if n <= 4 else f"{n} × {sw:.0f}²"
    st.markdown(f"**The formulas, with {n} store{'s' if n > 1 else ''}:**")
    st.markdown(
        "1. **Swing the central warehouse sees.** Swings are not simply added up; "
        "their *squares* are, and then the square root is taken:")
    st.latex(r"\sigma_{central} = \sqrt{\sigma_A^2 + \sigma_B^2 + \dots}"
             r"\;=\;\sqrt{n}\times\sigma_{store}\quad\text{(identical stores)}")
    st.markdown(
        f"   = √({terms}) = √{n} × {sw:.0f} = **{hx.pooled_swing(n):.0f} units/day** "
        f"(instead of {n} × {sw:.0f} = {n * sw:.0f} if nothing cancelled).")
    st.markdown("2. **Safety stock at each place**, with the one rule from Step 2:")
    st.latex(r"SS = z \times \sigma \times \sqrt{\text{days to cover}}")
    st.markdown(
        f"| | Central warehouse | Each store | Total |\n|---|---|---|---|\n"
        f"| **Option A (= SEIO)** | {hx.z():.2f} × {hx.pooled_swing(n):.0f} × "
        f"√{hx.SUPPLIER_DAYS} = {a.central_units:,.0f} | {hx.z():.2f} × {sw:.0f} × "
        f"√{hx.STORE_DAYS} = {a.per_store_units:,.0f} | {a.central_units:,.0f} + {n} × "
        f"{a.per_store_units:,.0f} = **{a.total_units:,.0f}** |\n"
        f"| **Option B** | 0 | {hx.z():.2f} × {sw:.0f} × √{b.store_days} = "
        f"{b.per_store_units:,.0f} | {n} × {b.per_store_units:,.0f} = "
        f"**{b.total_units:,.0f}** |")
    st.caption("Only the central warehouse benefits from sharing: it is the one "
               "place that sees all stores' sales together. Each store still has "
               "its own full swing.")
    if best.central_days == 0:
        st.success(f"MEIO picks option B and saves {a.total_units - b.total_units:,.0f} "
                   "units against SEIO: splitting costs more than sharing saves.")
    else:
        st.success(
            f"MEIO picks option A, the same as SEIO: with {n} stores, sharing "
            "saves more than splitting costs. Here SEIO happens to be right.")
    st.caption(f"In this example the central buffer wins from "
               f"{hx.break_even_stores()} stores on.")

    # 6 ------------------------------------------------------------------
    st.markdown("##### Step 6 · The difference in a nutshell")
    st.markdown(
        "| | SEIO | MEIO |\n|---|---|---|\n"
        "| Question it asks | How much does *this* location need? | Where in the "
        "chain is protection cheapest? |\n"
        "| Looks at | one location, its own delivery time | the whole chain at once |\n"
        "| Assumes | its supplier always delivers on time | nothing; it plans the "
        "supplier's stock too |\n"
        "| Result | always buffers at every level | picks the cheapest placement |")
    st.markdown(
        "Two forces decide where the buffer belongs:\n"
        "1. **Splitting costs extra** (Step 4): two buffers in a row need more than "
        "one. Pushes stock *down* to the stores.\n"
        "2. **Sharing saves** (Step 5): one central buffer covers many stores whose "
        "swings partly cancel. Pulls stock *up* to the central warehouse.\n\n"
        "SEIO never weighs these against each other. MEIO does, and since SEIO's "
        "answer is one of the options MEIO compares, **MEIO is never worse**. "
        "Real networks add different storage costs at each level and unreliable "
        "deliveries, but the logic stays the same. Try it yourself in the other tab.")
