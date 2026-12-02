"""The first tab: one DC, a few stores, a handful of sliders.

UI only. Every number comes from `src/intro_example.py`, which is tested. This
tab is meant for someone who has never heard of MEIO: no objective choice, no
cost table. The customer promise (99% at the stores) is fixed; two internal
decisions are moved by hand.
"""

from __future__ import annotations

from dataclasses import replace

import altair as alt
import pandas as pd
import streamlit as st

from src import intro_example as ie

TEAL, RUST, INK_FAINT, GREY = "#0C6C6D", "#A95D18", "#6D7D84", "#B9C3C7"
LOCATION_COLOURS = {ie.DC: RUST, ie.STORES: TEAL}
PROMISE_KEY = "intro_promise"
DC_LEVEL_KEY = "intro_dc_service"


# The optimiser tries every promise at every DC service level; caching keeps
# a slider drag from recomputing what it has already seen.
@st.cache_data(show_spinner=False, max_entries=256)
def _best(net: ie.IntroNetwork) -> ie.Placement:
    return ie.optimise_both(net, "cost")


@st.cache_data(show_spinner=False, max_entries=256)
def _habit(net: ie.IntroNetwork) -> ie.Placement:
    return ie.everyone_at_store_level(net, "cost")


@st.cache_data(show_spinner=False, max_entries=256)
def _service_curve(net: ie.IntroNetwork, promise: int) -> pd.DataFrame:
    return ie.service_curve(net, promise)


def _pct(level: float) -> str:
    return f"{level:.1%}" if round(level * 1000) % 10 else f"{level:.0%}"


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
    with c:
        unlock = st.toggle(
            "Change the customer service level", value=False, key="intro_unlock",
            help="By default the stores promise customers 99%, and nothing in "
                 "this tab is allowed to lower it. Unlock to see what a "
                 "different promise costs.")
        if unlock:
            store_service = st.slider(
                "Service level at the stores", 0.90, 0.995,
                ie.STORE_SERVICE_LEVEL, 0.005, format="%.3f",
                key="intro_store_service",
                help="Probability that a store does not run out while it waits "
                     "for replenishment.")
        else:
            store_service = ie.STORE_SERVICE_LEVEL
            st.markdown(f"**Stores serve customers at {_pct(store_service)}** "
                        f"— fixed. Every setting below keeps this promise.")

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
        store_service_level=store_service, dc_holding_cost=dc_cost,
        store_holding_cost=store_cost)


def _jump_to(promise: int, level: float) -> None:
    st.session_state[PROMISE_KEY] = promise
    st.session_state[DC_LEVEL_KEY] = level


def _network_chart(net: ie.IntroNetwork, p: ie.Placement):
    """Supplier -> DC -> stores. Circle area is proportional to safety stock,
    on a scale that stays fixed while the settings move, so the stock is seen
    to travel rather than to rescale."""
    n = net.n_stores
    mid = (n - 1) / 2
    reliable = replace(net, dc_service_level=0.995)
    lean = replace(net, dc_service_level=0.5)
    biggest = max(ie.central(reliable).dc_units, ie.at_the_stores(net).per_store_units,
                  ie.central(lean).per_store_units, 1.0)

    nodes = [{"kind": "node", "x": 0.0, "y": mid, "units": 0.0, "colour": "Supplier",
              "headline": "Supplier", "detail": "always delivers"}]
    if p.dc_days == 0:
        dc_detail = "pass-through, no buffer"
    elif p.dc_units < 0.5:
        dc_detail = f"no safety stock: on time {_pct(p.dc_service_level)}"
    else:
        dc_detail = f"covers {p.dc_days} d, on time {_pct(p.dc_service_level)}"
    nodes.append({
        "kind": "node", "x": 1.0, "y": mid, "units": p.dc_units, "colour": ie.DC,
        "headline": f"DC: {p.dc_units:,.0f} units", "detail": dc_detail})
    store_detail = f"covers {p.store_days} d"
    if p.store_extra_units > 0.02 * max(p.store_units, 1.0):
        store_detail += " + the DC's late days"
    for i in range(n):
        nodes.append({
            "kind": "node", "x": 2.0, "y": float(i), "units": p.per_store_units,
            "colour": ie.STORES,
            "headline": f"Store {chr(65 + i)}: {p.per_store_units:,.0f} units",
            "detail": store_detail if i == n - 1 else ""})

    edges = [{"kind": "edge", "x": 0.0, "y": mid, "x2": 1.0, "y2": mid,
              "mx": 0.5, "my": mid, "label": f"{net.supplier_lead_time} d lead time"}]
    for i in range(n):
        edges.append({"kind": "edge", "x": 1.0, "y": mid, "x2": 2.0, "y2": float(i),
                      "mx": 1.5, "my": (mid + i) / 2, "label": ""})
    label = f"promise {p.dc_promise} d + {net.store_lead_time} d delivery"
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


