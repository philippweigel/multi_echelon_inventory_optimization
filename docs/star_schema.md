# The BI model

Everything in `data/processed/` is written by `src/build_star_schema.py` and is
what the Power BI report and the Streamlit app read. Both parquet and CSV are
produced; the CSV is there so anyone can open a table without a Python
environment, and because the worklist gets handed to a planner.

---

## The model

```
                    ┌───────────────┐
                    │   dim_date    │
                    └───────┬───────┘
                            │
   ┌───────────────┐  ┌─────┴──────────────┐  ┌───────────────┐
   │  dim_policy   ├──┤  fact_demand_daily │  │ dim_material  │
   │               │  └────────────────────┘  └───────┬───────┘
   │               │  ┌────────────────────┐          │
   │               ├──┤   fact_policy      │          │
   │               │  └────────────────────┘  ┌───────┴───────┐
   │               │  ┌────────────────────┐  │   dim_node    │
   │               ├──┤  fact_simulation   ├──┤               │
   │               │  └────────────────────┘  └───────┬───────┘
   │               │  ┌────────────────────┐          │
   │               ├──┤ fact_service_curve │  ┌───────┴───────┐
   └───────────────┘  └────────────────────┘  │   dim_plant   │
                                              └───────────────┘
```

All relationships are one-to-many, single direction, from dimension to fact.

`dim_node` is the workhorse. Inventory questions are asked about a material *at
a location* — "how much cola do we hold in Köln" — so the material/plant
combination is the grain people slice by. It carries the material and plant
attributes denormalised, so a visual never has to traverse two relationships to
show a product name. `dim_material` and `dim_plant` remain available as
conformed dimensions for anyone who wants to slice across locations or across
the portfolio.

---

## Dimensions

### `dim_date` — 731 rows

One row per calendar day of the history window. Mark it as the date table in
Power BI.

| Column | Notes |
|---|---|
| `date_key` | `YYYYMMDD` integer, joins to every fact |
| `date`, `year`, `quarter`, `month_number`, `month_name`, `year_month`, `iso_week` | standard calendar attributes |
| `day_of_week`, `day_name` | Monday = 0 |
| `is_working_day` | **Monday–Friday.** Weekend zeros are the calendar, not the demand — every demand statistic in this study is computed on working days only |

### `dim_plant` — 10 rows

| Column | Notes |
|---|---|
| `plant_key` | surrogate |
| `werks` | SAP plant code |
| `plant_name`, `city`, `country` | |
| `echelon`, `echelon_label` | `CENTRAL` / `BOTTLING` / `DC` |
| `echelon_order` | 1 → 3, so charts sort upstream to downstream rather than alphabetically |
| `serves_customers` | true only at the DCs |

### `dim_material` — 60 rows

| Column | Notes |
|---|---|
| `material_key` | surrogate |
| `matnr` | material number as displayed |
| `matnr_sap` | 18-character ALPHA-padded form, for matching against a raw extract |
| `mtart` | `ROH` / `HALB` / `FERT` |
| `material_kind`, `material_kind_label` | Packaging / Concentrate / Finished beverage |
| `name_de`, `name_en`, `matkl`, `meins` | |

### `dim_policy` — 8 rows

One row per way of planning the network.

| Column | Notes |
|---|---|
| `policy_key` | surrogate |
| `policy_code` | the identifier used everywhere in the codebase |
| `policy_label` | for display |
| `policy_family` | Current state / Single echelon / Placement / Multi echelon |
| `policy_order` | sorts from current state through to the multi-echelon variants |
| `policy_description` | one sentence, suitable for a tooltip |
| `is_current_state` | exactly one row — `AS_MAINTAINED` |
| `is_recommended` | exactly one row — `DC_BUFFERED` |
| `scenario_label` | the short business-facing name; use this on headline visuals instead of `policy_label` |
| `scenario_order` | sort-by column for `scenario_label` |
| `scenario_change` | one phrase naming what changes — good as a tooltip or chart subtitle |
| `is_headline` | **exactly three rows.** Filter the summary pages on this |

#### Why three scenarios and not eight

Eight policies is a research result, not a presentation. A stakeholder shown
eight options asks *"which one are you recommending?"* before asking anything
about inventory, so three carry the argument and the rest become supporting
evidence:

| `scenario_order` | `scenario_label` | What changes |
|---|---|---|
| 1 | Today | Every location planned on its own, by hand |
| 2 | Single-echelon, done properly | Measured inputs — still one location at a time |
| 3 | **Network placement** | The network decides where the buffer sits |

The middle rung matters. Without it the story is "we changed everything at
once"; with it the reader sees what doing the arithmetic properly is worth, and
then what placement is worth on top of that.

The recommended scenario is deliberately called a *network placement* rather
than a multi-echelon optimisation. Calling it multi-echelon would be defensible
— you can only reach "hold nothing upstream" by reasoning across echelons — but
it is not the guaranteed-service algorithm, and that algorithm **lost** the
comparison. Blurring the two would recommend the wrong policy and leave about
€1.5M on the table.

The five non-headline policies stay in the model. "We ran the textbook
multi-echelon method and a simpler placement rule beat it" is the most
trust-building sentence in the study — it just belongs on a detail page rather
than in the headline.

### `dim_node` — 226 rows

One row per material at a location. The primary slicer.

