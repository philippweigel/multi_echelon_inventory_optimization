# Portfolio Project Plan — Multi-Echelon Inventory Optimization

**Purpose:** a public case study supporting the freelance positioning
*"SAP & Supply Chain Data Specialist"*, targeted at clients whose pain is
**tied-up working capital in inventory**.

**Status:** milestones 1-6 built and tested; 7-9 not started.
Deviations from this plan are recorded under each milestone in §6.

---

## 1. What the project has to prove

A prospective client on Upwork/LinkedIn spends ~90 seconds on your profile. The
case study must answer, in that time:

| Buyer question | How this project answers it |
|---|---|
| What even *is* this? | A plain-language explainer built on findings, not theory (§2) |
| Does he understand *my* data? | Input layer uses real SAP table and field names (MARA, MARC, MSEG, EISBE, PLIFZ, WERKS, MATNR) |
| Can he do more than a dashboard? | Four policies optimised and simulated head to head — including one where the textbook method lost |
| What is it worth to me? | **€10.6M → €5.4M of working capital at unchanged service**, measured by simulation |
| Can he communicate it? | Power BI dashboard + 2-page case study PDF, both business-language |

The deliverable that closes deals is the **€-impact statement**, not the code.
Everything below exists to make that number defensible.

---

## 2. The explainer layer — the story the case study tells

> **Rewritten after milestones 1–5.** The first version of this section was
> written before any results and made two claims the project then contradicted:
> that multi-echelon optimisation generally moves buffer upstream, and that
> "single-echelon versus multi-echelon" is the interesting dichotomy. Neither
> survived contact with the data. What follows is built from findings rather
> than from expectations, which is the only reason it is worth publishing.

Most people who have this problem cannot name it. A plant manager does not
search for "multi-echelon inventory optimization" — they say *"we have too much
stock and we still run out"*. The explainer exists so that a non-specialist
recognises their own situation in the first paragraph.

**Deliverable:** `docs/what_is_meio_en.md`, reused as the opening of
the README, page 1 of the case study PDF, and the intro page of the Power BI
report.

### 2.1 The headline claim

> **Your inventory problem is placement, not quantity.**

Too much stock *and* stockouts at the same time is not a contradiction. It is
the signature of inventory sitting in the wrong places, and it is a different
problem from having too little — with a different fix, and one that costs less
rather than more.

### 2.2 Content outline (written for a non-technical reader)

**a) The symptom everybody recognises.**
Stock is high, the finance director is unhappy about it, and the service level
still misses. Every location is doing its job: each one holds a buffer sized
against its own lead time and its own target. Nobody is looking at the chain as
a whole, because no standard system does.

**b) Why adding stock does not fix it — the finding that lands hardest.**
In the modelled network, the current stock distribution **cannot reach a 99.5%
service level at any inventory level**. Three times the safety stock (€23M)
reaches 99.4%. Twelve times — nearly €80M — is still 99.4%.

The reason is banal and almost universal: 36 of 226 material/location records
carry no safety stock at all, because nobody ever maintained them. Multiplying
zero by any budget is still zero, and those locations set the ceiling for the
whole network.

This reframes the conversation before any model appears. The question is not
*how much more do we need* but *why does more not help*.

**c) The three things that decide where stock belongs.**
None of them are visible to a system that plans one location at a time.

1. **How far the stock is from the customer, in time.** When a distribution
   centre runs short because demand ran hot, its replenishment lead time has
   already elapsed. Nothing sent from the central plant arrives in time to serve
   that demand. Measured: DC stockouts last about **1.3 days** against a
   replenishment lead time of **3.1 days** — they end when the delivery already
   in transit lands, not because anyone upstream reacted.

   The consequence is blunt: **upstream safety stock cannot protect the customer
   service level.** Removing every euro of it costs 0.05 percentage points of
   fill rate and releases €3.8M.

2. **What form the stock is in.** Storage is charged per pallet, not per euro. A
   pallet of finished bottles holds a few hundred euro of product; a
   pallet-equivalent of concentrate holds tens of thousands. So holding a euro
   of finished goods at a DC costs **41% a year** while holding a euro of
   concentrate at the plant costs **9%** — a 4.4× difference driven by value
   density, not rent. Concentrate is also uncommitted: it can still become any
   pack, any label, any promotion.

3. **What each buffer is actually protecting against.** A buffer at the customer
   covers demand uncertainty. A buffer upstream covers supply uncertainty and
   keeps the downstream replenishment on time. They are not substitutes, and
   sizing both against the same demand variability pays twice for one risk.

**d) One location at a time, versus the whole chain.**

| | Planned one location at a time | Planned as a network |
|---|---|---|
| Scope of the decision | one site, in isolation | the whole chain at once |
| Lead time covered | each site covers its **full** replenishment time | each site covers only what is not already covered elsewhere |
| Service target | one target per site, set locally | only the customer promise is fixed; the rest is derived |
| Cost of holding | usually one flat % of value | depends on form and location |
| Question it answers | "how much do I need here?" | "where, and in what form, should this sit?" |
| In SAP terms | `EISBE` maintained per material/plant in `MARC` | a network-wide plan that *produces* better `EISBE` values |

**e) The counter-intuitive parts, stated openly.**
There are three, and publishing them is the point.

1. **Upstream safety stock buys almost no customer service** (see c1). That is
   not an argument for running lean everywhere — it is an argument for knowing
   which buffer does which job.
2. **But cheap upstream stock can still be excellent** — in the *right form*.
   Once storage is costed properly, the optimiser moves buffer *into*
   concentrate at the plants and *out of* finished goods at the DCs, because a
   euro of concentrate is four times cheaper to carry. "Hold less upstream" and
   "hold nothing upstream" are different recommendations.
3. **The sophisticated method did not win.** A textbook guaranteed-service
   multi-echelon optimisation was beaten by a much simpler policy —
   concentrate the buffer where it faces the customer — by about a quarter, on
   a like-for-like simulation. The reason is a real limitation of the model: it
   requires every stage to guarantee its own promise, so it cannot represent a
   stage that quotes immediate service, usually makes it, and lets the buffer
   downstream cover the rare miss.

   This is kept in the case study deliberately. A study where the fancy method
   wins is what everyone publishes; a study that ran the bake-off and reported
   the result is worth more to a buyer who has been sold an optimisation before.

