"""Guess the safety days, then compare with single-echelon and MEIO.

UI only. Every number comes from `src/guess_example.py`, which is tested.
Written for people new to supply chain: the takeaway first, plain words, a
glossary, a picture of the network, few inputs on screen and everything else
folded away.
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src import guess_example as ge

TEAL, RUST, RED, INK_FAINT, GREY = "#0C6C6D", "#A95D18", "#98301F", "#6D7D84", "#B9C3C7"
SAND = "#C08A3E"
REVEAL_KEY = "guess_reveal"
DEFAULT_GUESS = {ge.CENTRAL: 5.0, "Local A": 3.0, "Local B": 5.0, "Local C": 10.0}


def _days_key(name: str) -> str:
    return "guess_days_" + name.lower().replace(" ", "_")


def _glossary() -> None:
    with st.expander("New to this? Four words explained", expanded=True):
        st.markdown(
            "- **Lead time:** the days between ordering goods and having them on "
            "the shelf.\n"
            "- **Safety stock:** extra stock for bad days, when customers buy more "
            "than usual or a delivery is late.\n"
            "- **Safety days:** the safety stock counted in days of normal sales. "
            "*5 safety days* = enough extra for 5 average days.\n"
            f"- **{ge.SERVICE_LEVEL:.0%} service:** a warehouse runs out in at most "
            "1 of 100 delivery cycles. It is the same target everywhere on this "
            "page.")


def _controls() -> ge.GuessNetwork:
    """Sensible defaults on screen as a picture; the numbers behind it folded away."""
    d = ge.GuessNetwork()
    locals_ = []
    with st.expander("Change the example (optional)"):
        st.caption(f"The supplier always needs {ge.SUPPLIER_LEAD_TIME} days to deliver "
                   "to the central warehouse.")
        cols = st.columns(len(d.locals))
        for col, loc in zip(cols, d.locals):
            key = loc.name.lower().replace(" ", "_")
            with col:
                st.markdown(f"**{loc.name}**")
                lt = st.number_input("Delivery time from central (days)", 0, 180,
                                     loc.lead_time, key=f"guess_lt_{key}")
                mean = st.number_input("Average sales per day (units)", 0.0, 10_000.0,
                                       loc.daily_mean, 10.0, key=f"guess_mean_{key}")
                std = st.number_input(
                    "Typical daily swing in sales (± units)", 0.0, 10_000.0,
                    loc.daily_std, 5.0, key=f"guess_std_{key}",
                    help="Statistically: the standard deviation of daily sales. "
                         "The bigger the swing, the more safety stock it needs.")
                locals_.append((loc, int(lt), float(mean), float(std)))
    with st.expander("Advanced: late deliveries and storage costs (optional)"):
        st.caption("Late deliveries: how much the delivery time typically varies "
                   "(standard deviation, in days). 0 = always on time.")
        cols = st.columns(len(d.locals) + 1)
        sup_std = cols[0].number_input(
            "Supplier → central (± days)", 0.0, 14.0, d.supplier_lead_time_std, 0.5,
            key="guess_ltstd_supplier")
        lt_stds = []
        for col, loc in zip(cols[1:], d.locals):
            key = loc.name.lower().replace(" ", "_")
            lt_stds.append(col.number_input(
                f"Central → {loc.name} (± days)", 0.0, 90.0, loc.lead_time_std, 0.5,
                key=f"guess_ltstd_{key}"))
        a, b = st.columns(2)
        cw_cost = a.number_input("Storage cost central (€ per unit and year)",
                                 0.0, 1_000.0, d.central_holding_cost, 0.5,
                                 key="guess_cost_central")
        loc_cost = b.number_input("Storage cost local (€ per unit and year)",
                                  0.0, 1_000.0, d.local_holding_cost, 0.5,
                                  key="guess_cost_local")
    built = tuple(ge.Local(loc.name, lt, mean, std, float(lt_std))
                  for (loc, lt, mean, std), lt_std in zip(locals_, lt_stds))
    return ge.GuessNetwork(built, supplier_lead_time_std=float(sup_std),
                           central_holding_cost=float(cw_cost),
                           local_holding_cost=float(loc_cost))


def _guess_inputs(net: ge.GuessNetwork) -> dict[str, float]:
    cols = st.columns(len(net.names))
    guess = {}
    for col, name in zip(cols, net.names):
        guess[name] = col.number_input(f"{name}", 0.0, 365.0,
                                       DEFAULT_GUESS.get(name, 5.0), 0.5,
                                       key=_days_key(name))
    return guess


def _network_dot(net: ge.GuessNetwork, s: ge.Setting | None = None) -> str:
    """The network as a picture. Without a setting: only sales and lead times."""
    days = s.safety_days(net) if s else {}

    def node(name: str, colour: str) -> str:
        if s is None:
            line2 = f"sells {net.daily_mean(name):,.0f} units/day"
            if name == ge.CENTRAL:
                line2 = f"supplies all locals ({net.central_mean:,.0f} units/day)"
            return (f'"{name}" [label=<<b>{name}</b><br/>{line2}>, color="{colour}"];')
        line2 = f"{days[name]:.1f} safety days · {s.units[name]:,.0f} units"
        line3 = ""
        if name in s.service:
            ok = s.service[name] >= ge.SERVICE_LEVEL - 1e-6
            line3 = f"<br/><font color='{TEAL if ok else RED}'>service {s.service[name]:.1%}</font>"
        return (f'"{name}" [label=<<b>{name}</b><br/>{line2}{line3}>, '
                f'color="{colour}"];')

    lines = ['digraph { rankdir=LR; bgcolor="transparent";',
             'node [shape=box, style="rounded", fontname="sans-serif", fontsize=11];',
             'edge [fontname="sans-serif", fontsize=10, color="#6D7D84"];',
             f'"Supplier" [color="{GREY}"];',
             node(ge.CENTRAL, RUST),
             f'"Supplier" -> "{ge.CENTRAL}" [label="{ge.SUPPLIER_LEAD_TIME} days"];']
    for loc in net.locals:
        lines.append(node(loc.name, TEAL))
        lines.append(f'"{ge.CENTRAL}" -> "{loc.name}" [label="{loc.lead_time} days"];')
    lines.append("}")
    return "\n".join(lines)


GUESS, SEIO, MEIO = "Your guess", "Each on its own (SEIO)", "Whole network (MEIO)"
SETTING_COLOURS = {GUESS: GREY, SEIO: SAND, MEIO: TEAL}


def _bars(net: ge.GuessNetwork, settings: dict[str, ge.Setting]):
    data = ge.comparison(net, settings)
    order = list(settings)
    return alt.Chart(data).mark_bar().encode(
        y=alt.Y("location:N", sort=net.names, title=None),
        yOffset=alt.YOffset("setting:N", sort=order),
        x=alt.X("days:Q", title="Safety days"),
        color=alt.Color("setting:N", title=None,
                        scale=alt.Scale(domain=order,
                                        range=[SETTING_COLOURS[k] for k in order]),
                        legend=alt.Legend(orient="top", columns=1, labelLimit=0)),
        tooltip=["location", "setting",
                 alt.Tooltip("days:Q", title="Safety days", format=".1f"),
                 alt.Tooltip("units:Q", title="Units", format=",.0f")],
    ).properties(height=80 * len(net.names) + 40)


def _curve(net: ge.GuessNetwork, best: ge.Setting):
    data = ge.curve(net)
    totals = data.drop_duplicates("promise")
    stack = alt.Chart(data).mark_area(opacity=0.85).encode(
        x=alt.X("promise:Q", title="Days the central warehouse promises the locals"),
        y=alt.Y("units:Q", stack=True, title="Safety stock (units)"),
        color=alt.Color("level:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=[ge.CENTRAL, "Local warehouses"],
                                        range=[RUST, TEAL])),
        tooltip=[alt.Tooltip("promise:Q", title="Promise (days)"), "level",
                 alt.Tooltip("units:Q", format=",.0f")])
    marker = alt.Chart(totals[totals.promise == int(best.promise)]).mark_point(
        shape="diamond", size=160, filled=True, color="black").encode(
        x="promise:Q", y="total_units:Q",
        tooltip=[alt.Tooltip("holding_cost:Q", title="€ per year", format=",.0f")])
    return (stack + marker).properties(height=260)


def _verdict(net: ge.GuessNetwork, best: ge.Setting) -> str:
    if best.promise == 0:
        return (
            "**Why? Keep a buffer at the central warehouse.** One central stock "
            "protects all local warehouses at once, and their ups and downs partly "
            "cancel out: a busy day in one is often a quiet day in another. So one "
            "shared buffer can be smaller than separate ones.")
    longest = max(net.locals, key=lambda loc: loc.lead_time)
    return (
        f"**Why? Keep no buffer at the central warehouse; let the local warehouses "
        f"hold it.** {longest.name} already waits {longest.lead_time} days for "
        f"deliveries, so adding the supplier's {ge.SUPPLIER_LEAD_TIME} days makes its "
        f"buffer only a little bigger. A second buffer in the middle would cost more "
        f"than it saves. Make central storage cheaper (under *Advanced*) and watch "
        f"the answer change.")


def render(show_sidebar_note: bool = True) -> None:
    st.markdown("#### Where should the safety stock sit?")
    st.info(
        "**The idea in one sentence:** the same service to customers can need very "
        "different amounts of stock, depending on *where* you keep it. Planning all "
        "warehouses together finds the setup that needs the least.")
    if show_sidebar_note:
        st.caption("Synthetic numbers. This tab has its own inputs; the sidebar "
                   "drives the NordBev tabs only.")
    else:
        st.caption("Made-up numbers, for learning.")
    _glossary()

    st.markdown("##### 1 · The example")
    intro = st.empty()
    net = _controls()
    times = ", ".join(str(loc.lead_time) for loc in net.locals[:-1])
    intro.markdown(
        "A supplier delivers to one **central warehouse**, which supplies "
        f"{len(net.locals)} **local warehouses**. Deliveries from the central "
        f"warehouse take {times} and {net.locals[-1].lead_time} days. Every local "
        f"warehouse must reach **{ge.SERVICE_LEVEL:.0%} service**.")
    pic, _ = st.columns([3, 1])
    pic.graphviz_chart(_network_dot(net), width="stretch")

    st.markdown("##### 2 · Your guess")
    st.markdown("How many **safety days** would you keep in each warehouse? "
                "There is no wrong answer; it is your starting point.")
    guess = ge.evaluate_guess(net, _guess_inputs(net))
    best = ge.optimum(net)
    seio = ge.single_echelon(net)

    st.markdown("##### 3 · What your guess achieves")
    a, b, c = st.columns(3)
    a.metric("Your safety stock", f"{guess.total_units:,.0f} units")
    b.metric("Your storage cost per year", f"€{guess.holding_cost:,.0f}")
    c.metric("Worst warehouse service", f"{guess.min_service:.1%}",
             help=f"Target: {ge.SERVICE_LEVEL:.0%} in every local warehouse.")
    short = [n for n, v in guess.service.items() if v < ge.SERVICE_LEVEL - 1e-6]
    if short:
        st.warning("Not enough safety stock to reach 99 %: " + ", ".join(
            f"{n} ({guess.service[n]:.1%})" for n in short))
    else:
        st.success("Every local warehouse reaches 99 % with your guess.")
    with st.expander("See your guess in the network"):
        st.graphviz_chart(_network_dot(net, guess), width="stretch")
        if guess.promise > 0:
            st.caption(
                f"The central buffer is too small to cover the supplier's "
                f"{ge.SUPPLIER_LEAD_TIME} days, so local warehouses sometimes wait "
                f"about {guess.promise:.1f} extra days for goods.")

    st.markdown("##### 4 · Compare three ways to decide")
    x, y, z = st.columns(3)
    x.markdown(f"**{GUESS}**  \nYour gut feeling.")
    y.markdown(f"**{SEIO}**  \nEvery warehouse protects itself against its own "
               "delivery time and ignores the others.")
    z.markdown(f"**{MEIO}**  \nAll warehouses are planned as one team. The stock "
               "goes where it is cheapest.")
    if not st.toggle("Show the answer", key=REVEAL_KEY):
        st.caption("Make your guess first, then flip the switch.")
        return

    settings = {GUESS: guess, SEIO: seio, MEIO: best}

    def less(other: ge.Setting) -> float:
        return ((other.total_units - best.total_units) / other.total_units
                if other.total_units > 0 else 0.0)

    vs_seio_units = seio.total_units - best.total_units
    a, b, c = st.columns(3)
    a.metric("MEIO safety stock", f"{best.total_units:,.0f} units",
             help=f"€{best.holding_cost:,.0f} storage cost per year, 99 % everywhere.")
    b.metric("MEIO saves vs your guess", f"{guess.total_units - best.total_units:,.0f} units",
             delta=f"{less(guess):.0%} less" if less(guess) > 0.005 else None)
    c.metric("MEIO saves vs SEIO", f"{vs_seio_units:,.0f} units",
             delta=f"{less(seio):.0%} less" if less(seio) > 0.005 else None)
    if vs_seio_units <= 0.5:
        st.caption("Here planning together gives the same answer as each warehouse "
                   "on its own. Change the example and watch them part.")

    table = pd.DataFrame([{
        "Approach": label, "Safety stock (units)": s.total_units,
        "Storage cost per year": s.holding_cost,
        "All warehouses at 99 %?": "yes" if s.min_service >= ge.SERVICE_LEVEL - 1e-6
        else f"no (worst {s.min_service:.1%})"} for label, s in settings.items()])
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "Safety stock (units)": st.column_config.NumberColumn(format="%.0f"),
        "Storage cost per year": st.column_config.NumberColumn(format="€%.0f")})

    st.markdown("**Safety days per warehouse**")
    st.altair_chart(_bars(net, settings), width="stretch")
    st.info(_verdict(net, best))

    with st.expander("Details for the curious"):
        st.markdown("**MEIO in the network**")
        st.graphviz_chart(_network_dot(net, best), width="stretch")
        long = ge.comparison(net, settings)
        short_name = {GUESS: "Your", SEIO: "SEIO", MEIO: "MEIO"}
        wide = long.assign(setting=long.setting.map(short_name)).pivot(
            index="location", columns="setting", values=["days", "units"])
        wide.columns = [f"{who} {what}" for what, who in wide.columns]
        cols = [f"{w} {m}" for m in ("days", "units") for w in ("Your", "SEIO", "MEIO")]
        wide = wide.reindex(net.names)[cols]
        st.dataframe(
            wide.reset_index().rename(columns={"location": "Location"}),
            hide_index=True, width="stretch",
            column_config={c: st.column_config.NumberColumn(
                format="%.1f" if c.endswith("days") else "%.0f") for c in cols})
        st.altair_chart(_curve(net, best), width="stretch")
        st.markdown(
            "The one real decision is **how many days the central warehouse "
            "promises its local warehouses**. At *0* it always delivers from stock; "
            f"at *{ge.SUPPLIER_LEAD_TIME}* it holds nothing and the locals cover the "
            "supplier's days too. The chart shows the total safety stock for every "
            "promise, all at 99 %; the diamond is the cheapest. It always sits at "
            "one of the two ends. *Each on its own (SEIO)* is the left end.\n\n"
            f"Safety stock = **z × √(days × σ_d² + d² × σ_L²)**, z = {net.z:.2f} at "
            "99 %: the sales swing σ_d over the days to cover, plus the delivery-time "
            "swing σ_L (days) times daily sales d. The central warehouse sees the "
            f"combined swing √(Σ σ²) = {net.central_std:,.1f} units/day, smaller "
            f"than the sum ({sum(loc.daily_std for loc in net.locals):,.0f}), because "
            "swings partly cancel.\n\n"
            "Your guess is scored on the same model. Simplified on purpose: normal "
            "demand, independent warehouses, safety stock only.")
