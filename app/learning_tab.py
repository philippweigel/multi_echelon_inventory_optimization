"""The second tab: a five-node network to learn the method on.

UI only. Every number comes from `src/learning_example.py`, which is tested.
The NordBev tabs are driven by the sidebar; this tab has its own controls so
that the two never get mixed up.
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src import learning_example as le

TEAL, RUST, SAND, INK_FAINT = "#0C6C6D", "#A95D18", "#C08A3E", "#6D7D84"
ECHELON_COLOURS = {"Plant": SAND, "DC": RUST, "Store": TEAL}

PARAMETER_GLOSSARY = """
| Parameter | What it means | Which way it pushes the answer |
|---|---|---|
| **Lead time** (per stage) | Days a stage needs to get replenished once it orders: production at the plant, transport to the DC and to the stores. | Long lead times need a buffer *somewhere*. The question is only where — the model moves it, it cannot make it disappear. |
| **Demand mean / std. dev.** (per store) | Average daily sales and how much they swing day to day. Only the swing drives safety stock; the mean drives days of cover. | More variability → more stock everywhere. Variability that does **not** line up across stores is cheaper to buffer centrally (pooling). |
| **Service level** | Probability that a stage does not run out during its replenishment time. The same at every stage: the model never makes the network less reliable to save stock. | Higher → more stock at every holding point, roughly in proportion to the z-value (95% → 1.64, 98% → 2.05, 99.5% → 2.58). |
| **Unit value** (per stage) | What one unit is worth at that location — production cost at the plant, plus freight and duty at the DC, plus last-mile handling at the store. | Rising value downstream makes stock **upstream** cheaper in cash terms. |
| **Storage cost** (per stage) | Physical cost of holding one unit for a year: space, handling, insurance, write-offs. | An expensive location (a rented 3PL DC) gets avoided when cost is the objective. |
| **Cost of capital** | Annual return the money tied up in stock would otherwise earn (WACC or the interest rate on the credit line). | Turns capital into a yearly cost. The higher it is, the more *total cost* behaves like *cash*. |
| **Promise / service time S** (decided by the model) | Days a stage promises to the stage below it. S = 0 means "always from stock"; a longer S means "I will deliver later, you buffer the difference". | This is the decision variable. Choosing S at the plant and at the DC *is* choosing where the safety stock sits. |
"""

OBJECTIVE_EXPLAINER = {
    "inventory": (
        "**Minimise inventory** counts every unit the same, wherever it sits. "
        "It favours the place where pooling is strongest and the network is "
        "covered in one go — typically one central buffer. Typical for: "
        "warehouse space is the bottleneck, or a KPI in units or days of cover."),
    "cost": (
        "**Minimise total cost** charges each unit what it costs to keep for a "
        "year: cost of capital on its value **plus** storage and handling at that "
        "location. It avoids expensive locations even if that means holding more "
        "units. Typical for: a P&L view, logistics costs that differ by site."),
    "cash": (
        "**Prioritise cash** counts the euros tied up — units times the value at "
        "that location — and ignores storage cost. It pushes stock to where the "
        "product is cheapest, usually upstream before freight and duty are added. "
        "Typical for: working-capital targets, a tight credit line, year-end."),
}


def _number(container, label, value, lo, hi, step, key, help_text, fmt=None):
    kwargs = {"format": fmt} if fmt else {}
    return container.number_input(label, min_value=lo, max_value=hi, value=value,
                                  step=step, key=f"learn_{key}", help=help_text,
                                  **kwargs)


def _controls() -> tuple[le.ToyNetwork, str]:
    default = le.ToyNetwork()

    objective = st.radio(
        "What should the network optimise for?",
        list(le.OBJECTIVES), format_func=le.OBJECTIVES.get, horizontal=True,
        key="learn_objective",
        help="The optimiser is the same in all three cases. Only the price it "
             "puts on one unit of stock at each location changes.")

    with st.expander("Parameters — synthetic defaults, change anything", expanded=False):
        lt, dem, val, glob = st.columns(4)

        lt.markdown("**Lead times (days)**")
        plant_lt = _number(lt, "Plant: production", default.plant_lead_time, 1, 60, 1,
                           "plant_lt", "Production lead time incl. quality release.")
        dc_lt = _number(lt, "Plant → DC: transport", default.dc_lead_time, 1, 30, 1,
                        "dc_lt", "Transport time from the plant to the DC.")
        store_lt = _number(lt, "DC → stores: delivery", default.store_lead_time, 1, 14, 1,
                           "store_lt", "Delivery time from the DC to every store.")

        dem.markdown("**Daily demand per store (units)**")
        stores = []
        for i, s in enumerate(default.stores):
            mean = _number(dem, f"{s.name}: mean", s.daily_mean, 0.0, 500.0, 1.0,
                           f"mean_{i}", "Average units sold per day.", "%.0f")
            std = _number(dem, f"{s.name}: std. dev.", s.daily_std, 0.0, 200.0, 1.0,
                          f"std_{i}", "Day-to-day standard deviation of sales.", "%.0f")
            stores.append(le.Store(s.name, mean, std))

        val.markdown("**Value and storage per unit (€)**")
        pv = _number(val, "Unit value at plant", default.plant_unit_value, 0.0, 1000.0,
                     1.0, "pv", "Production cost.", "%.0f")
        dv = _number(val, "Unit value at DC", default.dc_unit_value, 0.0, 1000.0, 1.0,
                     "dv", "Production cost plus freight and duty.", "%.0f")
        sv = _number(val, "Unit value at store", default.store_unit_value, 0.0, 1000.0,
                     1.0, "sv", "Plus last-mile delivery and handling.", "%.0f")
        ps = _number(val, "Storage at plant (€/unit/yr)", default.plant_storage_cost,
                     0.0, 100.0, 0.5, "ps", "Own warehouse, cheap.", "%.1f")
        ds = _number(val, "Storage at DC (€/unit/yr)", default.dc_storage_cost,
                     0.0, 100.0, 0.5, "ds", "Rented space at a logistics provider (3PL), expensive.", "%.1f")
        ss = _number(val, "Storage at store (€/unit/yr)", default.store_storage_cost,
                     0.0, 100.0, 0.5, "ss", "Back room already paid for.", "%.1f")

        glob.markdown("**Policy**")
        service = glob.slider(
            "Service level", 0.80, 0.999, default.service_level, 0.001,
            format="%.3f", key="learn_service",
            help="Probability of not running out during the replenishment time. "
                 "Applied at every stage.")
        capital = glob.slider(
            "Cost of capital (p.a.)", 0.0, 0.30, default.cost_of_capital, 0.01,
            format="%.2f", key="learn_capital",
            help="What the money tied up in stock would otherwise earn.")
        glob.caption(f"z-value at this service level: **{le.ToyNetwork(service_level=service).z:.2f}**")

    net = le.ToyNetwork(
        stores=tuple(stores), plant_lead_time=int(plant_lt), dc_lead_time=int(dc_lt),
        store_lead_time=int(store_lt), plant_unit_value=pv, dc_unit_value=dv,
        store_unit_value=sv, plant_storage_cost=ps, dc_storage_cost=ds,
        store_storage_cost=ss, cost_of_capital=capital, service_level=service)
    return net, objective


def _network_chart(nodes: pd.DataFrame, placement: le.Placement):
    """Plant -> DC -> three stores, circle area proportional to safety stock."""
    store_names = [n for n in nodes["node"] if n not in (le.PLANT, le.DC)]
    n_stores = max(len(store_names), 1)
    pos = {le.PLANT: (0.0, (n_stores - 1) / 2), le.DC: (1.0, (n_stores - 1) / 2)}
    for i, name in enumerate(store_names):
        pos[name] = (2.0, float(i))

    frame = nodes.copy()
    frame["x"] = frame["node"].map(lambda n: pos[n][0])
    frame["y"] = frame["node"].map(lambda n: pos[n][1])
    frame["size"] = frame["safety_stock_units"]
    frame["headline"] = frame.apply(
        lambda r: f"{r['node']}: {r['safety_stock_units']:,.0f} units", axis=1)
    frame["detail"] = frame.apply(
        lambda r: (f"covers {r['net_replenishment_time']:.0f} d · "
                   f"€{r['capital_eur']:,.0f}") if r["safety_stock_units"] > 0.5
        else "no safety stock", axis=1)

    edges = [(le.PLANT, le.DC, placement.plant_service_time)]
    edges += [(le.DC, name, placement.dc_service_time) for name in store_names]
    # The DC makes one promise to all stores, so it is labelled once, on the
    # straight edge, rather than on every slanted line.
    middle = store_names[len(store_names) // 2] if store_names else None
    edge_frame = pd.DataFrame([{
        "x": pos[a][0], "y": pos[a][1], "x2": pos[b][0], "y2": pos[b][1],
        "mx": (pos[a][0] + pos[b][0]) / 2, "my": (pos[a][1] + pos[b][1]) / 2,
        "label": (f"promises {s} d" if a == le.PLANT
                  else f"promises every store {s} d" if b == middle else "")}
        for a, b, s in edges])

    # One data source for every layer: Streamlit renders layers that carry
    # separate datasets unreliably, so edges and nodes share a frame and each
    # layer filters its own rows.
    data = pd.concat([edge_frame.assign(kind="edge"), frame.assign(kind="node")],
                     ignore_index=True)
    base = alt.Chart(data)
    is_edge, is_node = alt.datum.kind == "edge", alt.datum.kind == "node"

    x_scale = alt.Scale(domain=[-0.35, 2.45])
    y_scale = alt.Scale(domain=[n_stores - 0.35, -0.65])
    x = alt.X("x:Q", axis=None, scale=x_scale)
    y = alt.Y("y:Q", axis=None, scale=y_scale)
    max_ss = max(float(frame["size"].max()), 1.0)

    lines = base.transform_filter(is_edge).mark_rule(
        color=INK_FAINT, strokeWidth=1.5).encode(x=x, y=y, x2="x2:Q", y2="y2:Q")
    edge_text = base.transform_filter(is_edge).mark_text(
        color=INK_FAINT, fontSize=11, dy=-9).encode(
        x=alt.X("mx:Q", scale=x_scale, axis=None),
        y=alt.Y("my:Q", scale=y_scale, axis=None), text="label:N")
    nodes_only = base.transform_filter(is_node)
    halo = nodes_only.mark_circle(
        color="white", stroke=INK_FAINT, strokeDash=[3, 3], size=260, opacity=1).encode(x=x, y=y)
    dots = nodes_only.mark_circle(opacity=1).encode(
        x=x, y=y,
        size=alt.Size("size:Q", scale=alt.Scale(domain=[0, max_ss], range=[0, 3600]),
                      legend=None),
        color=alt.Color("echelon:N", scale=alt.Scale(
            domain=list(ECHELON_COLOURS), range=list(ECHELON_COLOURS.values())),
            legend=None),
        tooltip=[alt.Tooltip("node:N", title="Location"),
                 alt.Tooltip("safety_stock_units:Q", title="Safety stock (units)", format=",.0f"),
                 alt.Tooltip("net_replenishment_time:Q", title="Days it must cover"),
                 alt.Tooltip("days_of_cover:Q", title="Days of demand", format=".1f"),
                 alt.Tooltip("capital_eur:Q", title="Capital (€)", format=",.0f"),
                 alt.Tooltip("holding_cost_eur_year:Q", title="Holding cost (€/yr)", format=",.0f")])
    head = nodes_only.mark_text(fontSize=12, fontWeight="bold", dy=44).encode(
        x=x, y=y, text="headline:N")
    sub = nodes_only.mark_text(fontSize=11, color=INK_FAINT, dy=58).encode(
        x=x, y=y, text="detail:N")

    return (lines + edge_text + halo + dots + head + sub).properties(
        height=150 * n_stores + 40).configure_view(stroke=None)


SHORT_OBJECTIVE = {"inventory": "Min. inventory", "cost": "Min. cost", "cash": "Cash first"}
LOCATION_ORDER = {"Plant": 0, "DC": 1, "Stores": 2}


def _comparison_chart(long: pd.DataFrame):
    frame = long.assign(
        location=long["echelon"].map({"Plant": "Plant", "DC": "DC", "Store": "Stores"}),
        objective_short=long["objective"].map(SHORT_OBJECTIVE))
    frame = frame.groupby(["objective_short", "location"], as_index=False)[
        "safety_stock_units"].sum()
    frame["stack_order"] = frame["location"].map(LOCATION_ORDER)
    return alt.Chart(frame).mark_bar(height={"band": 0.7}).encode(
        y=alt.Y("objective_short:N", title=None, sort=list(SHORT_OBJECTIVE.values())),
        x=alt.X("safety_stock_units:Q", title="Safety stock (units)"),
        color=alt.Color("location:N", scale=alt.Scale(
            domain=list(LOCATION_ORDER), range=[SAND, RUST, TEAL]),
            legend=alt.Legend(orient="top", title=None)),
        order=alt.Order("stack_order:Q"),
        tooltip=[alt.Tooltip("objective_short:N", title="Objective"),
                 alt.Tooltip("location:N", title="Location"),
                 alt.Tooltip("safety_stock_units:Q", title="Units", format=",.0f")],
    ).properties(height=alt.Step(36))


def _describe(net: le.ToyNetwork, p: le.Placement) -> str:
    holds = p.nodes.set_index("node")["safety_stock_units"]
    lines = []
    if holds[le.PLANT] > 0.5:
        lines.append(f"The **plant** keeps a buffer of {holds[le.PLANT]:,.0f} units and "
                     f"promises the DC delivery in **{p.plant_service_time} days**.")
    else:
        lines.append(f"The **plant** holds no safety stock: it produces to order and "
                     f"promises the DC **{p.plant_service_time} days** — its full "
                     f"production lead time.")
    dc_nrt = p.plant_service_time + net.dc_lead_time - p.dc_service_time
    if holds[le.DC] > 0.5:
        lines.append(f"The **DC** covers {dc_nrt} days with {holds[le.DC]:,.0f} units "
                     f"and promises the stores **{p.dc_service_time} days**.")
    else:
        lines.append(f"The **DC** holds nothing and works as a cross-dock (a "
                     f"transit hub without storage): it passes goods straight "
                     f"through and promises the stores "
                     f"**{p.dc_service_time} days**.")
    store_days = p.dc_service_time + net.store_lead_time
    store_units = sum(v for k, v in holds.items() if k not in (le.PLANT, le.DC))
    lines.append(f"The **stores** must cover {store_days} day{'s' if store_days != 1 else ''} "
                 f"themselves, {store_units:,.0f} units between them. They always "
                 f"serve the customer from stock (service time 0).")
    return " ".join(lines)


def render() -> None:
    st.markdown("#### Next step: one plant, one DC, three stores")
    st.markdown(
        "One level more than the first tab, and still a network small enough to check by "
        "hand. A plant produces, ships to one distribution centre, which "
        "supplies three stores. Customers buy at the stores and are always "
        "served from stock. **The question is not how much safety stock the "
        "network needs, but where it should sit** — and the answer depends on "
        "what you ask the optimiser to minimise.")
    st.markdown(
        "**How to read the picture below.** Each circle is a location; the "
        "bigger the filled circle, the more safety stock it holds. An empty "
        "dashed circle means no safety stock: the location still has goods, "
        "but only what passes through. The labels on the lines show the "
        "delivery time each location promises the next one — *0 days* means "
        "\"always from stock\", a longer promise means \"I make or ship it "
        "on demand, you cover the wait\". Pick a goal and watch the buffer "
        "move.")
    st.caption(
        "All numbers are synthetic. This tab has its own controls; the sidebar "
        "drives the NordBev tabs only.")

    net, objective = _controls()
    placement = le.optimise(net, objective)

    st.info(OBJECTIVE_EXPLAINER[objective])

    st.altair_chart(_network_chart(placement.nodes, placement), width="stretch")
    st.markdown(f"**Result: {le.strategy_name(net, placement)}.** " + _describe(net, placement))

    st.markdown("##### The same network, three objectives")
    table = le.compare(net)
    st.altair_chart(_comparison_chart(le.placement_by_objective(net)), width="stretch")

    shown = table.assign(label=[SHORT_OBJECTIVE.get(k, "No coordination") for k in table.index])
    shown = shown.rename(columns={
        "label": "Objective", "strategy": "Where the buffer sits",
        "plant_service_time": "Plant promise (days)",
        "dc_service_time": "DC promise (days)",
        "inventory": "Safety stock (units)", "cash": "Capital (€)",
        "cost": "Holding cost (€/yr)"})
    shown = shown[["Objective", "Where the buffer sits", "Plant promise (days)",
                   "DC promise (days)", "Safety stock (units)", "Capital (€)",
                   "Holding cost (€/yr)"]]
    kpi_cols = ["Safety stock (units)", "Capital (€)", "Holding cost (€/yr)"]
    best = {c: shown.loc[list(le.OBJECTIVES), c].min() for c in kpi_cols}

    def _highlight(col):
        if col.name not in best:
            return [""] * len(col)
        return ["font-weight: bold; background-color: rgba(12,108,109,0.12)"
                if abs(v - best[col.name]) < 1e-6 * max(1.0, abs(best[col.name])) else ""
                for v in col]

    st.dataframe(
        shown.style.apply(_highlight).format({c: "{:,.0f}" for c in kpi_cols}),
        hide_index=True, width="stretch")
    st.caption(
        "*Promise* = days the plant or DC promises the next stage. "
        "Highlighted: the best value in each column. Every objective wins on its "
        "own measure and gives something up on the other two — that is the "
        "trade-off a business has to decide, and no model can decide it for you. "
        "All three hold the same service level at every stage.")

    base = table.loc["baseline"]
    chosen = table.loc[objective]
    saving = base[objective] - chosen[objective]
    if saving > 1e-6 * max(1.0, base[objective]):
        st.success(
            f"Against *every stage for itself*, coordinating the network saves "
            f"**{saving:,.0f}** ({saving / base[objective]:.0%}) on the measure you "
            f"chose — without lowering service anywhere.")
    else:
        st.warning(
            "With these numbers the uncoordinated setup — every stage buffering its "
            "own lead time — is already optimal for this objective. Coordination "
            "pays off on the other two. Try a different unit value or lead time.")

    with st.expander("How each objective prices one unit of stock"):
        weights = le.objective_weights(net).rename(columns={
            "inventory": "Inventory (count)", "cost": "Cost (€/unit/yr)",
            "cash": "Cash (€/unit)"})
        st.dataframe(weights.style.format("{:,.2f}"), width="stretch")
        st.markdown(
            "This table is the entire difference between the objectives. The "
            "optimiser is identical; it only sees a different price tag per unit "
            "at each location. Cost per unit = unit value × cost of capital + "
            "storage.")

    with st.expander("For the curious: the maths in four lines"):
        st.markdown(
            "1. Every stage promises the stage below it a **service time S** "
            "(days until delivery). Stores promise the customer S = 0.\n"
            "2. A stage waits **SI** days for its own supplier and needs **T** days "
            "to replenish, so it must bridge **SI + T − S** days from stock "
            "(the *net replenishment time*).\n"
            "3. Safety stock = **z × σ<sub>daily</sub> × √(days to bridge)**. "
            "The plant and the DC see all three stores at once, so their σ is "
            "√(σ<sub>A</sub>² + σ<sub>B</sub>² + σ<sub>C</sub>²) — smaller than "
            "the sum. That is risk pooling.\n"
            "4. The optimiser tries every combination of service times at the plant "
            "and the DC and keeps the cheapest according to the chosen objective.",
            unsafe_allow_html=True)
        st.caption(
            "Simplified on purpose: normal, independent demand; fixed lead times; "
            "no capacity limits; only safety stock is placed. The NordBev tabs use "
            "measured variability and simulation instead.")

    with st.expander("What each parameter means"):
        st.markdown(PARAMETER_GLOSSARY)