**f) The trade nobody mentions.**
The cheapest policy misses **6% of internal delivery promises**. Customers never
see it — the customer-facing buffer absorbs it. Planners, plants and transport
see it every week, in expediting and rescheduling. That cost is real, it is not
an inventory cost, and no inventory model prices it. A company may rationally
choose a more expensive policy to avoid it, and saying so is what separates a
recommendation from a sales pitch.

**g) When this work is worth doing — and when it is not.**
Worth it: two or more stocking stages, meaningful lead times, high-value or
bulky materials, and service problems *despite* high stock. Not worth it: a
single warehouse, negligible lead times, or — most commonly — when the real
problem is master data. If a sixth of the material master has no safety stock
maintained, that is the project, and it is cheaper and faster than any
optimisation. Saying so up front saves everyone's time and reads as competence.

**h) What it takes from the client.**
Demand history, lead times, network structure, unit costs — and the purchasing
and production documents, which most people forget. A goods movement records
when stock *arrived*; it never records when it was ordered, so lead time is not
measurable without `EKKO`/`EKPO`/`EKET` and `AFKO`. The full list is short and
specific, which makes the engagement feel bounded rather than open-ended.

**i) The worked example.**
The two-stage example from `main.py`: a central site with a 14-day lead time
supplying a regional site with a 3-day lead time.

| approach | safety stock |
|---|---|
| each site plans alone | 180 units |
| netting the overlap (the intuitive fix) | 166 units |
| optimised across both | **136 units** |

The netting heuristic captures the idea that the buffers overlap, and it is
directionally right. What it cannot express is *where* the remaining buffer
should sit — and that answer flips entirely depending on what stock costs at
each site. With equal holding costs the central site should hold nothing; make
upstream stock five times cheaper to carry and it should hold everything.

**Two lines of arithmetic, and the point of the whole project: a rule of thumb
cannot see cost, so it cannot answer the only question that matters.**

### 2.3 Where it appears

| Surface | Form |
|---|---|
| README, top section | ~600 words: the headline claim, the service-ceiling finding, the comparison table, the worked example |
| Case study PDF, page 1 | same content, visual, before any results |
| Power BI, page 0 | "how to read this report" with the two-buffer diagram |
| LinkedIn | the explainer is a standalone post; results follow separately (§9) |
| Streamlit app | a short intro tab, so a cold visitor is not lost |

Three diagrams are needed, kept as SVG in `docs/img/`:

1. **Stacked buffers versus placed buffers** — the same total stock, two
   distributions, two service outcomes.
2. **The service ceiling** — inventory on the x-axis, fill rate on the y-axis,
   the as-is curve flattening below the target while the optimised curve
   continues. This is the strongest single image the project has.
3. **Value density** — a pallet of bottles beside a pallet of concentrate, with
   the euro value and the annual holding cost on each.

## 3. The scenario

Fictional but concrete — **"NordBev Group"**, a beverage manufacturer. This
continues the concentrate/bottling-plant setting you already sketched in
`uebung_1.py`, which is a realistic and easily explained network.

```
  Raw material           Concentrate            Bottling               Regional
  suppliers      →       plant (1000)     →     plants (2000-2003) →   DCs (3000-3004)
  LT 21-35 d             LT 14-25 d             LT 3-7 d               → customers
```

- 3 echelons, 10 stocking locations, 60 materials (20 concentrates, 20 finished
  beverages, 20 packaging), 24 months of daily demand history. Those 60
  materials spread across the network give **226 stocking nodes** — the unit the
  optimisation actually works on.
- Deliberate mix of demand profiles: high-volume stable, seasonal, and
  intermittent/lumpy (the lumpy ones are where naive safety stock hurts most —
  good story material).
- Cost per unit and holding cost rate per material, so everything converts to €.

**Sizing:** the network is calibrated so that **total inventory value under the
baseline policy lands at €8–12M**. A 15–25% reduction then produces a headline
of roughly **€1.5–3M working capital released** — large enough that a CFO cares,
small enough to be credible for a mid-size manufacturer rather than reading as a
fantasy number. Unit costs, volumes and holding rates are tuned backwards from
this target during milestone 1.

**Why fictional data is the right call:** it is publishable, reproducible by
anyone who clones the repo, and carries zero confidentiality exposure from your
employer. This will be stated openly in the README — buyers respect that far
more than vague claims about "a client project".

---

## 4. Architecture

```
SAP-shaped CSV extracts          Python pipeline                  Power BI
─────────────────────────        ────────────────────────         ──────────────
MARA/MAKT (materials)     ┐
MARC  (plant/MRP data)    │      1. extract & clean
MSEG/MKPF (movements)     │      2. demand statistics        ──►  star schema
MBEW  (valuation)         ├──►   3. baseline policy (as-is)       (parquet/csv)
EKKO/EKPO/EKET (purch.)   │      4. GSM optimization               │
AFKO  (production orders) │      5. discrete-event simulation      │
T001W, MAST/STPO, ZROUTE  ┘      6. star-schema build               │
                                                                   └──► Streamlit
                                                                        (later)
```

### 4.1 Data layer — synthetic SAP extracts

`src/generate_sap_data.py` writes CSVs to `data/raw/` that mimic what you would
actually get out of an SAP extract:

| File | Mirrors | Key fields |
|---|---|---|
| `mara.csv` | Material master | MATNR, MTART, MEINS, MATKL |
| `marc.csv` | Material/plant | MATNR, WERKS, EISBE (safety stock), PLIFZ (planned delivery time), DISMM, DISLS |
| `mbew.csv` | Valuation | MATNR, BWKEY, STPRS (standard price), PEINH |
| `mseg.csv` | Goods movements | MBLNR, MATNR, WERKS, BWART (261/601/101), MENGE, BUDAT |
| `t001w.csv` | Plants | WERKS, NAME1, plant role |
| `network.csv` | Sourcing links | supplying plant → receiving plant, transport LT, LT variance |

Deliberate realism details that signal experience: German column semantics,
quantities as strings with comma decimals in one file, movement types that must
be filtered (`BWART in 261, 601` = consumption; `101` = receipt), plants with
no movements in some periods, a handful of materials with `EISBE = 0` because
nobody ever maintained them.

`src/extract.py` then does the unglamorous but demonstrative work: type
coercion, BWART filtering, sign handling, deduplication, calendar alignment.
This step is a selling point — it is exactly the work clients hate.

### 4.2 Demand statistics — `src/demand_stats.py`

Per material × location: mean daily demand, standard deviation, coefficient of
variation, ADI (average demand interval) → **Syntetos-Boylan classification**
(smooth / erratic / intermittent / lumpy). Classification drives which policy
is appropriate and gives the dashboard a good segmentation axis.

