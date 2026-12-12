"""Monte Carlo placement game: factory -> CDC -> three LDCs.

A fixed safety-stock budget (in units) has to be split between one central
distribution centre (CDC) and three local distribution centres (LDCs). The
player guesses the central share; this module simulates **every** split of
the budget on a grid (all four shares in steps of, by default, 5 % -- 1,771
splits) and finds the best one.

The simulation
--------------
Daily periods, ``days`` measured days after a warm-up, ``runs`` independent
years per split.

* Each LDC sees normal demand (mean ``mu_j``, coefficient of variation ``cv``,
  truncated at zero), independent across LDCs.
* Every LDC orders exactly what it sold each day (daily order-up-to policy).
  Its inventory position is ``SS_j + mu_j * L_j``.
* The CDC ships what it has. When it is short it shares what it has in
  proportion to what each LDC is owed (fair share) and ships the rest later.
  It reorders from the factory what it was asked for that day.
* The factory always delivers, after ``L0`` days. Lead times are fixed.

An order placed at the end of day ``t`` is usable on day ``t + L``, so the
risk period of a location is its lead time.

Service level is the **cycle service level** measured daily: the share of
days on which an LDC served all customer demand from stock (no backorder at
the end of the day).

Every split is run on the **same** random demand (common random numbers), so
differences between splits come from placement and not from luck.

Choosing the best split
-----------------------
Among the splits that reach the target at every LDC, the objective picks the
one with the lowest holding cost, the fewest units on hand, or the least cash
tied up. ``"service"`` ignores cost and maximises the weakest LDC. If no split
reaches the target, the best is the one with the highest weakest-LDC service.

The explanation
---------------
`facts()` collects the numbers a reader needs, `template_explanation()` turns
them into plain business language without any API, and `claude_explanation()`
asks Claude to write it when an API key is configured.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd

LDC_NAMES = ("LDC 1", "LDC 2", "LDC 3")
SITE_NAMES = ("CDC",) + LDC_NAMES
OBJECTIVES = {
    "cost": "lowest holding cost",
    "inventory": "lowest inventory",
    "cash": "least cash tied up",
    "service": "highest service",
}
CLAUDE_MODEL = "claude-opus-5-5"


@dataclass(frozen=True)
class GameSettings:
    budget: float = 1200.0                       # safety stock units to split
    target: float = 0.99                         # cycle service level at each LDC
    lt_factory: int = 14                         # factory -> CDC, days
    lt_ldc: tuple[int, int, int] = (3, 14, 30)   # CDC -> LDC j, days
    mean: tuple[float, float, float] = (100.0, 100.0, 100.0)
    cv: float = 0.3
    hold_cdc: float = 1.0                        # € per unit and year
    hold_ldc: float = 1.5
    value_cdc: float = 10.0                      # € per unit
    value_ldc: float = 11.0                      # freight already paid
    runs: int = 100                              # simulated years per split
    days: int = 365
    step: int = 5                                # grid step, % of budget
    seed: int = 7

    @property
    def grid(self) -> int:
        return round(100 / self.step)

    @property
    def warmup(self) -> int:
        return max(60, 2 * (self.lt_factory + max(self.lt_ldc)))


def splits(grid: int) -> np.ndarray:
    """Every way to split ``grid`` equal parts over CDC and three LDCs."""
    out = [(a, b, c, grid - a - b - c)
           for a in range(grid + 1)
           for b in range(grid + 1 - a)
           for c in range(grid + 1 - a - b)]
    return np.array(out, dtype=int)


def demand(s: GameSettings) -> np.ndarray:
    """Daily demand, shape (days incl. warm-up, runs, 3)."""
    rng = np.random.default_rng(s.seed)
    t = s.warmup + s.days
    z = rng.standard_normal((t, s.runs, 3))
    mu = np.asarray(s.mean, dtype=float)
    return np.maximum(0.0, mu * (1.0 + s.cv * z)).astype(np.float32)


def simulate(s: GameSettings, ss: np.ndarray, d: np.ndarray | None = None) -> dict:
    """Simulate safety-stock splits ``ss`` (shape (n, 4), units) on shared demand.

    Returns per split: ``service`` (n, 3), ``on_hand`` (n, 4) average units,
    and ``cdc_full`` (n,), the share of days the CDC shipped everything owed.
    """
    if d is None:
        d = demand(s)
    ss = np.atleast_2d(np.asarray(ss, dtype=float))
    n, r = len(ss), s.runs
    l0, ls = s.lt_factory, s.lt_ldc
    mu = np.asarray(s.mean, dtype=float)

    f32 = np.float32
    inv0 = np.repeat(ss[:, :1], r, axis=1).astype(f32)           # (n, r)
    inv = np.repeat(ss[:, None, 1:], r, axis=1).astype(f32)      # (n, r, 3)
    owed = np.zeros((n, r, 3), f32)
    p0 = np.full((l0 + 1, n, r), mu.sum(), f32)
    p0[l0] = 0.0
    pipes = []
    for j, lj in enumerate(ls):
        p = np.full((lj + 1, n, r), mu[j], f32)
        p[lj] = 0.0
        pipes.append(p)

    ok = np.zeros((n, 3))
    oh = np.zeros((n, 4))
    full = np.zeros(n)
    for t in range(s.warmup + s.days):
        count = t >= s.warmup
        inv0 += p0[t % (l0 + 1)]
        p0[t % (l0 + 1)] = 0.0
        for j, lj in enumerate(ls):
            inv[..., j] += pipes[j][t % (lj + 1)]
            pipes[j][t % (lj + 1)] = 0.0
        dt = d[t]                                                # (r, 3)
        inv -= dt
        owed += dt
        total = owed.sum(axis=2)
        frac = np.minimum(1.0, inv0 / np.maximum(total, 1e-6), dtype=f32)
        ship = owed * frac[..., None]
        owed -= ship
        inv0 -= ship.sum(axis=2)
        np.maximum(inv0, 0, out=inv0)
        for j, lj in enumerate(ls):
            pipes[j][(t + lj) % (lj + 1)] += ship[..., j]
        p0[(t + l0) % (l0 + 1)] += dt.sum(axis=1)
        if count:
            ok += (inv >= -1e-3).sum(axis=1)
            oh[:, 1:] += np.maximum(inv, 0.0).sum(axis=1)
            oh[:, 0] += inv0.sum(axis=1)
            full += (frac >= 1).sum(axis=1)
    m = r * s.days
    return {"service": ok / m, "on_hand": oh / m, "cdc_full": full / m}


def run_all(s: GameSettings, chunk: int = 300) -> pd.DataFrame:
    """Simulate every split. One row per split."""
    grid = splits(s.grid)
    d = demand(s)
    parts = []
    for i in range(0, len(grid), chunk):
        g = grid[i:i + chunk]
        res = simulate(s, g * s.budget / s.grid, d)
        parts.append(_frame(s, g, res))
    return pd.concat(parts, ignore_index=True)


def _frame(s: GameSettings, g: np.ndarray, res: dict) -> pd.DataFrame:
    df = pd.DataFrame({"cdc_share": g[:, 0] * s.step})
    for k, name in enumerate(SITE_NAMES):
        df[f"ss_{name}"] = g[:, k] * s.budget / s.grid
    for k, name in enumerate(LDC_NAMES):
        df[f"service_{name}"] = res["service"][:, k]
    for k, name in enumerate(SITE_NAMES):
        df[f"on_hand_{name}"] = res["on_hand"][:, k]
    df["cdc_full"] = res["cdc_full"]
    df["worst_service"] = res["service"].min(axis=1)
    df["meets_target"] = df["worst_service"] >= s.target - 1e-9
    local = res["on_hand"][:, 1:].sum(axis=1)
    df["inventory"] = res["on_hand"].sum(axis=1)
    df["cost"] = res["on_hand"][:, 0] * s.hold_cdc + local * s.hold_ldc
    df["cash"] = res["on_hand"][:, 0] * s.value_cdc + local * s.value_ldc
    return df


def best(df: pd.DataFrame, objective: str = "cost") -> pd.Series:
    """The best split under ``objective`` (see module docstring)."""
    feasible = df[df["meets_target"]]
    if objective != "service" and len(feasible):
        return feasible.sort_values([objective, "worst_service"],
                                    ascending=[True, False]).iloc[0]
    return df.sort_values(["worst_service", "cost"],
                          ascending=[False, True]).iloc[0]


def per_share(df: pd.DataFrame, objective: str = "cost") -> pd.DataFrame:
    """For each central share, the best way to split the rest over the LDCs."""
    rows = [best(g, objective) for _, g in df.groupby("cdc_share", sort=True)]
    return pd.DataFrame(rows).reset_index(drop=True)


# ------------------------------------------------------ common practice ---


def common_practice_ss(s: GameSettings) -> np.ndarray:
    """Safety stock when every site plans for itself (single-echelon).

    Each LDC buffers its own lead time as if the CDC always delivered:
    ``z * sigma_j * sqrt(L_j)``. The CDC buffers the factory lead time for the
    combined demand of all LDCs: ``z * sqrt(sum sigma_j^2) * sqrt(L0)``. The
    same customer swings are insured twice, once centrally and once locally.
    """
    from scipy.stats import norm

    z = float(norm.ppf(s.target))
    sig = np.asarray(s.mean, dtype=float) * s.cv
    ldc = z * sig * np.sqrt(np.asarray(s.lt_ldc, dtype=float))
    cdc = z * math.sqrt(float((sig ** 2).sum())) * math.sqrt(s.lt_factory)
    return np.concatenate([[cdc], ldc])


def common_practice(s: GameSettings) -> pd.Series:
    """The single-echelon split, simulated on the same demand as the grid."""
    ss = common_practice_ss(s)
    row = _frame(s, np.zeros((1, 4), int), simulate(s, ss[None, :])).iloc[0].copy()
    for k, name in enumerate(SITE_NAMES):
        row[f"ss_{name}"] = ss[k]
    row["cdc_share"] = 100 * ss[0] / ss.sum()
    row["budget"] = ss.sum()
    return row


def smallest_budget(s: GameSettings, row: pd.Series,
                    scales: np.ndarray | None = None) -> pd.Series | None:
    """Shrink a split, keeping its proportions, to the smallest budget that
    still reaches the target at every LDC. ``None`` if even 150 % misses."""
    if scales is None:
        scales = np.round(np.arange(0.30, 1.501, 0.01), 2)
    units = np.array([row[f"ss_{n}"] for n in SITE_NAMES], dtype=float)
    total = units.sum()
    if total <= 0:
        return None
    shape = units / total
    ss = np.outer(scales * total, shape)
    df = _frame(s, np.zeros((len(ss), 4), int), simulate(s, ss))
    for k, name in enumerate(SITE_NAMES):
        df[f"ss_{name}"] = ss[:, k]
    df["budget"] = ss.sum(axis=1)
    df["cdc_share"] = 100 * shape[0]
    ok = df[df["meets_target"]]
    return None if ok.empty else ok.sort_values("budget").iloc[0]


# ------------------------------------------------------------ explanation ---


def facts(s: GameSettings, df: pd.DataFrame, guess_share: int,
          objective: str = "cost", common: pd.Series | None = None,
          smallest: pd.Series | None = None) -> dict:
    """The numbers an explanation may use, and nothing else."""
    ps = per_share(df, objective)
    opt = best(df, objective)
    g = ps[ps["cdc_share"] == guess_share].iloc[0]
    sig = np.asarray(s.mean) * s.cv
    pooled = math.sqrt(float((sig ** 2).sum()))

    def split(row) -> dict:
        return {
            "cdc_share_pct": int(row["cdc_share"]),
            "ss_units": {n: round(float(row[f"ss_{n}"])) for n in SITE_NAMES},
            "service_pct": {n: round(100 * float(row[f"service_{n}"]), 2)
                            for n in LDC_NAMES},
            "meets_target": bool(row["meets_target"]),
            "cdc_full_delivery_days_pct": round(100 * float(row["cdc_full"])),
            "holding_cost_eur_year": round(float(row["cost"])),
            "avg_units_on_hand": round(float(row["inventory"])),
            "cash_tied_eur": round(float(row["cash"])),
        }

    lo, hi = ps.iloc[0], ps.iloc[-1]
    extra = {}
    if common is not None:
        extra["common_practice_every_site_buffers_itself"] = {
            "total_units": round(float(common["budget"])),
            "cdc_share_pct": round(float(common["cdc_share"])),
            "worst_ldc_service_pct": round(100 * float(common["worst_service"]), 1),
            "meets_target": bool(common["meets_target"]),
            "holding_cost_eur_year": round(float(common["cost"])),
        }
    if smallest is not None:
        extra["network_smallest_budget_for_target"] = {
            "total_units": round(float(smallest["budget"])),
            "holding_cost_eur_year": round(float(smallest["cost"])),
        }
    return extra | {
        "budget_units": s.budget,
        "target_pct": round(100 * s.target, 2),
        "objective": OBJECTIVES[objective],
        "lead_times_days": {"factory_to_cdc": s.lt_factory,
                            **{f"cdc_to_{n}": lt for n, lt in zip(LDC_NAMES, s.lt_ldc)}},
        "demand_per_day": dict(zip(LDC_NAMES, s.mean)),
        "pooling_saving_pct": round(100 * (1 - pooled / sig.sum())),
        "recommended": split(opt),
        "user_guess": split(g),
        "all_local": {"worst_ldc_service_pct": round(100 * float(lo["worst_service"]), 1),
                      "cdc_full_delivery_days_pct": round(100 * float(lo["cdc_full"]))},
        "all_central": {"worst_ldc_service_pct": round(100 * float(hi["worst_service"]), 1)},
    }


def template_explanation(f: dict, lang: str = "en") -> str:
    """Plain-language Markdown, built from `facts()` without any API."""
    de = lang == "de"
    r, g, lt = f["recommended"], f["user_guess"], f["lead_times_days"]
    ldc_lt = {n: lt[f"cdc_to_{n}"] for n in LDC_NAMES}
    far = max(ldc_lt, key=ldc_lt.get)
    region = far.replace("LDC ", "")
    l0 = lt["factory_to_cdc"]
    empty = round(100 - f["all_central"]["worst_ldc_service_pct"])
    short = 100 - f["all_local"]["cdc_full_delivery_days_pct"]
    share = r["cdc_share_pct"]

    if de:
        head = (f"**Halten Sie {share}% des Sicherheitsbestands im Zentrallager.**"
                if r["meets_target"] else
                f"**Das Budget reicht nicht. Am besten: {share}% ins Zentrallager.**")
        points = [
            "**Ein gemeinsamer Puffer reicht weiter.** Das Zentrallager sichert alle "
            "drei Regionen ab. Die haben selten gleichzeitig einen schlechten Tag, "
            "also braucht ein gemeinsamer Puffer weniger Ware als drei einzelne.",
            f"**Aber manche Kunden sind weit weg.** Nachschub für Region {region} "
            f"braucht {ldc_lt[far]} Tage. Liegt alles zentral, kommt die Ware zu spät: "
            f"Eine Region wäre an etwa {empty}% der Tage leer.",
            f"**Gar nichts zentral ist auch riskant.** Dann ist das Zentrallager an "
            f"etwa {short}% der Tage knapp, und die Regionen warten {l0} Tage länger "
            "auf die Fabrik.",
        ]
    else:
        head = (f"**Keep {share}% of the safety stock in the central warehouse.**"
                if r["meets_target"] else
                f"**The budget is too small. The best you can do: {share}% in the "
                "central warehouse.**")
        points = [
            "**One shared buffer goes further.** The central warehouse backs up all "
            "three regions. They rarely have a bad day at the same time, so one "
            "shared buffer needs less stock than three separate ones.",
            f"**But some customers are far away.** Restocking region {region} takes "
            f"{ldc_lt[far]} days. If all the stock sits centrally, it arrives too "
            f"late: one region would run empty on about {empty}% of days.",
            f"**Nothing central is risky too.** Then the central warehouse runs short "
            f"on about {short}% of days, and the regions wait {l0} extra days for "
            "the factory.",
        ]

    why = {
        "lowest holding cost": ("the cheapest split", "die günstigste Aufteilung"),
        "lowest inventory": ("the split with the least stock",
                             "die Aufteilung mit dem wenigsten Bestand"),
        "least cash tied up": ("the split that ties up the least money",
                               "die Aufteilung, die am wenigsten Geld bindet"),
        "highest service": ("the split with the best service",
                            "die Aufteilung mit dem besten Service"),
    }[f["objective"]][1 if de else 0]
    end = ""
    if r["meets_target"]:
        end = (f"{share}% ist {why}, die Kunden trotzdem an {f['target_pct']:g}% der "
               "Tage voll beliefert." if de else
               f"{share}% is {why} that still serves customers in full on "
               f"{f['target_pct']:g}% of days.")

    diff = g["cdc_share_pct"] - share
    worst = min(g["service_pct"], key=g["service_pct"].get).replace("LDC ", "")
    extra = g["holding_cost_eur_year"] - r["holding_cost_eur_year"]
    if diff == 0:
        you = "Ihr Tipp war genau richtig." if de else "Your guess was spot on."
    elif de:
        how = "zentral" if diff > 0 else "lokal"
        what = ((f"Er funktioniert, kostet aber {extra:,} € pro Jahr mehr."
                 if extra > 0 else "Er funktioniert, ist aber nicht die beste Wahl "
                 "für dieses Ziel.") if g["meets_target"]
                else f"Region {worst} wäre öfter leer als erlaubt.")
        you = f"Ihr Tipp ({g['cdc_share_pct']}%) war etwas zu {how}: {what}"
    else:
        how = "central" if diff > 0 else "local"
        what = ((f"it works, but costs €{extra:,} more per year."
                 if extra > 0 else "it works, but is not the best choice for this "
                 "goal.") if g["meets_target"]
                else f"region {worst} would run empty more often than allowed.")
        you = f"Your guess ({g['cdc_share_pct']}%) was a bit too {how}: {what}"

    cmp_ = ""
    cp = f.get("common_practice_every_site_buffers_itself")
    nb = f.get("network_smallest_budget_for_target")
    if cp and nb:
        tgt = f"{f['target_pct']:g}%"
        if de:
            cmp_ = (f"Zum Vergleich: Puffert jeder Standort für sich (übliche Praxis), "
                    f"liegen {cp['total_units']:,} Einheiten im Netz"
                    + ("" if cp["meets_target"] else
                       f", und die schwächste Region schafft trotzdem nur "
                       f"{cp['worst_ldc_service_pct']:g}%")
                    + f". Gut verteilt reichen {nb['total_units']:,} Einheiten für {tgt}.")
        else:
            cmp_ = (f"For comparison: if every site keeps its own full buffer (common "
                    f"practice), the network holds {cp['total_units']:,} units"
                    + ("" if cp["meets_target"] else
                       f", and the weakest region still only reaches "
                       f"{cp['worst_ldc_service_pct']:g}%")
                    + f". Placed well, {nb['total_units']:,} units reach {tgt}.")

    bullets = "\n".join(f"- {p}" for p in points)
    return "\n\n".join(x for x in (head, bullets, end, you, cmp_) if x)


def claude_prompt(f: dict, s: GameSettings, lang: str = "en") -> str:
    language = "German" if lang == "de" else "English"
    return f"""You explain a supply chain simulation result to busy business managers with no inventory background.