def _stacked_chart(frame: pd.DataFrame, field: str, title: str, chosen_x: float,
                   best_x: float | None, best_y: float | None, x_axis: alt.Axis,
                   domain: tuple[float, float], tooltip_title: str, tooltip_format: str):
    """Stacked DC/stores safety stock along one decision, with the current
    setting as a dashed line and the cheapest point as a diamond."""
    marks = [{"kind": "chosen", field: chosen_x}]
    if best_x is not None:
        marks.append({"kind": "best", field: best_x, "total_units": best_y,
                      "label": "cheapest"})
    data = pd.concat([frame.assign(kind="area"), pd.DataFrame(marks)], ignore_index=True)
    base = alt.Chart(data)
    x = alt.X(f"{field}:Q", title=title, axis=x_axis,
              scale=alt.Scale(domain=list(domain), nice=False))

    area = base.transform_filter(alt.datum.kind == "area").mark_area(opacity=0.85).encode(
        x=x,
        y=alt.Y("units:Q", stack="zero", title="Safety stock (units)"),
        color=alt.Color("location:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=list(LOCATION_COLOURS),
                                        range=list(LOCATION_COLOURS.values()))),
        order=alt.Order("location:N"),
        tooltip=[alt.Tooltip(f"{field}:Q", title=tooltip_title, format=tooltip_format),
                 alt.Tooltip("location:N", title="Location"),
                 alt.Tooltip("units:Q", title="Units", format=",.0f"),
                 alt.Tooltip("total_units:Q", title="Total", format=",.0f")])
    layers = area + base.transform_filter(alt.datum.kind == "chosen").mark_rule(
        color="black", strokeDash=[4, 3], strokeWidth=1.5).encode(x=x)
    if best_x is not None:
        lo, hi = domain
        align = "left" if best_x - lo < (hi - lo) / 2 else "right"
        best = base.transform_filter(alt.datum.kind == "best")
        layers += best.mark_point(shape="diamond", size=160, filled=True,
                                  color="black").encode(x=x, y="total_units:Q")
        layers += best.mark_text(dy=-14, dx=6 if align == "left" else -6,
                                 fontSize=11, fontWeight="bold", align=align).encode(x=x, y="total_units:Q",
                                                     text="label:N")
    return layers.properties(height=260)


def _promise_chart(net: ie.IntroNetwork, chosen: ie.Placement):
    best = ie.optimise(net, "cost")
    return _stacked_chart(
        ie.curve(net), "dc_promise", "Days the DC promises its stores",
        chosen.dc_promise, best.dc_promise, best.total_units,
        alt.Axis(tickMinStep=1, format="d"), (0, net.supplier_lead_time),
        "DC promise (days)", "d")


def _service_chart(net: ie.IntroNetwork, chosen: ie.Placement):
    frame = _service_curve(net, chosen.dc_promise)
    if chosen.dc_days == 0:
        best_x = best_y = None   # a pass-through DC holds nothing to be reliable with
    else:
        cheapest = frame.loc[frame["holding_cost"].idxmin()]
        best_x, best_y = float(cheapest["dc_service_level"]), float(cheapest["total_units"])
    return _stacked_chart(
        frame, "dc_service_level", "DC service level (stores stay at "
        f"{_pct(net.store_service_level)})", chosen.dc_service_level, best_x, best_y,
        alt.Axis(format="%"), (0.5, 1.0), "DC service level", ".1%")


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