Lead-time mean and variance are derived from `PLIFZ` plus simulated actual
receipt delays in MSEG, so lead-time uncertainty is data-driven, not assumed.

### 4.3 Baseline — `src/policy_baseline.py` (the "as-is")

Reproduces what most SAP shops actually run: each location sets its own safety
stock independently for its full lead time, at a flat target service level,
using `SS = z · σ_D · √LT` (optionally with lead-time variance:
`SS = z · √(LT·σ_D² + D̄²·σ_LT²)`).

This is your current `main.py` / `uebung_1.py` logic — it becomes the baseline,
not the answer. Additionally, `EISBE` from MARC is carried through as a second
baseline ("what is actually maintained in the system today"), which is often
worse than the formula and makes the comparison more honest and more striking.

### 4.4 Optimization — `src/meio_gsm.py` (the core)

**Guaranteed-Service Model** (Graves & Willems). Each stage *j*:

- quotes an outbound service time `S_j` to its customers,
- receives an inbound service time `SI_j` from its suppliers,
- has processing/transport time `T_j`,
- covers a **net replenishment time** `NRT_j = SI_j + T_j − S_j`,
- holds base stock `B_j = μ_j·NRT_j + z_j·σ_j·√NRT_j`.

Minimize total holding cost `Σ h_j · z_j · σ_j · √NRT_j` subject to
`0 ≤ S_j ≤ SI_j + T_j` and a committed service time of 0 at customer-facing
stages. Solved by **dynamic programming over the spanning tree** (the network
above is a distribution tree, so the standard DP applies directly).

The insight this surfaces, and the one you sell: the optimizer typically
**concentrates buffer at few, cheap, upstream stages and strips it from
expensive downstream ones** — a redistribution, not a blanket cut. That is a
much more credible message than "I reduced your stock by 30%", and it is the
same point made in plain language in §2d.

Configurable levers, exposed later as dashboard and Streamlit scenarios: target
service level per echelon, holding cost rate, lead-time reduction on specific
links.

### 4.5 Validation — `src/simulate.py`

A single formula-versus-formula comparison is not credible on its own. So:
a discrete-event / periodic-review simulation (NumPy, 1000 replications ×
365 days) that runs **baseline policy** and **optimized policy** against the
*same* generated demand streams, measuring realized:

- fill rate (β service level) per location,
- stockout days and backorder units,
- average on-hand inventory and its € value.

**This is the credibility anchor of the whole project.** It lets you say:
"same demand, same service outcome, €X less capital" — and show the
distribution, not just a point estimate. Anyone who has been burned by an
optimization vendor will look for exactly this.

### 4.6 Star schema — `src/build_star_schema.py`

Output to `data/processed/`:

- `dim_material`, `dim_plant`, `dim_date`, `dim_scenario`, `dim_demand_class`
- `fact_demand_history` (daily)
- `fact_policy` (material × location × scenario: safety stock, base stock, €)
- `fact_simulation` (material × location × scenario × replication summary)

Clean, single-direction relationships, integer surrogate keys — modelled the way
you would hand it to a client's BI team. The same tables feed the Streamlit app,
so there is one source of truth, not two.

### 4.7 Power BI — `power_bi_file/multi_echelon_inventory_optimization.pbix`

Five pages:

0. **How to read this report** — the §2 explainer condensed: the two-buffer
   diagram and the single/multi comparison, so a client opening the PBIX cold
   understands what they are looking at.
1. **Executive summary** — headline € released, service level held constant,
   waterfall from baseline to optimized by echelon, KPI cards.
2. **Network view** — inventory by echelon and location, before/after; makes the
   "buffer moved upstream" story visual.
3. **Material deep-dive** — ABC/XYZ and demand-class segmentation, top
   contributors to savings, per-material drill-through.
4. **Scenario & validation** — service-level slider effect, simulated fill-rate
   distribution baseline vs optimized, sensitivity to lead-time reduction.

DAX measures kept explicit and commented; the build sheet documents every
measure, because reviewing a PBIX is otherwise opaque on GitHub.

*As built:* six pages rather than five — the scenario comparison was split from
the executive summary — and the summary pages show three headline scenarios
rather than all six modelled policies. The theme lives in
`power_bi_file/nordbev-theme.json`.

### 4.8 Streamlit scenario tool — `app/` (milestone 9, after publication)

A deployed, clickable link is worth a lot in an Upwork portfolio item, because
a PBIX is not something a prospect can open. Scope kept deliberately small:

- **Tab 1 — Scenario:** sliders for the customer commitment, the upstream
  service level, storage cost per pallet by echelon, and lot size. Recomputes
  safety stock, cycle stock and holding cost analytically over 226 rows — about
  a millisecond, so a slider can drive it — and shows where the buffer sits.
- **Tab 2 — What money can't buy:** the service ceiling, with a toggle for the
  36 blank records.
- **Tab 3 — What is MEIO:** the §2 explainer, so a cold visitor is oriented.

*Changed from the original plan.* This section first proposed re-running the
GSM optimiser live as the centrepiece. Milestone 5 then measured that optimiser
losing to a simpler policy by 23%, so building the interactive tool around it
would have put the study's weakest method at the front. The sliders now explore
what the study actually found instead.

Fill rates are **not** recomputed: measuring service takes 64 replications of
365 days. The app interpolates between simulated points, clamps rather than
extrapolating, and says so on screen. Confusing an assumed service level with an
achieved one is the failure this whole project is built to avoid.

Deployed free on Streamlit Community Cloud, linked from the README, the LinkedIn
post and the Upwork portfolio item. It reuses `meio_gsm.py` and the star-schema
outputs directly — no logic is duplicated.

---

## 5. Repository structure

```
multi_echelon_inventory_optimization/
├── README.md                  ← the case study; the most important file
├── PLAN.md                    ← this document
├── data/
│   ├── raw/                   ← synthetic SAP extracts (committed, small)
│   └── processed/             ← star schema output (committed for PBIX)
├── src/
│   ├── generate_sap_data.py
│   ├── extract.py
│   ├── demand_stats.py
│   ├── policy_baseline.py
│   ├── meio_gsm.py
│   ├── simulate.py
│   ├── build_star_schema.py
│   └── config.py              ← service levels, cost rates, scenario defs
├── app/                       ← Streamlit (milestone 9)
│   └── streamlit_app.py
├── notebooks/
│   ├── 01_sap_data_exploration.ipynb
│   ├── 02_demand_and_lead_times.ipynb
│   ├── 03_single_echelon_baseline.ipynb
│   ├── 04_multi_echelon_optimization.ipynb  ← the teaching notebook
│   └── 05_simulation_validation.ipynb
├── power_bi_file/
│   ├── multi_echelon_inventory_optimization.pbix
│   ├── nordbev-theme.json
│   └── screenshots/
├── docs/
│   ├── what_is_meio_en.md            ← the §2 explainer
│   ├── img/                           ← the two concept diagrams
│   ├── case_study.html                ← printable proposal attachment
│   ├── assumptions_and_limitations.md
│   └── method_gsm.md                  ← the math, properly written up
├── tests/
│   └── test_meio_gsm.py               ← known-answer tests on serial networks
├── requirements.txt
└── run_pipeline.py                    ← one command, end to end
```