Write in {language}. Short sentences, everyday words, no formulas, no abbreviations: say "central warehouse" and "regional warehouse" (or "region"), never CDC or LDC. Use at most five numbers in total, rounded, taken from the data below; never invent any.
Structure:
1. One bold sentence: "Keep X% of the safety stock in the central warehouse."
2. Exactly three bullet points ("- "), each a bold short reason plus one or two simple sentences: why a shared central buffer saves stock, why far-away regions still need their own stock, and what goes wrong with nothing central.
3. One sentence on the player's guess: too central, too local or right, and what that would mean.
4. If the data has a common-practice comparison (every site keeps its own full buffer, so the same risk is insured twice), one sentence comparing its stock and service with the recommended placement.
Keep it under 140 words. Use **bold** only for the reason labels. No headings.

Setup: factory -> central warehouse (CDC) -> three regional warehouses (LDC 1-3). A fixed safety stock budget is split between them. A Monte Carlo simulation ({s.runs} simulated years per split, same random demand for every split) tested every split in {s.step}% steps. Service level = share of days a region served all demand from stock.

Results (JSON):
{json.dumps(f)}"""


def api_key() -> str | None:
    """The Anthropic API key from Streamlit secrets or the environment, if any."""
    try:
        import streamlit as st
        key = st.secrets.get("ANTHROPIC_API_KEY")
        if key:
            return str(key)
    except Exception:  # no secrets file, or not running under Streamlit
        pass
    return os.environ.get("ANTHROPIC_API_KEY") or None


def claude_explanation(f: dict, s: GameSettings, lang: str = "en",
                       key: str | None = None) -> str:
    """Ask Claude for the explanation. Raises on any failure; the caller falls
    back to `template_explanation()`."""
    import anthropic

    client = anthropic.Anthropic(api_key=key or api_key())
    resp = client.beta.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=4000,
        output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": claude_prompt(f, s, lang)}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined to answer")
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not text:
        raise RuntimeError("Claude returned no text")
    return text
