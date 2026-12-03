"""The first tab: one DC, a few stores, a handful of sliders.

UI only. Every number comes from `src/intro_example.py`, which is tested. This
tab is meant for someone who has never heard of MEIO: no objective choice, no
cost table, one decision to move by hand.
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src import intro_example as ie

TEAL, RUST, INK_FAINT, GREY = "#0C6C6D", "#A95D18", "#6D7D84", "#B9C3C7"
LOCATION_COLOURS = {ie.DC: RUST, ie.STORES: TEAL}
PROMISE_KEY = "intro_promise"


def _controls() -> ie.IntroNetwork:
    d = ie.IntroNetwork()
    st.markdown("##### 1 · Describe the network")
    a, b, c = st.columns(3)
    n_stores = a.slider(
        "Number of stores", 1, 8, d.n_stores, key="intro_n",
        help="All stores are identical and are supplied by the same DC.")
    std = b.slider(
        "Demand swing per store (units/day)", 0, 80, int(d.daily_std), 5,
        key="intro_std",
        help=f"Standard deviation of daily sales. Every store sells "
             f"{d.daily_mean:.0f} units on an average day; only the swing "
             f"needs safety stock.")
    corr = c.slider(
        "How much do the stores move together?", 0.0, 1.0, d.correlation, 0.1,
        key="intro_corr",
        help="0 = independent (a bad day in one store says nothing about the "
             "others). 1 = identical swings, e.g. all stores react to the same "
             "weather or promotion. Pooling only works on what does not move "
             "together.")

    a, b, c = st.columns(3)
    supplier_lt = a.slider(
        "Lead time supplier → DC (days)", 1, 30, d.supplier_lead_time,
        key="intro_supplier_lt",
        help="Days between the DC ordering and the goods arriving.")
    store_lt = b.slider(
        "Delivery DC → store (days)", 0, 7, d.store_lead_time,
        key="intro_store_lt",
        help="Transport time from the DC to every store.")
    service = c.slider(
        "Service level", 0.80, 0.995, d.service_level, 0.005, format="%.3f",
        key="intro_service",
        help="Probability that a location does not run out while it waits for "
             "replenishment. The same everywhere: the model never buys stock "
             "by serving anybody worse.")

    with st.expander("Holding cost per unit and year (optional)"):
        a, b = st.columns(2)
        dc_cost = a.slider("At the DC (€)", 0.5, 10.0, d.dc_holding_cost, 0.5,
                           key="intro_dc_cost",
                           help="Capital tied up plus space and handling.")
        store_cost = b.slider("At a store (€)", 0.5, 10.0, d.store_holding_cost, 0.5,
                              key="intro_store_cost",
                              help="Often higher: shelf and back-room space is scarce.")
        st.caption("Equal by default, so units and euros tell the same story. "
                   "Make the store dearer and watch the cheapest point move.")

    return ie.IntroNetwork(
        n_stores=n_stores, daily_std=float(std), correlation=corr,
        supplier_lead_time=supplier_lt, store_lead_time=store_lt,
        service_level=service, dc_holding_cost=dc_cost,
        store_holding_cost=store_cost)


def _jump_to(promise: int) -> None:
    st.session_state[PROMISE_KEY] = promise


def _network_chart(net: ie.IntroNetwork, p: ie.Placement):
    """Supplier -> DC -> stores. Circle area is proportional to safety stock,
    on a scale that stays fixed while the promise moves, so the stock is seen
    to travel rather than to rescale."""
    n = net.n_stores
    mid = (n - 1) / 2
    biggest = max(ie.central(net).dc_units, ie.at_the_stores(net).per_store_units, 1.0)

    nodes = [{"kind": "node", "x": 0.0, "y": mid, "units": 0.0, "colour": "Supplier",
              "headline": "Supplier", "detail": "always delivers"}]
    nodes.append({
        "kind": "node", "x": 1.0, "y": mid, "units": p.dc_units, "colour": ie.DC,
        "headline": f"DC: {p.dc_units:,.0f} units",
        "detail": (f"covers {p.dc_days} d for all stores" if p.dc_days
                   else "pass-through, no buffer")})
    for i in range(n):
        nodes.append({
            "kind": "node", "x": 2.0, "y": float(i), "units": p.per_store_units,
            "colour": ie.STORES,
            "headline": f"Store {chr(65 + i)}: {p.per_store_units:,.0f} units",
            "detail": f"covers {p.store_days} d" if i == n - 1 else ""})

    edges = [{"kind": "edge", "x": 0.0, "y": mid, "x2": 1.0, "y2": mid,
              "mx": 0.5, "my": mid, "label": f"{net.supplier_lead_time} d lead time"}]
    for i in range(n):
        edges.append({"kind": "edge", "x": 1.0, "y": mid, "x2": 2.0, "y2": float(i),
                      "mx": 1.5, "my": (mid + i) / 2, "label": ""})
    label = (f"promise {p.dc_promise} d + {net.store_lead_time} d delivery")
    edges.append({"kind": "edge_label", "mx": 1.5, "my": -0.75, "label": label})

    data = pd.DataFrame(edges + nodes)
    base = alt.Chart(data)
    xs = alt.Scale(domain=[-0.3, 2.75])
    ys = alt.Scale(domain=[max(n - 0.4, mid + 1.2), -1.1])
    x, y = alt.X("x:Q", axis=None, scale=xs), alt.Y("y:Q", axis=None, scale=ys)

    lines = base.transform_filter(alt.datum.kind == "edge").mark_rule(
        color=INK_FAINT, strokeWidth=1.5).encode(x=x, y=y, x2="x2:Q", y2="y2:Q")
    edge_text = base.transform_filter(
        (alt.datum.kind == "edge") | (alt.datum.kind == "edge_label")).mark_text(
        color=INK_FAINT, fontSize=12, dy=-10).encode(
        x=alt.X("mx:Q", axis=None, scale=xs), y=alt.Y("my:Q", axis=None, scale=ys),
        text="label:N")
    node_rows = base.transform_filter(alt.datum.kind == "node")
    halo = node_rows.mark_circle(color="white", stroke=INK_FAINT, strokeDash=[3, 3],
                                 size=240, opacity=1).encode(x=x, y=y)
    dots = node_rows.mark_circle(opacity=1).encode(
        x=x, y=y,
        size=alt.Size("units:Q", scale=alt.Scale(domain=[0, biggest], range=[0, 3200]),
                      legend=None),
        color=alt.Color("colour:N", legend=None, scale=alt.Scale(
            domain=["Supplier", ie.DC, ie.STORES], range=[GREY, RUST, TEAL])),
        tooltip=[alt.Tooltip("headline:N", title=""),
                 alt.Tooltip("units:Q", title="Safety stock (units)", format=",.0f")])
    # Stores are labelled to their right; supplier and DC underneath, where
    # no edge runs.
    is_store = alt.datum.colour == ie.STORES
    stores_only = node_rows.transform_filter(is_store)
    upstream = node_rows.transform_filter(~is_store)
    labels = (
        stores_only.mark_text(fontSize=12, fontWeight="bold", align="left", dx=36)
        .encode(x=x, y=y, text="headline:N")
        + stores_only.mark_text(fontSize=11, color=INK_FAINT, align="left", dx=36, dy=15)
        .encode(x=x, y=y, text="detail:N")
        + upstream.mark_text(fontSize=12, fontWeight="bold", dy=46)
        .encode(x=x, y=y, text="headline:N")
        + upstream.mark_text(fontSize=11, color=INK_FAINT, dy=61)
        .encode(x=x, y=y, text="detail:N"))

    return (lines + edge_text + halo + dots + labels).properties(
        height=max(260, 62 * n + 90)).configure_view(stroke=None)


def _curve_chart(net: ie.IntroNetwork, chosen: ie.Placement, best: ie.Placement):
    frame = ie.curve(net).assign(kind="area")
    marks = pd.DataFrame([
        {"kind": "chosen", "dc_promise": chosen.dc_promise,
         "total_units": chosen.total_units, "label": "your setting"},
        {"kind": "best", "dc_promise": best.dc_promise,
         "total_units": best.total_units, "label": "cheapest"},
    ])
    data = pd.concat([frame, marks], ignore_index=True)
    base = alt.Chart(data)
    x = alt.X("dc_promise:Q", title="Days the DC promises its stores",
              scale=alt.Scale(domain=[0, net.supplier_lead_time], nice=False),
              axis=alt.Axis(tickMinStep=1, format="d"))

    area = base.transform_filter(alt.datum.kind == "area").mark_area(opacity=0.85).encode(
        x=x,
        y=alt.Y("units:Q", stack="zero", title="Safety stock (units)"),
        color=alt.Color("location:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=list(LOCATION_COLOURS),
                                        range=list(LOCATION_COLOURS.values()))),
        order=alt.Order("location:N"),
        tooltip=[alt.Tooltip("dc_promise:Q", title="DC promise (days)"),
                 alt.Tooltip("location:N", title="Location"),
                 alt.Tooltip("units:Q", title="Units", format=",.0f"),
                 alt.Tooltip("total_units:Q", title="Total", format=",.0f")])
    rule = base.transform_filter(alt.datum.kind == "chosen").mark_rule(
        color="black", strokeDash=[4, 3], strokeWidth=1.5).encode(x=x)
    star = base.transform_filter(alt.datum.kind == "best").mark_point(
        shape="diamond", size=160, filled=True, color="black").encode(
        x=x, y="total_units:Q")
    star_text = base.transform_filter(alt.datum.kind == "best").mark_text(
        dy=-14, fontSize=11, fontWeight="bold",
        align="left" if best.dc_promise == 0 else "right").encode(x=x, y="total_units:Q",
                                                         text="label:N")
    return (area + rule + star + star_text).properties(height=280)


def _pooling_chart(net: ie.IntroNetwork):
    frame = pd.DataFrame([
        {"what": f"{net.n_stores} stores' swings added up", "std": net.summed_std,
         "colour": ie.STORES},
        {"what": "Swing of the combined demand at the DC", "std": net.pooled_std,
         "colour": ie.DC},
    ])
    return alt.Chart(frame).mark_bar(height={"band": 0.6}).encode(
        y=alt.Y("what:N", title=None, sort=list(frame["what"]),
                axis=alt.Axis(labelLimit=260)),
        x=alt.X("std:Q", title="Daily swing (units)"),
        color=alt.Color("colour:N", legend=None, scale=alt.Scale(
            domain=list(LOCATION_COLOURS), range=list(LOCATION_COLOURS.values()))),
        tooltip=[alt.Tooltip("what:N", title=""),
                 alt.Tooltip("std:Q", title="Units/day", format=",.0f")],
    ).properties(height=alt.Step(44))


def _verdict(net: ie.IntroNetwork) -> str:
    centre, local = ie.central(net), ie.at_the_stores(net)
    best = ie.optimise(net, "cost")
    other = local if best.dc_promise == 0 else centre
    saving = other.holding_cost - best.holding_cost
    share = saving / other.holding_cost if other.holding_cost > 0 else 0.0
    if saving < 1e-6:
        return ("With these numbers both ends cost the same. Change one slider "
                "and one of them pulls ahead.")
    if best.dc_promise == 0:
        why = (f"pooling across {net.n_stores} stores cancels "
               f"{net.pooling_reduction:.0%} of the swing, which outweighs the cost "
               f"of splitting the buffer in two")
    else:
        why = ("too little cancels out at the DC "
               f"({net.pooling_reduction:.0%} of the swing), so splitting the buffer "
               "into two pieces costs more than pooling saves")
    return (f"**Cheapest here: {ie.strategy_name(net, best)}** — "
            f"{share:.0%} less holding cost than the opposite end, because {why}.")


def render() -> None:
    st.markdown("#### The idea in two minutes: one DC, a few stores")
    st.markdown(
        "Customers buy in stores and expect the shelf to be full. Demand swings "
        "from day to day, and the supplier needs time to deliver, so **some "
        "safety stock is unavoidable. The question MEIO answers is where it "
        "should sit**: once, centrally at the DC, or close to the customer in "
        "every store? *Multi-echelon* simply means planning the DC and the "
        "stores together instead of each on its own.")
    st.caption(
        "Synthetic numbers. This tab has its own sliders; the sidebar drives the "
        "NordBev tabs only.")

    net = _controls()
    best = ie.optimise(net, "cost")
    st.session_state.setdefault(PROMISE_KEY, 0)
    if st.session_state[PROMISE_KEY] > net.supplier_lead_time:
        st.session_state[PROMISE_KEY] = net.supplier_lead_time

    st.markdown("##### 2 · Move the buffer yourself")
    st.markdown(
        "The one decision: **how many days does the DC promise its stores?** "
        "*0 days* means the DC always delivers from stock, so it holds the buffer "
        "for everyone. The longer the promise, the more each store has to cover "
        "itself — at the far right the DC is a pure pass-through.")
    left, right = st.columns([3, 1])
    with left:
        promise = st.slider("DC promises the stores (days)", 0, net.supplier_lead_time,
                            key=PROMISE_KEY)
    with right:
        st.write("")
        st.button("Show the cheapest placement", on_click=_jump_to,
                  args=(best.dc_promise,), key="intro_jump", width="stretch")
    chosen = ie.evaluate(net, promise)

    pic, numbers = st.columns([3, 1])
    with pic:
        st.altair_chart(_network_chart(net, chosen), width="stretch")
    with numbers:
        st.metric("Safety stock in the network", f"{chosen.total_units:,.0f} units",
                  help="DC plus all stores.")
        st.metric("Days of demand it covers", f"{chosen.days_of_cover:.1f} days")
        extra = chosen.holding_cost - best.holding_cost
        if extra > 0.5:
            st.metric("Holding cost per year", f"€{chosen.holding_cost:,.0f}",
                      delta=f"+€{extra:,.0f} vs cheapest", delta_color="inverse")
        else:
            st.metric("Holding cost per year", f"€{chosen.holding_cost:,.0f}")
            st.caption("✓ This is the cheapest placement.")

    st.markdown("##### 3 · Every possible promise at once")
    curve_col, pool_col = st.columns([3, 2])
    with curve_col:
        st.altair_chart(_curve_chart(net, chosen, best), width="stretch")
        st.caption(
            "Stacked: the DC's buffer and the stores' buffers for each promise. "
            "Dashed line: your setting. Diamond: cheapest by holding cost. The "
            "cheapest point always sits at one of the two ends — splitting the "
            "buffer halfway combines the drawbacks of both.")
    with pool_col:
        st.markdown("**Why central stock can be smaller: pooling**")
        st.altair_chart(_pooling_chart(net), width="stretch")
        st.markdown(
            f"When one store has a bad day, another often has a good one. The DC "
            f"only sees the sum, and **{net.pooling_reduction:.0%}** of the swing "
            f"cancels out. Push *How much do the stores move together?* to 1 and "
            f"the effect disappears.")

    st.info(_verdict(net))

    with st.expander("What to take away"):
        st.markdown(
            "- **The same service needs different amounts of stock depending on "
            "where it sits.** Nothing here lowers service; only the location of "
            "the buffer changes.\n"
            "- **Pooling** (many independent stores) favours a central buffer. "
            "**Splitting** a buffer across two levels costs extra, because safety "
            "stock grows with the square root of the days it covers.\n"
            "- **The answer flips with the numbers.** Try 2 stores, a short "
            "supplier lead time or stores that move together. A rule of thumb "
            "cannot see that; a calculation over the whole network can.\n"
            "- Real networks have more levels, thousands of items and different "
            "costs at each site. The next tab adds a plant and a choice of "
            "objective (inventory, cost or cash); the NordBev tabs run the same "
            "logic on a full synthetic company.")

    with st.expander("For the curious: the formula"):
        st.markdown(
            f"Safety stock = **z × σ × √(days to cover)**, with z = "
            f"{net.z:.2f} at {net.service_level:.1%} service.\n\n"
            f"- DC: covers *{net.supplier_lead_time} − promise* days with the "
            f"pooled σ = {net.daily_std:.0f} × √({net.n_stores} + "
            f"{net.n_stores}·{net.n_stores - 1}·{net.correlation:.1f}) = "
            f"{net.pooled_std:,.1f} units/day.\n"
            f"- Each store: covers *promise + {net.store_lead_time}* days with its "
            f"own σ = {net.daily_std:.0f} units/day.\n\n"
            "Simplified on purpose: normal demand, fixed lead times, identical "
            "stores, safety stock only (cycle stock from order sizes is not "
            "affected by where the buffer sits).")