Your existing `main.py` and `uebung_1.py` are not deleted — `main.py`'s two-stage
example becomes the worked example in the explainer (§2g), and `uebung_1.py`
becomes the pedagogical part of `notebooks/04_multi_echelon_optimization.ipynb` plus the
baseline module. The German explanations in `uebung_1.py` are genuinely good
teaching text and are worth keeping in the German case study.

---

## 6. Milestones

Repo stays **private** through milestone 7 and is **published at milestone 8**,
when the README and case study are ready. Nothing goes public half-finished.

| # | Milestone | Output | Est. effort |
|---|---|---|---|
| 1 | ✅ **done** — Synthetic SAP data generator + extract layer, sized to €8–12M | `data/raw/*.csv`, `extract.py`, notebook 01, 83 tests | 1–1.5 d |
| 2 | ✅ **done** — Demand statistics, classification & measured lead times | `demand_stats.py`, notebook 02, 21 more tests | 0.5 d |
| 3 | ✅ **done** — Baseline ladder (EISBE as-is + three formula rungs) | `policy_baseline.py`, notebook 03, 20 more tests | 0.5 d |
| 4 | ✅ **done** — GSM optimizer + unit tests | `meio_gsm.py`, notebook 04, 22 more tests | 1.5–2 d |
| 5 | ✅ **done** — Simulation validation | `simulate.py`, notebook 05, 14 more tests | 1–1.5 d |
| 6 | ✅ **done** — Star schema + EISBE worklist | `build_star_schema.py`, `docs/star_schema.md`, 24 more tests | 0.5 d |
| 7 | ✅ **done** — Power BI report | `power_bi_file/*.pbix`, six corrections applied, theme scaled | 1–1.5 d |
| 8 | ✅ **done** — Explainer + README case study + printable study → **repo public** | `docs/what_is_meio_en.md`, `docs/assumptions_and_limitations.md`, `docs/case_study.html`, `src/make_figures.py`, `README.md` | 1–1.5 d |
| 9 | 🔨 **in progress** — Streamlit scenario tool | `app/streamlit_app.py`, `src/scenario.py`, deploy pending | 1–1.5 d |

**Total ≈ 9–12 focused days.** Milestones 1–6 and 9 are mine to build; 7 is best
done by you (it is your skill, and the PBIX should look like your work); 8 we do
together — I draft, you sharpen the positioning.

The explainer text (§2) can be drafted early, in parallel with milestone 1, since
it does not depend on any results. It is also the first thing worth posting on
LinkedIn, before the project is finished.

### The upstream service level: a question that changed the conclusion

Asked after milestone 5 was finished: *the judgement profile fixes the upstream
service level at 95% — why 95%? Could it be lower, as long as the DCs still hit
99%?*

It can, and the answer reshaped the project's conclusion. Holding the customer
commitment fixed and sweeping the upstream level from 99% down to 50% — z = 0,
no upstream safety stock whatsoever:

| upstream target | customer fill | inventory |
|---|---|---|
| 99% | 99.500% | €9.16M |
| 95% | 99.500% | €8.05M |
| 90% | 99.500% | €7.46M |
| 70% | 99.491% | €6.24M |
| **50% (none at all)** | **99.449%** | **€5.37M** |

**Removing every euro of upstream safety stock costs 0.05 percentage points of
customer fill rate and releases €3.8M.**

Two reasons it works, and both generalise:

1. Upstream stages are already protected by **cycle and lot-size stock**, which
   is several times larger than their safety stock and which no safety-stock
   formula accounts for. Cutting the safety stock removes a slice of a buffer
   that was never the whole buffer.
2. The **customer-facing buffer absorbs what gets through**. Buffering once,
   where it faces the customer, beats buffering at every stage in the chain.

**This means the milestone 4 conclusion was wrong.** A `DC_BUFFERED` policy —
the entire buffer at the DCs, nothing upstream — costs €5.03M at the company's
current service level against the guaranteed-service optimum's €6.60M, and at
1.5x scaling it delivers *better* service than the GSM answer (99.86% vs 99.71%,
worst replication 99.70% vs 99.48%) for 26% less inventory. It dominates on both
dimensions.

**Why the guaranteed-service model loses.** GSM requires every stage to honour
its quoted service time at the full confidence level. That forbids the cheapest
structure available: a stage quoting immediate service, usually making it on
cycle stock alone, with the rare miss absorbed by the buffer downstream. GSM has
no way to express "usually" — a stage either guarantees, and pays for full
coverage, or quotes a longer service time and pushes the coverage downstream. It
cannot pool risk across stages, so it over-protects. This is the textbook
guaranteed-service versus stochastic-service distinction, and here it costs 24%.

**The honest recommendation is therefore not "run the GSM output".** It is:
concentrate the buffer at the customer-facing echelon; hold no safety stock
upstream; and be aware that this shifts 6% of internal delivery promises into
misses that customers never see but plant managers do. The inventory arithmetic
does not price the expediting and firefighting that follows, and the write-up
says so.

GSM keeps its place in the story as the tool that found the *structure* — the
two decoupling points, the postponement argument — and as an honest illustration
that a respected model can be beaten by a simpler policy once you simulate
instead of assume. That is a better case study than one where the sophisticated
method wins.

### What milestone 6 actually produced

Eleven tables in `data/processed/`, as parquet and CSV, committed so a cloned
repo opens in Power BI without running anything first. `docs/star_schema.md` is
the data dictionary.

**`dim_node` is the workhorse, not `dim_material`.** Inventory questions are
asked about a material *at a location*, so that combination is the grain people
slice by. It carries the material and plant attributes denormalised so no visual
has to traverse two relationships to show a product name; `dim_material` and
`dim_plant` remain as conformed dimensions for anyone who wants them.

