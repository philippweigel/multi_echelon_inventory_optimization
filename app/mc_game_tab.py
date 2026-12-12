"""Monte Carlo placement game: guess the central share, then see every split.

UI only. Every number comes from `src/mc_game.py`, which is tested. The
player guesses how much of a fixed safety-stock budget belongs in the central
warehouse (CDC); the simulation tries every split of the budget over the CDC
and three LDCs and shows the best one, the player's guess and the common
practice of every site buffering for itself, then explains why in plain
business language (Claude when an API key is configured, a template
otherwise).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict

import altair as alt
import pandas as pd
import streamlit as st

from src import mc_game as mg

TEAL, RUST, RED, GREY, SAND = "#0C6C6D", "#A95D18", "#98301F", "#B9C3C7", "#C08A3E"
INK = "#0F1A1E"
OBJ_LABELS = {"cost": "Lowest holding cost", "inventory": "Lowest inventory (units)",
              "cash": "Least cash tied up", "service": "Highest service"}


# ------------------------------------------------------------ computation ---


@st.cache_data(show_spinner=False, max_entries=8)
def _grid(settings: dict) -> pd.DataFrame:
    return mg.run_all(_settings(settings))


@st.cache_data(show_spinner=False, max_entries=8)
def _common(settings: dict) -> pd.Series:
    return mg.common_practice(_settings(settings))


@st.cache_data(show_spinner=False, max_entries=16)
def _smallest(settings: dict, objective: str) -> pd.Series | None:
    s = _settings(settings)
    return mg.smallest_budget(s, mg.best(_grid(settings), objective))


@st.cache_data(show_spinner=False, max_entries=32)
def _claude(facts_json: str, settings: dict, lang: str) -> str:
    return mg.claude_explanation(json.loads(facts_json), _settings(settings), lang)


def _settings(d: dict) -> mg.GameSettings:
    d = dict(d)
    d["lt_ldc"], d["mean"] = tuple(d["lt_ldc"]), tuple(d["mean"])
    return mg.GameSettings(**d)


# --------------------------------------------------------------------- UI ---


def _controls() -> mg.GameSettings:
    d = mg.GameSettings()
    with st.expander("Settings and assumptions (optional)"):
        st.caption(
            "Every day each LDC sees random demand (normal, independent) and orders "
            "what it sold. The CDC ships what it has; when it is short it shares in "
            "proportion to what each LDC ordered and ships the rest later. The "
            "factory always delivers. Service level = share of days an LDC served "
            "all demand from stock. Every split runs on the same random demand.")
        a, b, c = st.columns(3)
        budget = a.number_input("Safety stock budget (units)", 0.0, 100_000.0,
                                d.budget, 50.0, key="mc_budget")
        target = b.number_input("Target service at LDCs (%)", 50.0, 99.9,
                                100 * d.target, 0.5, key="mc_target")
        cv = c.number_input("Demand variability (CV)", 0.0, 2.0, d.cv, 0.05,
                            key="mc_cv")
        cols = st.columns(4)
        l0 = cols[0].number_input("Factory → CDC (days)", 1, 180, d.lt_factory,
                                  key="mc_l0")
        lts, means = [], []
        for col, name, lt, mu in zip(cols[1:], mg.LDC_NAMES, d.lt_ldc, d.mean):
            k = name.replace(" ", "").lower()
            lts.append(int(col.number_input(f"CDC → {name} (days)", 1, 180, lt,
                                            key=f"mc_lt_{k}")))
            means.append(float(col.number_input(f"{name} demand per day", 0.0,
                                                100_000.0, mu, 10.0,
                                                key=f"mc_mu_{k}")))
        a, b, c, e = st.columns(4)
        hc = a.number_input("Holding cost CDC (€/unit/yr)", 0.0, 1000.0, d.hold_cdc,
                            0.1, key="mc_hc")
        hl = b.number_input("Holding cost LDC (€/unit/yr)", 0.0, 1000.0, d.hold_ldc,
                            0.1, key="mc_hl")
        vc = c.number_input("Unit value at CDC (€)", 0.0, 100_000.0, d.value_cdc,
                            0.5, key="mc_vc")
        vl = e.number_input("Unit value at LDC (€)", 0.0, 100_000.0, d.value_ldc,
                            0.5, key="mc_vl")
        a, b, c = st.columns(3)
        runs = a.select_slider("Simulated years per split", [50, 100, 200, 500],
                               d.runs, key="mc_runs",
                               help="More years = smoother numbers, slower run.")
        step = b.select_slider("Grid step (% of budget)", [10, 5], d.step,
                               key="mc_step",
                               help="10% = 286 splits, 5% = 1,771 splits.")
        seed = c.number_input("Random seed", 0, 10_000, d.seed, key="mc_seed")
    return mg.GameSettings(
        budget=float(budget), target=float(target) / 100, lt_factory=int(l0),
        lt_ldc=tuple(lts), mean=tuple(means), cv=float(cv), hold_cdc=float(hc),
        hold_ldc=float(hl), value_cdc=float(vc), value_ldc=float(vl),
        runs=int(runs), step=int(step), seed=int(seed))


def _network_dot(s: mg.GameSettings, row: pd.Series | None = None) -> str:
    def node(name: str, colour: str) -> str:
        if row is None:
            return f'"{name}" [label=<<b>{name}</b>>, color="{colour}"];'
        units = f"SS {row[f'ss_{name}']:,.0f} units"
        line3 = ""
        if name in mg.LDC_NAMES:
            v = float(row[f"service_{name}"])
            ok = v >= s.target - 1e-9
            line3 = f"<br/><font color='{TEAL if ok else RED}'>service {v:.1%}</font>"
        return f'"{name}" [label=<<b>{name}</b><br/>{units}{line3}>, color="{colour}"];'

    lines = ['digraph { rankdir=LR; bgcolor="transparent";',
             'node [shape=box, style="rounded", fontname="sans-serif", fontsize=11];',
             'edge [fontname="sans-serif", fontsize=10, color="#6D7D84"];',
             f'"Factory" [color="{GREY}"];', node("CDC", RUST),
             f'"Factory" -> "CDC" [label="{s.lt_factory} days"];']
    for name, lt in zip(mg.LDC_NAMES, s.lt_ldc):
        lines.append(node(name, TEAL))
        lines.append(f'"CDC" -> "{name}" [label="{lt} days"];')
    lines.append("}")
    return "\n".join(lines)


def _chart(s: mg.GameSettings, ps: pd.DataFrame, opt: pd.Series, guess: int,
           common: pd.Series):
    lo = max(0.0, round(100 * s.target - 6))
    data = ps.assign(
        service=100 * ps["worst_service"],
        shown=(100 * ps["worst_service"]).clip(lower=lo),
        status=[("Recommended" if r.cdc_share == opt.cdc_share else
                 "Meets target" if r.meets_target else "Misses target")
                for r in ps.itertuples()],
        you=ps["cdc_share"] == guess)
    x = alt.X("cdc_share:Q", title="Share of the budget held at the CDC (%)",
              scale=alt.Scale(domain=[-s.step / 2, 100 + s.step / 2], nice=False))
    bars = alt.Chart(data).mark_bar(size=max(6, 300 // (s.grid + 1))).encode(
        x=x,
        y=alt.Y("shown:Q", title="Worst LDC service level (%)",
                scale=alt.Scale(domain=[lo, 100], clamp=True)),
        y2=alt.datum(lo),
        color=alt.Color("status:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=["Recommended", "Meets target",
                                                "Misses target"],
                                        range=[RUST, TEAL, GREY])),
        stroke=alt.condition("datum.you", alt.value(INK), alt.value(None)),
        strokeWidth=alt.condition("datum.you", alt.value(2.5), alt.value(0)),
        tooltip=[alt.Tooltip("cdc_share:Q", title="CDC share (%)"),
                 alt.Tooltip("service:Q", title="Worst LDC service (%)", format=".2f"),
                 alt.Tooltip("cost:Q", title="Holding cost (€/yr)", format=",.0f")])
    you = alt.Chart(data[data["you"]]).mark_text(dy=-10, fontWeight="bold").encode(
        x=x, y=alt.Y("shown:Q"), text=alt.value("you"))
    target = alt.Chart(pd.DataFrame({"y": [100 * s.target]})).mark_rule(
        color=RED, strokeDash=[6, 4]).encode(y="y:Q")
    cp = pd.DataFrame({"x": [float(common["cdc_share"])],
                       "label": ["common practice"]})
    cp_rule = alt.Chart(cp).mark_rule(color=SAND, strokeWidth=2,
                                      strokeDash=[2, 3]).encode(x="x:Q")
    cp_text = alt.Chart(cp).mark_text(align="left", dx=4, dy=8, color=SAND,
                                      fontWeight="bold").encode(
        x="x:Q", y=alt.datum(100), text="label:N")
    return (bars + you + target + cp_rule + cp_text).properties(height=300)


def _table(s: mg.GameSettings, opt: pd.Series, g: pd.Series,
           cp: pd.Series) -> pd.DataFrame:
    rows = []
    for name in mg.SITE_NAMES:
        r = {"Site": name}
        for label, x in [("Recommended", opt), ("Your guess", g),
                         ("Common practice", cp)]:
            r[f"{label}: SS"] = f"{x[f'ss_{name}']:,.0f}"
            r[f"{label}: service"] = (f"{x[f'service_{name}']:.1%}"
                                      if name in mg.LDC_NAMES else "")
        rows.append(r)
    r = {"Site": "Total"}
    for label, x in [("Recommended", opt), ("Your guess", g), ("Common practice", cp)]:
        r[f"{label}: SS"] = f"{sum(x[f'ss_{n}'] for n in mg.SITE_NAMES):,.0f}"
        r[f"{label}: service"] = f"€{x['cost']:,.0f}/yr"
    rows.append(r)
    return pd.DataFrame(rows).set_index("Site")


def render() -> None:
    st.markdown("#### Game: how much safety stock belongs in the central warehouse?")
    st.info(
        "**How it works:** you have a fixed safety stock budget. Guess how much of "
        "it the central warehouse (CDC) should hold. A Monte Carlo simulation then "
        "tries every possible split over the CDC and the three local warehouses "
        "(LDCs) and shows which one works best, and why.")
    st.caption("Made-up numbers, for learning.")

    s = _controls()
    key = asdict(s)

    st.markdown("##### 1 · Your guess")
    left, right = st.columns([3, 2])
    with right:
        objective = st.radio("What should the network optimise for?",
                             list(OBJ_LABELS), format_func=OBJ_LABELS.get,
                             key="mc_objective")
    with left:
        guess = st.slider(
            "Share of the budget held at the CDC (%)", 0, 100, 30, s.step,
            key="mc_guess",
            help="The rest goes to the three LDCs, split in the best possible way "
                 "for your choice.")
        st.markdown(f"**{guess}%** = {guess / 100 * s.budget:,.0f} of "
                    f"{s.budget:,.0f} units in the CDC.")
        if st.button("Lock in and reveal", type="primary", key="mc_reveal"):
            st.session_state["mc_locked"] = True

    if not st.session_state.get("mc_locked"):
        st.graphviz_chart(_network_dot(s))
        return

    n_splits = len(mg.splits(s.grid))
    with st.spinner(f"Simulating {n_splits:,} splits × {s.runs} years…"):
        df = _grid(key)
        common = _common(key)
        smallest = _smallest(key, objective)
    ps = mg.per_share(df, objective)
    opt = mg.best(df, objective)
    g = ps[ps["cdc_share"] == guess].iloc[0]

    st.markdown("##### 2 · The answer")
    share = int(opt["cdc_share"])
    if opt["meets_target"]:
        st.markdown(f"### Hold {share}% of the safety stock "
                    f"({opt['ss_CDC']:,.0f} units) in the CDC.")
    else:
        st.markdown(f"### No split reaches {s.target:.0%} with {s.budget:,.0f} "
                    f"units. The best is {share}% in the CDC.")
    diff = guess - share
    st.markdown("You hit the optimum exactly." if diff == 0 else
                f"You guessed {guess}%, {abs(diff)} points "
                f"{'too central' if diff > 0 else 'too local'}. " +
                (f"Your split still reaches {s.target:.0%} at every LDC, at "
                 f"€{g['cost'] - opt['cost']:,.0f}/yr more holding cost."
                 if g["meets_target"] else
                 f"With your split the weakest LDC only reaches "
                 f"{g['worst_service']:.1%}."))

    a, b, c, d = st.columns(4)
    a.metric("Worst LDC service", f"{opt['worst_service']:.2%}")
    b.metric("CDC delivers in full", f"{opt['cdc_full']:.0%}",
             help="Share of days the CDC shipped everything the LDCs ordered.")
    c.metric("Holding cost", f"€{opt['cost']:,.0f}/yr")
    d.metric("Cash tied up", f"€{opt['cash']:,.0f}")

    pic, chart = st.columns([2, 3])
    with pic:
        st.graphviz_chart(_network_dot(s, opt))
    with chart:
        st.altair_chart(_chart(s, ps, opt, guess, common), width="stretch")
        st.caption("Each bar is the best way to split the rest of the budget over "
                   "the LDCs. The axis starts just below the target; hover a bar "
                   "for its exact level.")

    st.markdown("##### 3 · Compared with common practice")
    st.markdown(
        "Many companies let every site plan its own safety stock. The CDC buffers "
        "the factory's lead time, and every LDC buffers again as if the CDC always "
        "delivered, so the same customer swings are insured twice.")
    a, b, c = st.columns(3)
    a.metric("Common practice holds", f"{common['budget']:,.0f} units",
             help=f"{common['cdc_share']:.0f}% of it in the CDC.")
    b.metric("…and reaches", f"{common['worst_service']:.2%}",
             delta=None if common["meets_target"] else "misses target",
             delta_color="inverse")
    if smallest is not None:
        c.metric(f"Network view needs for {s.target:.0%}",
                 f"{smallest['budget']:,.0f} units",
                 delta=f"{smallest['budget'] - common['budget']:,.0f} units",
                 delta_color="inverse",
                 help="The recommended placement, shrunk in proportion to the "
                      "smallest budget that still reaches the target everywhere.")
    st.dataframe(_table(s, opt, g, common), width="stretch")

    st.markdown("##### 4 · Why this is the answer")
    lang = st.radio("Language", ["en", "de"], horizontal=True, key="mc_lang",
                    format_func={"en": "English", "de": "Deutsch"}.get)
    facts = mg.facts(s, df, guess, objective, common, smallest)
    facts_json = json.dumps(facts, sort_keys=True)
    asked = st.session_state.setdefault("mc_claude", {})
    ask_key = hashlib.sha1((facts_json + lang).encode()).hexdigest()
    has_key = mg.api_key() is not None
    if has_key and st.button("Explain it with Claude", key="mc_ask"):
        try:
            with st.spinner("Claude is writing…"):
                asked[ask_key] = _claude(facts_json, key, lang)
        except Exception:  # any API or network failure: keep the template
            asked[ask_key] = None
            st.warning("Claude could not answer right now, so this explanation "
                       "comes from a fixed template.")
    text = asked.get(ask_key)
    st.markdown(text or mg.template_explanation(facts, lang))
    st.caption("Written by Claude from the simulation results above." if text else
               "Written from the simulation results by a fixed template." +
               ("" if has_key else " Add ANTHROPIC_API_KEY to the app's secrets "
                "to let Claude write a tailored explanation."))
