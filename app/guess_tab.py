"""Guess the safety days, then compare with the optimum.

UI only. Every number comes from `src/guess_example.py`, which is tested. The
simplest tab in the app: a fixed network (supplier -> central warehouse ->
three local warehouses, 99 % everywhere), the user types in safety days, sees
what that delivers, and only then reveals the cheapest setting.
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


def _controls() -> ge.GuessNetwork:
    d = ge.GuessNetwork()
    st.markdown("##### 1 · The network")
    st.markdown(
        f"Fixed: the supplier delivers to the central warehouse in "
        f"**{ge.SUPPLIER_LEAD_TIME} days** on average, and every local warehouse "
        f"promises its customers **{ge.SERVICE_LEVEL:.0%}**. Everything else you can "
        f"change.")
    cols = st.columns(len(d.locals))
    locals_ = []
    for col, loc in zip(cols, d.locals):
        key = loc.name.lower().replace(" ", "_")
        with col:
            st.markdown(f"**{loc.name}**")
            lt = st.number_input("Lead time from central (days)", 0, 180, loc.lead_time,
                                 key=f"guess_lt_{key}")
            mean = st.number_input("Demand per day (units)", 0.0, 10_000.0, loc.daily_mean,
                                   10.0, key=f"guess_mean_{key}")
            std = st.number_input("Standard deviation per day", 0.0, 10_000.0,
                                  loc.daily_std, 5.0, key=f"guess_std_{key}",
                                  help="How much daily demand swings around the "
                                       "average. Only the swing needs safety stock.")
            lt_std = st.number_input("Lead time standard deviation (days)", 0.0, 90.0,
                                     loc.lead_time_std, 0.5, key=f"guess_ltstd_{key}",
                                     help="How much the delivery time from the central "
                                          "warehouse swings. A late delivery is extra "
                                          "days of demand to cover.")
            locals_.append(ge.Local(loc.name, int(lt), float(mean), float(std),
                                    float(lt_std)))
    a, b, c = st.columns(3)
    cw_cost = a.number_input("Holding cost central (€ per unit and year)", 0.0, 1_000.0,
                             d.central_holding_cost, 0.5, key="guess_cost_central")
    loc_cost = b.number_input("Holding cost local (€ per unit and year)", 0.0, 1_000.0,
                              d.local_holding_cost, 0.5, key="guess_cost_local")
    sup_std = c.number_input(
        f"Lead time std. dev. supplier → central (days, mean {ge.SUPPLIER_LEAD_TIME})",
        0.0, 14.0, d.supplier_lead_time_std, 0.5, key="guess_ltstd_supplier",
        help="How much the supplier's delivery time swings around its 14 days.")
    return ge.GuessNetwork(tuple(locals_), supplier_lead_time_std=float(sup_std),
                           central_holding_cost=float(cw_cost),
                           local_holding_cost=float(loc_cost))


def _guess_inputs(net: ge.GuessNetwork) -> dict[str, float]:
    st.markdown("##### 2 · Your guess: how many safety days where?")
    st.markdown(
        "Safety days = safety stock divided by the average daily demand at that "
        "location. The central warehouse sees the demand of all local warehouses "
        f"together ({net.central_mean:,.0f} units/day).")
    cols = st.columns(len(net.names))
    guess = {}
    for col, name in zip(cols, net.names):
        guess[name] = col.number_input(f"{name}", 0.0, 365.0,
                                       DEFAULT_GUESS.get(name, 5.0), 0.5,
                                       key=_days_key(name))
    return guess


def _network_dot(net: ge.GuessNetwork, s: ge.Setting) -> str:
    days = s.safety_days(net)

    def node(name: str, colour: str) -> str:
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
             f'"Supplier" -> "{ge.CENTRAL}" [label="{ge.SUPPLIER_LEAD_TIME} d"];']
    for loc in net.locals:
        lines.append(node(loc.name, TEAL))
        lines.append(f'"{ge.CENTRAL}" -> "{loc.name}" [label="{loc.lead_time} d"];')
    lines.append("}")
    return "\n".join(lines)


GUESS, SEIO, MEIO = "Your guess", "Single-echelon (SEIO)", "Multi-echelon (MEIO)"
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
            "**MEIO keeps a buffer at the central warehouse.** It always "
            "delivers from stock, so each local warehouse only covers its own lead "
            "time. Pooling pays: the central warehouse sees the swings of all "
            "locals added up, and part of them cancel out.")
    longest = max(loc.lead_time for loc in net.locals)
    return (
        f"**MEIO keeps no buffer at the central warehouse.** It passes "
        f"the supplier's {ge.SUPPLIER_LEAD_TIME} days on, and every local warehouse "
        f"covers its own lead time plus those days. Safety stock grows with the "
        f"square root of the days it covers, so {ge.SUPPLIER_LEAD_TIME} extra days "
        f"add little at a location that already covers {longest} — splitting into "
        f"two buffers costs more than pooling saves here. Make the central "
        f"warehouse cheaper or the local lead times shorter and watch it flip.")


def render(show_sidebar_note: bool = True) -> None:
    st.markdown("#### Guess the safety days: your feeling vs the optimum")
    st.markdown(
        "One supplier, one central warehouse, three local warehouses. Every local "
        f"warehouse must reach **{ge.SERVICE_LEVEL:.0%}** service. **How many "
        "safety days would you hold where?** Type in your guess, see what it "
        "delivers, then reveal the cheapest setting that reaches the target.")
    if show_sidebar_note:
        st.caption("Synthetic numbers. This tab has its own inputs; the sidebar "
                   "drives the NordBev tabs only.")
    else:
        st.caption("Synthetic numbers.")

    net = _controls()
    guess = ge.evaluate_guess(net, _guess_inputs(net))
    best = ge.optimum(net)

    st.markdown("##### 3 · What your guess delivers")
    pic, numbers = st.columns([3, 1])
    with pic:
        st.graphviz_chart(_network_dot(net, guess), width="stretch")
    with numbers:
        st.metric("Your safety stock", f"{guess.total_units:,.0f} units")
        st.metric("Your holding cost per year", f"€{guess.holding_cost:,.0f}")
        st.metric("Lowest service at a local", f"{guess.min_service:.1%}",
                  help=f"Target: {ge.SERVICE_LEVEL:.0%} at every local warehouse.")
    short = [n for n, v in guess.service.items() if v < ge.SERVICE_LEVEL - 1e-6]
    if guess.promise > 0:
        st.markdown(
            f"Your central buffer bridges only part of the supplier's "
            f"{ge.SUPPLIER_LEAD_TIME} days, so the local warehouses wait about "
            f"**{guess.promise:.1f} extra days** when it runs dry, on top of their "
            f"own lead time.")
    if short:
        st.warning("Below the 99 % target: " + ", ".join(
            f"{n} ({guess.service[n]:.1%})" for n in short))
    else:
        st.success("Every local warehouse reaches 99 % with your guess.")

    st.markdown("##### 4 · Compare: your guess, single-echelon, multi-echelon")
    st.markdown(
        "- **Single-echelon (SEIO):** every location sets the safety stock it needs "
        "for 99 % over *its own* lead time, as if its supplier always delivered on "
        "time. Each one is optimal on its own; nobody looks at the whole chain.\n"
        "- **Multi-echelon (MEIO):** the network is planned as one, and the buffer "
        "goes where it is cheapest while every local still reaches 99 %.")
    if not st.toggle("Reveal SEIO and MEIO", key=REVEAL_KEY):
        st.caption("Make your guess first, then flip the switch.")
        return

    seio = ge.single_echelon(net)
    settings = {GUESS: guess, SEIO: seio, MEIO: best}

    def saving(other: ge.Setting) -> tuple[float, float]:
        diff = other.total_units - best.total_units
        return diff, (diff / other.total_units if other.total_units > 0 else 0.0)

    vs_guess, vs_guess_share = saving(guess)
    vs_seio, vs_seio_share = saving(seio)
    a, b, c = st.columns(3)
    a.metric("MEIO safety stock", f"{best.total_units:,.0f} units",
             help=f"€{best.holding_cost:,.0f} holding cost per year, 99 % at every local.")
    b.metric("MEIO saves vs your guess", f"{vs_guess:,.0f} units",
             delta=f"{vs_guess_share:.0%} of your guess" if vs_guess > 0.5 else None)
    c.metric("MEIO saves vs SEIO", f"{vs_seio:,.0f} units",
             delta=f"{vs_seio_share:.0%} of SEIO" if vs_seio > 0.5 else None)

    totals = ge.summary(settings, MEIO)
    st.dataframe(
        totals.drop(columns="extra_share").rename(columns={
            "setting": "Setting", "units": "Safety stock (units)",
            "holding_cost": "Holding cost (€/year)", "min_service": "Lowest service",
            "extra_units": "More stock than MEIO"}),
        hide_index=True, width="stretch",
        column_config={
            "Safety stock (units)": st.column_config.NumberColumn(format="%.0f"),
            "Holding cost (€/year)": st.column_config.NumberColumn(format="€%.0f"),
            "Lowest service": st.column_config.NumberColumn(format="percent"),
            "More stock than MEIO": st.column_config.NumberColumn(format="%+.0f"),
        })

    if vs_seio <= 0.5:
        st.caption(
            "Here MEIO agrees with SEIO: the cheapest network setting is that every "
            "location covers its own lead time. Raise the central holding cost or "
            "the local lead times and watch them part.")
    if vs_guess < -0.5 and short:
        st.caption("Your guess holds less stock than MEIO — and pays for it with the "
                   "service shortfall above.")

    pic, bars = st.columns([3, 2])
    with pic:
        st.markdown("**MEIO in the network**")
        st.graphviz_chart(_network_dot(net, best), width="stretch")
    with bars:
        st.markdown("**Safety days per location**")
        st.altair_chart(_bars(net, settings), width="stretch")

    long = ge.comparison(net, settings)
    short_name = {GUESS: "Your", SEIO: "SEIO", MEIO: "MEIO"}
    wide = long.assign(setting=long.setting.map(short_name)).pivot(
        index="location", columns="setting", values=["days", "units"])
    wide.columns = [f"{who} {what}" for what, who in wide.columns]
    cols = [f"{w} {m}" for m in ("days", "units") for w in ("Your", "SEIO", "MEIO")]
    wide = wide.reindex(net.names)[cols]
    wide["Your service"] = [("–" if guess.service.get(n) is None
                             else f"{guess.service[n]:.1%}") for n in wide.index]
    st.dataframe(
        wide.reset_index().rename(columns={"location": "Location"}),
        hide_index=True, width="stretch",
        column_config={c: st.column_config.NumberColumn(
            format="%.1f" if c.endswith("days") else "%.0f") for c in cols})

    st.info(_verdict(net, best))

    with st.expander("Why the optimum looks like this"):
        st.altair_chart(_curve(net, best), width="stretch")
        st.markdown(
            "The one real decision is **how many days the central warehouse "
            "promises its local warehouses**. At *0* it always delivers from stock "
            "and holds the buffer for the supplier's lead time; at "
            f"*{ge.SUPPLIER_LEAD_TIME}* it holds nothing and the locals cover it. "
            "The chart shows the stock for every promise in between, all at 99 %. "
            "The diamond marks the cheapest by holding cost. It always sits at one "
            "of the two ends: half a buffer in both places combines the drawbacks "
            "of both.\n\n"
            f"Safety stock = **z × √(days × σ_d² + d² × σ_L²)**, z = {net.z:.2f} at "
            f"99 %: the demand swing σ_d over the days to cover, plus the lead-time "
            f"swing σ_L (in days) times the daily demand d. Without lead-time swing "
            f"this is z × σ_d × √(days). "
            f"The central warehouse uses the pooled σ = √(Σ σ²) = "
            f"{net.central_std:,.1f} units/day, smaller than the sum of the local "
            f"σ ({sum(loc.daily_std for loc in net.locals):,.0f}).\n\n"
            "Your guess is read on the same model: the central stock bridges "
            "as many days as its stock covers at 99 %, the rest becomes waiting time "
            "for the locals, "
            "and each local's service follows from its stock and the days it must "
            "cover. Simplified on purpose: normal demand, fixed lead times, "
            "independent locals, safety stock only. The supplier's lead-time swing "
            "is carried by the central warehouse in proportion to the share of the "
            "14 days it covers, the rest is passed on to the locals.")