**The output that is not for a dashboard.** `export_eisbe_recommendation.csv` is
the worklist: one row per material/plant, the value in MARC now, the value
proposed, the money attached, and the 18-character MATNR to paste into SAP. A
study that stops at a percentage has not finished the job.

**A design error the tests caught.** The worklist was first ranked purely by euro
saved, which buried the fifteen blank customer-facing safety stocks at the
bottom — the very records that cap the network's service level and that step 1
of the recommended approach says to fix first. It now sorts by action group and
then by value, and `value_rank` is kept as a separate column for anyone who
prefers to work it the other way.

**The nuance the worklist has to preserve.** Of the 36 records with no safety
stock, only 15 are a problem: they sit at DCs and need a value. The other 21 are
upstream, where blank is the right answer. Reporting "36 data-quality defects"
would add stock in 21 places that do not need it — precisely the mistake this
study exists to prevent — so the two groups get different action labels.

### Holding cost by echelon: a gap that had to be closed

Raised as a question -- *what does it cost to store at each echelon? It should
be cheaper centrally than at the customer* -- and the model had no answer,
because it used a single flat 18% of value everywhere. Worse, the optimiser did
not use even that: it minimised inventory **value**, which implicitly assumes a
euro held at a DC and a euro held at the concentrate plant are the same
liability.

They are not, and the dominant effect is **value density** rather than rent.
Storage is charged per pallet position. A pallet of finished 1-litre bottles
holds ~700 litres worth a few hundred euro; a pallet-equivalent of concentrate
holds ~1000 litres worth tens of thousands. Per euro of stock, finished goods
cost one to two orders of magnitude more to store.

`src/holding_cost.py` now models it as three separate components:

    capital rate x value        the same everywhere (8%)
  + storage per pallet / units per pallet   form and location
  + obsolescence rate x value  form only (concentrate 1%, FG 4%, packaging 2%)

The resulting rates:

| echelon | material | implied annual rate |
|---|---|---|
| Central | concentrate | **9.3%** |
| Bottling | concentrate | 9.5% |
| Bottling | finished goods | 32.3% |
| Bottling | packaging | 21.3% |
| **DC** | **finished goods** | **41.2%** |

A 4.4x spread that the flat 18% was splitting the difference on, getting both
ends wrong. For finished goods at a DC the largest single component is storage
(EUR 2.40 per case per year), not the cost of capital -- so no amount of
interest-rate discussion changes the answer.

**What it changed.** The guaranteed-service optimiser now minimises annual
holding cost rather than capital, and its recommendation moved accordingly:
buffer shifted out of finished goods at the DCs (EUR 2.15M to EUR 1.39M) and
into concentrate at the bottling plants (EUR 1.60M to EUR 2.40M), with the
plants decoupling instead of making to order. Exactly the direction the question
predicted.

**What it did not change.** The DC-buffered policy still wins, but by less: its
advantage narrows from **-41% on capital to -33% on holding cost**, because the
stock it strips out upstream is the cheap-to-hold stock. Measured properly:

| policy | fill rate | capital | holding p.a. |
|---|---|---|---|
| as-is | 98.80% | EUR 10.62M | EUR 2.71M |
| best flat single-echelon | 99.50% | EUR 9.16M | EUR 2.42M |
| guaranteed-service | 99.64% | EUR 8.09M | EUR 2.31M |
| **DC-buffered** | 99.45% | **EUR 5.37M** | **EUR 1.61M** |

Both measures are now reported everywhere, because they answer different
questions: capital employed is what a CFO frees up, annual holding cost is what
the business stops spending.

**A test now pins the point of all this**: capital and holding cost must rank
the policies differently. If they ever agree perfectly, the cost model has
stopped doing anything.

### Why upstream safety stock cannot protect the customer

The mechanism behind the sweep above, raised as an argument and then tested.

**The claim:** by the time a DC is short because demand ran hot, its
replenishment lead time has already elapsed. Nothing upstream can be sent that
arrives in time. So upstream safety stock cannot protect the customer service
level at all — it can only affect what happens afterwards.

**The evidence.** A DC stockout lasts **1.3 days** on average against a DC
replenishment lead time of **3.1 days**. Shortages end when the delivery that
was *already in transit* arrives, not because anyone upstream reacted. The claim
is correct.

**One refinement, from the data.** Stripping upstream safety stock entirely
raises stockout *events* by 7.7% and stockout *duration* by only 2.2%. Pure
"recovery only" would have predicted the opposite split. The extra events are a
second-order effect: a late upstream delivery leaves the DC's inventory position
lower than planned, so a demand spike a lead time *later* — one the DC would
otherwise have absorbed — now causes a shortage. Upstream stock does prevent
some stockouts, but with a lead-time lag rather than instantaneously, and the
magnitude is about six extra stockout events a year across a hundred DC nodes.

**Who actually holds what.** Worth being concrete, because the objection is
usually framed as "you are pushing inventory onto my DC":

| echelon | as-is | guaranteed-service | DC-buffered |
|---|---|---|---|
| DC | €1.90M | €3.17M | €1.96M |
| Bottling | €6.51M | €4.08M | €2.75M |
| Central | €2.22M | €0.67M | €0.66M |
| **Total** | **€10.62M** | **€7.93M** | **€5.37M** |

The DC-buffered policy asks the DCs for **2.9% more** — effectively nothing. The
entire €5.3M comes out upstream (−61%). It is the *guaranteed-service* answer
that loads the DCs, by 67%. So the regional manager is not being asked to
absorb anything; the plant is being asked to give up a buffer and, with it, 6%
of its internal delivery dates.

**The dependency this rests on, tested.** Upstream survives without safety stock
because it is protected by cycle stock, and cycle stock comes from the lot size.
Shrinking lot sizes — normally a sensible initiative — erodes that protection:

| lot size | DC-buffered fill | flat-target fill | gap |
|---|---|---|---|
| 100% | 99.449% | 99.500% | 0.05 pt |
| 50% | 99.123% | 99.234% | 0.11 pt |
| 25% | 98.808% | 99.004% | 0.20 pt |

The gap widens but stays small, and the DC-buffered policy remains roughly half
the inventory throughout. The conclusion is robust; the margin is not infinite,
and a lot-size reduction programme running in parallel would need re-checking.

### What milestone 5 actually produced

**The validation stands up.** An engine written separately from the generator,
driven by bootstrapped history rather than the generator's demand model,
reproduces the observed as-is inventory to within 2%. Everything below rests on
that.