| Column group | Columns |
|---|---|
| Keys | `node_key`, `material_key`, `plant_key`, `matnr`, `werks` |
| Labels | `node_label`, `name_de`, `name_en`, `plant_name`, `city`, `echelon_label`, `material_kind_label` |
| Segmentation | `demand_class` (Syntetos-Boylan), `abc`, `xyz`, `abc_xyz` |
| Demand | `mean_calendar_day`, `sigma_calendar_day`, `sigma_lt_empirical`, `adi`, `cv_working_day`, `zero_day_share`, `total_value_eur` |
| Supply | `planned_lt_days`, `lt_actual_mean`, `lt_actual_std`, `review_days`, `protection_interval_days` |
| Master data | `eisbe`, `bstrf`, `dismm`, `disls`, `beskz` |
| Cost | `price_eur`, `holding_cost_unit_year`, `holding_rate_implied`, `units_per_pallet`, and the three cost components |
| Quality flags | `safety_stock_maintained`, `lead_time_maintained`, `lt_imputed` |

The two flags are worth a slicer of their own: they identify the records that
cap the network's service level.

---

## Facts

### `fact_demand_daily` — ~158k rows

Grain: **node × day.** Actual goods issues, cleaned.
`demand_qty`, `demand_value_eur`, `is_working_day`.

### `fact_policy` — 1,808 rows

Grain: **policy × node.** What each policy *prescribes*, before contact with
reality.

`safety_stock`, `cycle_stock`, `avg_inventory` and their euro equivalents,
`holding_cost_eur_year`, `service_level_target`, `service_time_days`,
`net_replenishment_days`.

Cycle stock is identical under every policy — it is set by review periods and
lot sizes, not by how much uncertainty is buffered. That is worth showing on the
report rather than hiding, because it is the part an inventory project cannot
touch.

### `fact_simulation` — 1,356 rows

Grain: **policy × node.** What each policy *delivered* when it was simulated
against 64 replications of bootstrapped demand.

`avg_on_hand`, `avg_on_hand_eur`, `holding_cost_eur_year`, `fill_rate`,
`stockout_days`, `stockout_events`.

`fill_rate` is populated only at the customer-facing nodes — it is a customer
measure and does not mean anything upstream.

### `fact_service_curve` — 42 rows

Grain: **policy × safety multiplier.** The service/inventory curve traced by
scaling each policy's safety stock.

This is the table behind the most important chart in the study: read every
policy at the *same* fill rate and the difference in inventory is attributable
to placement alone.

### `fact_upstream_sweep` — 8 rows

Grain: **upstream service level.** The customer commitment held fixed while the
upstream target is swept from 99% down to 50% — no upstream safety stock at all.

Also the table the Streamlit app reads for fill rates. The app recomputes euros
live but cannot recompute service, so it interpolates between these eight
simulated points and clamps rather than extrapolating beyond them.

### `fact_service_ceiling` — 6 rows

Grain: **safety-stock multiplier, as-is policy only.** Today's maintained safety
stock scaled to 1×, 2.2×, 3×, 5×, 8× and 12×, and simulated at each.

Separate from `fact_service_curve` because it answers a different question and
needs a different range. The curve stops at 2.2×, which is where the
equal-service comparisons live; this table runs out to roughly €80M, far past
anything a business would consider, in order to establish that the fill rate
**stops** rather than merely flattens — 99.4079% at 5×, 8× and 12×, identical to
seven digits.

Only the as-is policy is swept. The other policies have no coverage gap, so
there is no ceiling to demonstrate.

| Column | Notes |
|---|---|
| `policy` | always `AS_MAINTAINED`; kept so the grain is self-describing |
| `safety_multiplier` | what today's safety stock is multiplied by |
| `fill_rate` | simulated customer fill rate |
| `inventory_eur` | average on-hand value across replications |
| `holding_cost_eur_year` | what holding that costs |

---

## `export_eisbe_recommendation` — 226 rows

Not a fact table. This is the worklist a planner acts on: one row per
material/plant, the value in `MARC-EISBE` now, the value proposed, and the money
attached to the change.

| Column | Notes |
|---|---|
| `priority` | the order to work the list in |
| `action_order` | 1 = lifts the service ceiling, 2 = reductions, 3 = increases, 4 = no action |
| `value_rank` | pure money ranking, for anyone who prefers to work it that way |
| `matnr`, `matnr_sap`, `werks` | `matnr_sap` is the 18-character form to paste into SAP |
| `eisbe_current` | reconciles exactly with `MARC` — a test asserts it |
| `eisbe_recommended` | under the recommended policy |
| `eisbe_alternative` | under the guaranteed-service policy, for comparison |
| `change_units`, `change_eur`, `holding_cost_change_eur_year` | |
| `days_of_cover_now`, `days_of_cover_recommended` | the sanity check a planner will actually apply |
| `action` | see below |
| `is_unmaintained_today`, `lead_time_maintained` | master-data flags |

### Why the list is ordered the way it is

Ranking by euro alone puts the most urgent records last. The blank safety stocks
at customer-facing locations carry almost no money, and they are what cap the
network's service level — no reduction elsewhere is safe until they are set. So
the list opens with them, and everything after is ordered by what it is worth.

| `action` | Records | Meaning |
|---|---|---|
| `SET - blank today, buffer needed` | 15 | No safety stock at a DC. **Do these first** — they lift the service ceiling. |
| `REMOVE - buffer moves downstream` | 105 | Upstream buffer no longer needed; the demand risk is covered at the customer. |
| `REDUCE` | 26 | Over-buffered against measured variability. |
| `INCREASE` | 53 | Under-buffered — mostly DCs, which the square-root rule had understated. |
| `NO CHANGE` | 6 | Within 5% of the recommendation. |
| `CONFIRM - blank today, none needed` | 21 | Blank upstream, and correctly so. Worth confirming rather than "fixing". |

The last row matters. Of the 36 records with no safety stock, only 15 are a
problem. Treating all 36 as a data-quality defect would add stock in 21 places
that do not need it — which is exactly the mistake the study exists to prevent.