def _verdict(net: ie.IntroNetwork, best: ie.Placement, habit: ie.Placement) -> str:
    customer = _pct(net.store_service_level)
    saving = habit.holding_cost - best.holding_cost
    share = saving / habit.holding_cost if habit.holding_cost > 0 else 0.0
    habit_text = (f"**Every location at {customer}:** the best you can do is "
                  f"*{ie.strategy_name(net, habit)}*, "
                  f"{habit.total_units:,.0f} units.")
    if saving < 0.005 * max(habit.holding_cost, 1.0):
        return (habit_text + " Planning DC and stores together finds nothing "
                "cheaper here.")
    if best.dc_days == 0:
        how = f"*{ie.strategy_name(net, best)}*"
    else:
        how = (f"*{ie.strategy_name(net, best)}* with the DC on time "
               f"{_pct(best.dc_service_level)} of the time")
    return (habit_text + f" **Planned together:** {how}, "
            f"{best.total_units:,.0f} units — **{share:.0%} less holding cost**, "
            f"and customers still find the shelf full {customer} of the time.")


def render() -> None:
    st.markdown("#### The idea in two minutes: one DC, a few stores")
    st.markdown(
        "Customers buy in stores and expect the shelf to be full: here **99% of "
        "the time, and that promise is fixed**. Demand swings from day to day "
        "and the supplier needs time to deliver, so some safety stock is "
        "unavoidable. **The question MEIO answers is where it should sit** — "
        "centrally at the DC or in every store — and how reliable the DC has to "
        "be. *Multi-echelon* simply means planning the DC and the stores "
        "together instead of each on its own.")
    st.caption(
        "Synthetic numbers. This tab has its own sliders; the sidebar drives the "
        "NordBev tabs only.")

    net = _controls()
    st.session_state.setdefault(PROMISE_KEY, 0)
    st.session_state.setdefault(DC_LEVEL_KEY, ie.STORE_SERVICE_LEVEL)
    if st.session_state[PROMISE_KEY] > net.supplier_lead_time:
        st.session_state[PROMISE_KEY] = net.supplier_lead_time
    best, habit = _best(net), _habit(net)

    st.markdown("##### 2 · Move the buffer yourself")
    st.markdown(
        "Two internal decisions; the customer sees neither. **How many days "
        "does the DC promise its stores?** *0 days* means the DC delivers from "
        "stock and holds the buffer for everyone; at the far right it is a pure "
        "pass-through. **How often does the DC keep that promise?** When the DC "
        "is late, the stores wait, so they need a little more stock to keep "
        "their 99%.")
    left, middle, right = st.columns([5, 5, 3])
    with left:
        promise = st.slider("DC promises the stores (days)", 0, net.supplier_lead_time,
                            key=PROMISE_KEY)
    with middle:
        dc_level = st.select_slider(
            "DC service level (on time to the stores)", options=ie.DC_SERVICE_GRID,
            format_func=_pct, key=DC_LEVEL_KEY,
            help="How often the DC can ship a store order on the promised day. "
                 "50% means no safety stock at the DC at all. Lowering it never "
                 "lowers what customers see: the stores make up the difference.")
    with right:
        st.write("")
        st.button("Show the cheapest setup", on_click=_jump_to,
                  args=(best.dc_promise, best.dc_service_level), key="intro_jump",
                  width="stretch")
    net = replace(net, dc_service_level=dc_level)
    chosen = ie.evaluate(net, promise)

    pic, numbers = st.columns([3, 1])
    with pic:
        st.altair_chart(_network_chart(net, chosen), width="stretch")
    with numbers:
        st.metric("Safety stock in the network", f"{chosen.total_units:,.0f} units",
                  help="DC plus all stores.")
        st.metric("Customers find the shelf full", _pct(net.store_service_level),
                  help="Held fixed: the stores size their buffer for it, whatever "
                       "the DC does.")
        extra = chosen.holding_cost - best.holding_cost
        if extra > 0.5:
            st.metric("Holding cost per year", f"€{chosen.holding_cost:,.0f}",
                      delta=f"+€{extra:,.0f} vs cheapest", delta_color="inverse")
        else:
            st.metric("Holding cost per year", f"€{chosen.holding_cost:,.0f}")
            st.caption("✓ This is the cheapest setup.")

    if chosen.dc_days > 0 and chosen.dc_service_level < 0.9:
        st.warning(
            f"**The internal price:** the DC misses its promise in about "
            f"{1 - chosen.dc_service_level:.0%} of replenishment cycles. The stores "
            f"hold {chosen.store_extra_units:,.0f} extra units between them so "
            f"customers never notice, but planners and the DC see the late "
            f"deliveries every week. Agree on this internal target before taking "
            f"the stock out.")

    st.markdown("##### 3 · Every possible setting at once")
    promise_col, service_col = st.columns(2)
    with promise_col:
        st.markdown(f"**Each promise, DC on time {_pct(net.dc_service_level)}**")
        st.altair_chart(_promise_chart(net, chosen), width="stretch")
    with service_col:
        st.markdown(f"**Each DC service level, promise {chosen.dc_promise} d**")
        st.altair_chart(_service_chart(net, chosen), width="stretch")
        if chosen.dc_days == 0:
            st.caption("At this promise the DC is a pass-through, so its service "
                       "level changes nothing. Shorten the promise to see the trade.")
    st.caption(
        "Stacked: the DC's buffer and the stores' buffers. Dashed line: your "
        "setting. Diamond: cheapest along that line. On the right, lowering the "
        "DC's service level usually shrinks the DC's buffer much faster than it "
        f"grows the stores' — with both at {_pct(net.store_service_level)}, the "
        "customer is protected twice.")

    st.info(_verdict(net, best, habit))

    pool_chart, pool_text = st.columns([3, 2])
    with pool_chart:
        st.markdown("**Why central stock can be smaller: pooling**")
        st.altair_chart(_pooling_chart(net), width="stretch")
    with pool_text:
        st.write("")
        st.markdown(
            f"When one store has a bad day, another often has a good one. The DC "
            f"only sees the sum, and **{net.pooling_reduction:.0%}** of the swing "
            f"cancels out. Push *How much do the stores move together?* to 1 and "
            f"the effect disappears.")

    with st.expander("What to take away"):
        st.markdown(
            "- **Fix the customer promise first, then optimise everything behind "
            "it.** Nothing here lowers what customers see; only where the buffer "
            "sits and how reliable the DC is change.\n"
            "- **Every location at 99% is a double buffer.** The stores already "
            "protect the customer. A DC that is sometimes late costs them a little "
            "extra stock and saves the DC a lot.\n"
            "- **Pooling** (many independent stores) favours a central buffer. "
            "**Splitting** a buffer across two levels costs extra, because safety "
            "stock grows with the square root of the days it covers.\n"
            "- **A leaner DC is not free.** It is late more often. Customers do "
            "not notice, but planners do, so that internal target has to be "
            "agreed, not discovered.\n"
            "- Real networks have more levels, thousands of items and different "
            "costs at each site. The next tab adds a plant and a choice of "
            "objective (inventory, cost or cash); the NordBev tabs run the same "
            "logic on a full synthetic company.")

    with st.expander("For the curious: the model"):
        st.markdown(
            f"- **DC:** covers *{net.supplier_lead_time} − promise* days with the "
            f"pooled σ = {net.daily_std:.0f} × √({net.n_stores} + "
            f"{net.n_stores}·{net.n_stores - 1}·{net.correlation:.1f}) = "
            f"{net.pooled_std:,.1f} units/day. Safety stock = z<sub>DC</sub> × σ × "
            f"√days, with z<sub>DC</sub> = {net.dc_z:.2f} at "
            f"{_pct(net.dc_service_level)}.\n"
            "- **When the DC runs short**, each store waits for its share of the "
            "shortfall.\n"
            f"- **Each store** covers *promise + {net.store_lead_time}* days of its "
            f"own demand (σ = {net.daily_std:.0f} units/day) **plus** its share of "
            f"the DC's shortfall, and sizes its buffer so that this total stays "
            f"covered {_pct(net.store_service_level)} of the time. The shortfall is "
            "lopsided (usually zero, occasionally large), so the buffer comes from "
            "its exact distribution rather than a bell curve. A day-by-day "
            "simulation in the tests confirms that the stores really hit their "
            "target.\n\n"
            "Simplified on purpose: normal demand, fixed lead times, identical "
            "stores, safety stock only (cycle stock from order sizes does not "
            "depend on where the buffer sits).",
            unsafe_allow_html=True)