**Headline: about €4.0M released at unchanged service.** At the 98.8% fill rate
the company achieves today, the multi-echelon policy needs €6.6M against the
€10.6M currently held.

**I was wrong about the judgement profile, and the write-up now says so.**
Milestones 3 and 4 both argued that planning a DC at 99% while planning its
supplier at 95% would show up as a service failure once simulated. It does not.
The judgement profile delivers 99.50%, the same as the flat single-echelon
policy, and misses 0.06% of its internal promises.

The reason is worth carrying into the case study, because it is a genuinely
useful piece of domain knowledge: **a service level inside a safety-stock formula
is not the service level a stage achieves.** The formula sizes only the safety
stock; the stage also carries cycle stock and lot-size stock, often several
times more, and that inventory protects it too. Dropping the nominal target from
99% to 95% removes a slice of a buffer that was never the whole buffer.

So the argument for multi-echelon cannot rest on the judgement profile
collapsing. The real argument is quantitative and comes from the efficient
frontier: **the advantage grows with the service target** — within 1% of the
hand-tuned profile at 98.8%, 5.8% cheaper at 99.5%, wider above that. The model
earns its keep where targets are ambitious.

**The best finding in the project, and it was not planned.** The as-is
distribution has a service ceiling money cannot lift: at three times its current
safety stock it reaches 99.4%, and at twelve times — nearly €80M — it is still
99.4%. The 36 records with no maintained safety stock never gain protection
however much is added elsewhere. That reframes the client conversation from
"you hold too much stock" to "your stock is in the wrong places, and no budget
fixes that". It belongs in the case study and probably in LinkedIn post 3.

**Three engine bugs, all of which produced plausible output:**

1. Shipments were pooled per supplier rather than tracked per customer, so a
   supplier with three customers shipped the same units three times.
2. An order placed on a day when the supplier quoted a zero service time could
   never be filled, because despatch ran before ordering in the daily loop.
3. A customer's `on_order` was credited when the supplier *shipped* rather than
   when the order was *placed*, so during a quoted service time the stage saw
   nothing on order and re-ordered at every review. This inflated the
   multi-echelon policies by roughly a factor of two and left the single-echelon
   ones untouched — the kind of asymmetric error that would have quietly
   reversed the conclusion.

What caught all three was the cross-check against the generator's observed
inventory. It is now a test.

**A design decision worth recording: the efficient frontier.** Comparing
policies at their own operating points compares cost and service at once.
Scaling every safety stock in a policy by a constant preserves its shape while
sliding it along the service curve, so the policies can be read off at equal
service. That turned an ambiguous result into a clear one, and it is the chart
that should lead the case study.

### What milestone 4 actually produced

**The result, stated as it came out.** Multi-echelon optimisation reaches
**€3.59M** of safety stock against €6.30M maintained today — a 43% reduction at
an unchanged 99% customer commitment, roughly €2.7M of working capital once
cycle stock is included. Against the best *flat* single-echelon policy (€4.85M)
it saves 26%.

**Against the judgement profile (€3.61M) it saves nothing.** On cost the two are
within half a percent. That is the honest headline and it changes what the case
study argues: not "multi-echelon is cheaper", but "multi-echelon is the only one
of the two whose service claim survives contact with a simulation". Milestone 5
decides it. If the judgement profile does deliver 99%, the model is
unnecessary — and the project should say so.

**The recommended structure is postponement**, derived rather than assumed: the
concentrate plant and the bottling lines make to order and hold nothing;
concentrate at the bottling plants and finished goods at the DCs are the two
decoupling points. Stock sits where it is cheapest and most flexible, and where
it faces the customer — never half-finished in between. This is a genuinely
sellable slide.

**Two bugs worth recording**, both of which produced plausible-looking output:

1. The 46 packaging stages were left disconnected — no supplier, no customers —
   so the optimiser gave them a full service time and no stock, as though
   nothing consumed them. They are now pinned to a zero service time, which is
   also what keeps the network a tree (a preform is shared by every family in
   its bottle size, so linking it to each parent would create cycles).
   `packaging_decoupling_margin()` checks the pinning is economically right
   rather than merely convenient: buffering packaging is ~250x cheaper than
   covering the same delay in finished goods.
2. The lead-time variance term did not vanish when a stage fully decoupled, so
   a make-to-order stage was charged for a buffer it does not hold. It is now
   scaled by the share of the pipeline the stage actually covers.

Neither was visible in the totals. What caught them was a brute-force check of
the dynamic programme against fixed policies, now a parametrised test.

**Two variants are reported, on purpose.** `GSM_ORDER_SIGMA` (€3.75M) uses the
order stream each stage sees today and can be implemented by writing new EISBE
values into SAP. `GSM_POOLED_SIGMA` (€3.59M) uses end-customer demand aggregated
through the network, which requires the planning process to change. Quoting the
lower number without that distinction is how implementation projects end up
failing.

**The main limitation is capacity.** Nothing in the formulation knows about
changeover times, minimum run lengths or line utilisation, so "hold no finished
goods at the bottling plant" may be unexecutable. The figure is an upper bound
on what is achievable, and the write-up says so.

### Service levels: the one assumption everything rests on

Settled before milestone 4, at your prompting, and worth recording because it
was a genuine flaw.

`AS_IS_SERVICE_LEVEL` was doing two unrelated jobs: deriving the legacy `EISBE`
values in the generator, *and* setting the planning target in the baseline. At
the same time the milestone-4 target dict had the DCs at 98%. Baseline and
multi-echelon would therefore have been compared **at different customer service
levels**, which would have made every euro of reported saving unattributable —
the exact objection any experienced buyer raises first.

Now:

- `CUSTOMER_SERVICE_LEVEL = 0.99` is the commitment. It is pinned at the DCs in
  every scenario, baseline and optimised, and a test asserts the two cannot
  drift apart. It is a constraint, not a lever.
- The baseline applies it at **every** echelon, because single-echelon planning
  has no mechanism to trade one location off against another — that limitation
  is precisely what multi-echelon exists to remove, so the baseline has to
  actually exhibit it.
- In milestone 4 the DC figure stays pinned and the **upstream levels become
  decision variables** that the optimiser derives.
- `LEGACY_SERVICE_LEVEL_ASSUMPTION = 0.975` is kept separate: what the safety
  stocks currently in MARC were originally calculated against, before the
  commitment was raised. The gap is a finding, not an inconsistency.
- 99% is a **cycle** service level; the realised **fill rate** is higher (~99.4%).
  Milestone 5 measures the fill rate, which is the number a customer recognises.

**The fifth rung, built.** The obvious objection to any multi-echelon result is
"you could just lower the upstream targets in the baseline too". Rather than
argue, the ladder now contains that policy: `JUDGEMENT_PROFILE` keeps the DCs
pinned at 99% and lowers the bottling plants to 95% and the concentrate plant to
90%, on the best available variability estimate. It reaches **€3.61M** — the
cheapest policy in the study, 43% below what is maintained today.

Its DC safety stock is identical to the rung above it *to the euro*, which is
the structural proof that the commitment is genuinely pinned: the entire saving
comes from upstream.

And it is built on a contradiction. It plans a DC at 99% while planning the
plant that supplies it at 95% — the first calculation assumes replenishment
arrives on time, the second decides that one order in twenty will not. The
single-echelon formula has no term for the service its own supplier provides,
so the shortfall never appears in the arithmetic; it appears in what the
customer receives.

This sets up the rest of the project cleanly:

- **milestone 4 must beat €3.61M on cost**, not the €4.85M flat-target figure;
- **milestone 5 must measure this rung's realised fill rate.** If it really does
  deliver 99% to customers, it wins and the model is unnecessary. If it does
  not, the cost comparison was never valid — and demonstrating that is far more
  convincing than refusing to compute the number.

Deciding this before milestone 4 rather than after means the optimiser is being
built against an honest target.

### What milestone 3 actually produced

Built as planned, with one deliberate escalation of scope.

**The baseline became a ladder of four rungs, not one.** The plan called for the
textbook formula plus the maintained EISBE. Comparing multi-echelon against
either of those alone would have been a rigged fight: most of the win would come
from arithmetic any competent single-echelon analysis would also find. So the
ladder adds two more rungs — measured lead-time variance, and variability
measured over the real protection interval — and **milestone 4 reports against
the top rung**, which is the strongest thing achievable without ever looking at
the network.

That decision costs the headline number and buys the case study its
credibility. It is worth stating explicitly in the write-up.

**Findings:**

1. **23% of current safety stock is recoverable with no network modelling at
   all** (€6.30M → €4.85M). Genuinely useful, and the honest thing to lead with
   when a client's real problem is master data rather than method. Note that
   applying the textbook formula *alone* saves nothing at a 99% commitment —
   it prescribes slightly more than is already maintained. The inputs, not the
   formula, are where the money is.
2. **Cycle stock (€3.57M) is untouched by any safety-stock work.** Worth saying
   to a client who expects an inventory project to halve the warehouse; it is
   set by review periods and lot sizes, and needs a different conversation.
3. **The as-is is not a policy but an accumulation.** Implied service levels run
   from below 80% to above 99.9% under a stated flat 97.5%. This is the best
   slide for a first client meeting, because it requires them to accept no model
   — only their own master data.
4. Doing the arithmetic properly **adds** stock at the DCs (+48%) while cutting
   it upstream by a third. A method that only ever removes stock is cutting, not
   optimising — and saying so protects against the obvious objection.

**A modelling error worth recording.** The first cut of the inventory model
reconciled 17% below the observed as-is. The cause was a missing term: average
stock under periodic review with lot rounding is `SS + μR/2 + Q/2`, and only
`Q/2` was there. With both terms the DC figure lands within 2%, which is what
validates the model. Upstream a ~6% gap remains, because lumpy order streams
overshoot the order-up-to level more than the closed form allows for. That
residual is one-directional, applies equally to every rung, and is reported in
the output rather than buried — milestone 5 settles absolute levels by
simulation anyway.

**Also found:** three materials sit in the material master with no goods
movements at all. Dead master data, now reported by the extract as the mirror of
the orphan-movement check.

**Notebook numbering settled:** one notebook per milestone from here —
03 baseline, 04 multi-echelon, 05 validation.

### What milestone 2 actually produced

Built as planned, plus one deviation and three findings worth carrying forward.

**Deviation: the notebooks renumber.** Milestone 2's analysis is substantial
enough to stand on its own, so it became `02_demand_and_lead_times.ipynb`. The
method walkthrough shifts to notebook 03 and results/validation to 04.

**The extract had to grow to answer the lead-time question.** A goods receipt
for a stock transfer and one from production are both movement type `101` --
only the document reference distinguishes them. And a movement says when stock
*arrived*, never when it was ordered. So the generator now emits EKKO/EKPO/EKET
(purchasing) and AFKO (production orders), and `MSEG` carries `EBELN`/`AUFNR`.
This is what a real lead-time analysis actually requires, and skipping it would
have meant asserting lead-time variance rather than measuring it.

**Three findings, in descending order of how much they help sell the project:**

1. **The square-root rule is biased in opposite directions by echelon.**
   Measured against real variability over each node's protection interval, it
   *understates* by a third at the DCs (ratio 0.66) and *overstates* by about
   half upstream (1.49 at bottling, 1.38 at the central plant). The causes are
   different and both real: demand at the DCs is positively autocorrelated
   (promotions, seasons run for weeks), while upstream order streams are
   negatively autocorrelated (a full lot today means nothing next week). **No
   service-level setting can fix a bias that changes sign between echelons.**
   This is the strongest argument the project has for a network-wide method, and
   it is made entirely with the client's own data, before any optimiser runs.
   It should probably lead LinkedIn post 3.
2. **The bullwhip, measured rather than asserted.** 85% of customer-facing nodes
   have continuous demand; *zero* upstream nodes do. The intermittency the
   plants hold stock against is manufactured by the DCs' own batch ordering.
3. **Lead-time variability exists nowhere in SAP** but is worth ~€0.86M of
   buffer; and the five material/plant records with no maintained lead time at
   all turn out to have the *longest* real ones (14-28 days), planned as if
   replenishment were instant.

One honest negative worth keeping: replacing raw variability with naive
forecast error only removes ~14% of the buffer on strongly seasonal items, and
slightly *increases* it on flat ones. A trailing average chases noise when there
is no pattern. This is the natural home for the thesis forecasting work in v2 --
and a reminder not to oversell it in v1.

### What milestone 1 actually produced

Built as planned, with three deviations worth recording:

- **5 DCs, not 6** (3000–3004), so the network lands on exactly 10 stocking
  locations as specified. One of them, Graz, opens mid-history on 2024-07-01 —
  a location whose demand history simply starts later, which the statistics in
  milestone 2 must not read as low demand.
- **The generator simulates rather than fabricates.** Movement history is the
  output of running the network under the as-is policy: orders, shipments,
  production releases, component consumption. Upstream demand is genuinely
  derived from downstream ordering, so the bullwhip effect is real rather than
  asserted. This costs more than generating movements directly and is worth it —
  every number downstream now hangs together.
- **An extra finding, not in the plan: ERP demand history is censored.** Demand
  that could not be served never becomes a goods movement, so the history sits
  ~1.8% below true demand at the DCs (it scales with the miss rate, so it is
  worse wherever service is worse). This is a property of every ERP system, not of this dataset. It is
  now asserted by a test, documented in `docs/data_quality.md`, and belongs in
  the limitations section and probably in LinkedIn post 2.

Headline figures the case study can quote: **€10.4M** average inventory value
under the as-is policy at a **97.2%** realised fill rate; **36 of 226** stocking
nodes carry no maintained safety stock at all.

---

## 7. Honesty guardrails

These are non-negotiable if the project is to survive contact with a competent
buyer:

- README states plainly, above the fold, that data is synthetic and why.
- No claimed client, no claimed real-world savings. The number is framed as
  *"on this modelled network"*.
- `docs/assumptions_and_limitations.md` lists what the model does **not** do:
  no capacity constraints, no batching/MOQ, normal demand assumption at
  aggregate level, guaranteed-service assumes demand bounded by the service
  time, no multi-sourcing, no correlated demand across locations.

Publishing the limitations section is a differentiator. Most portfolio projects
in this space overclaim, and buyers who have been through a failed MEIO
implementation will notice immediately.

---

## 8. Decisions

Settled:

1. **Repo language English, case study and explainer in both EN and DE.** Upwork
   is international; LinkedIn for you is likely DACH.
2. **Beverage/concentrate industry**, continuing your existing sketch, rather
   than a generic retail network. Specific enough to feel real, and maps onto
   process-manufacturing clients.
3. **Guaranteed-service over stochastic-service model.** GSM is tractable, is
   what the commercial tools (o9, Kinaxis, SAP IBP) actually implement, and is
   therefore the more relevant thing to demonstrate.
4. **Simulation validation is in scope, not optional.** Highest-value
   credibility element, cheap relative to its impact.
5. **ML demand forecasting deliberately out of scope** for v1 — it would dilute
   the inventory message. Obvious v2 extension (feed forecast error into σ
   instead of historical σ), flagged as such at the end of the README, which
   also signals your thesis work without cluttering the story.
6. **Network sized to €8–12M baseline inventory value** → €1.5–3M headline.
7. **Streamlit scenario tool included** as milestone 9, after publication.
8. **Repo private until milestone 8**, then made public.
9. **Plain-language explainer** is a first-class deliverable (§2), reused across
   README, PDF, PBIX and Streamlit. **Rewritten after milestone 5** against the
   actual findings: the headline is now "placement, not quantity", and two
   claims from the original draft were dropped because the project disproved
   them. An explainer written before the analysis is a hypothesis; this one is
   a result.
10. **LinkedIn rollout is a short series**, not a single launch post (§9) —
    now five posts, reordered around the findings rather than the plan.

No open questions remain. Ready to start on milestone 1 when you say so.

---

## 9. LinkedIn rollout — 5-post series

> **Revised after milestones 1–5.** The original post 3 was going to be *"the
> model told me to hold more stock"*, which the project then disproved. The
> series now follows the findings.

Rationale for a series over one post: a single "here is my project" post reads
as self-promotion and dies in a day. A series reads as expertise, gives the
algorithm five chances to find your audience, and lets you start posting
**during** the build — post 1 needs nothing but the explainer.

Each post stands alone (assume nobody read the last one) but ends pointing
forward. Cadence: one post per week, Tuesday or Wednesday morning.

| # | Post | Needs | Core content | Call to action |
|---|---|---|---|---|
| 1 | **"Too much stock, and you still run out"** | nothing | The symptom everyone recognises, and why it is a placement problem rather than a quantity one. The `main.py` worked example: 180 → 166 → 136 units. No mention of your project. | "Does this match what you see?" — pure discussion bait |
| 2 | **"What a lead-time analysis actually needs from SAP"** | milestones 1–2 | `MARC-EISBE`, `PLIFZ`, `MSEG` movement types, and the point most people miss: a goods movement says when stock *arrived*, never when it was ordered, so you need `EKKO`/`EKPO`/`EKET` and `AFKO` too. Plus the mess — unmaintained safety stocks, movement types nobody filters. **This is the post that signals *SAP*, not just supply chain.** | "Which of these is a mess in your system?" |
| 3 | **"You cannot buy your way to 99.5% service"** | milestone 5 | The service-ceiling chart. Three times the safety stock reaches 99.4%. Twelve times — €80M — is still 99.4%, because a sixth of the records carry no safety stock and multiplying zero changes nothing. **The strongest post of the five**, because it needs no model, only their own master data. | Link to the now-public repo |
| 4 | **"I ran the textbook method against a simple one. The simple one won."** | milestone 5 | The bake-off: guaranteed-service multi-echelon optimisation beaten by concentrating the buffer at the customer, by ~25% on a like-for-like simulation — and *why* (the model cannot represent a stage that usually keeps its promise). Ends with the trade nobody mentions: 6% of internal delivery dates missed. | "Has a model ever lost to a rule of thumb in your work?" |
| 5 | **"The full case study"** | milestones 7–9 | Power BI screenshots, the €-headline (€10.6M → €5.4M at unchanged service), the limitations stated openly, links to repo + live Streamlit tool. | "I do this as a freelancer — DM me" |

Notes:

- **Posts 1–2 carry no link.** Value first, no ask. Post 3 publishes the day the
  repo goes public (milestone 8) so the link works.
- **Post 4 is the differentiator and the riskiest to write well.** Publishing a
  result where your own sophisticated method lost is unusual, and it is exactly
  what makes the rest credible to a buyer who has been sold an optimisation
  before. Write it as a finding, not as a confession — the value is in
  explaining *why* it lost, which demonstrates you understand the model rather
  than just running it.
- **Post 3 is the one to boost if you only push one.** It requires the reader to
  accept nothing of yours — only their own master data — and it reframes the
  question from "how much more stock" to "why does more not help".
- The limitations go in post 5, not hidden. Being the person who publishes what
  their model cannot do is the whole positioning.
- The same five posts work in German for a DACH audience. Post the German
  version if that is your actual market, not both — it splits engagement.
- The Upwork portfolio item is assembled once after post 5, from the case study
  PDF, three PBIX screenshots and the Streamlit link.
