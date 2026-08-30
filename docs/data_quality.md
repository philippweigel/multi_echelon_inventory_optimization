# Data quality: what the extract layer has to survive

The raw files in `data/raw/` are synthetic, but their defects are not invented.
Each one below is something that shows up in real SAP extracts, and each is
handled explicitly in `src/extract.py` rather than absorbed silently.

The machine-generated counterpart to this document is
`data/interim/data_quality_report.md`, produced on every run. This file explains
*why* each item matters; that one reports *how many* were found this time.

---

## The defects, and what each one costs if missed

### 1. Material numbers do not join (ALPHA conversion)

`MARA` stores `30000013`. `MARC` and `MSEG` store `000000000030000013`. SAP pads
purely numeric material numbers to 18 characters on the database, and unpads them
for display.

**If missed:** the join returns zero rows. Not an error — an empty result. This
is the single most common reason somebody concludes "the SAP export is empty".

**Handled by:** `canonical_matnr()`, applied on every table before any join.
Note that it only strips leading zeros from *numeric* material numbers;
alphanumeric ones are not ALPHA converted by SAP either.

### 2. German decimal notation

`1.164,80` is one thousand one hundred sixty-four euros and eighty cents. The
export was produced with a DACH locale, so the thousands separator is a dot and
the decimal separator a comma.

**If missed:** `1.164,80` read naively becomes `1.164`. The error is a factor of
a thousand, in the direction that makes a large stock position look negligible.

**Handled by:** `parse_de_decimal()`. Note that this file (`MSEG`, `MARC`) uses
German notation while `MBEW` uses dots — different exports, different locales,
same system. Mixed notation across files is normal.

### 3. cp1252 encoding

`T001W` and `MAKT` contain umlauts (`München`, `Köln`, `Träger`) and are encoded
cp1252, as SAP exports in German-speaking countries usually are.

**If missed:** reading as UTF-8 produces mojibake or a decode error. Mojibake is
worse, because it does not stop the pipeline — it just makes plant names
unreadable in the final dashboard.

### 4. Posting date lives in the document header

`MSEG` holds the item; the posting date `BUDAT` is in `MKPF`. They join on
`MBLNR` **and** `MJAHR` — the document number is only unique within its year.

**If missed:** joining on `MBLNR` alone silently duplicates or drops rows at
year boundaries.

### 5. Quantities are unsigned

`MENGE` is always positive. Direction is in `SHKZG`: `S` = debit (receipt),
`H` = credit (issue).

**If missed:** summing `MENGE` adds goods receipts to goods issues and produces
a number that means nothing at all.

### 6. Not every goods issue is demand

| Movement type | Meaning | Demand? |
|---|---|---|
| `601` | Sale to customer | **yes** — independent demand at a DC |
| `641` | Stock transfer issue | **yes** — demand on the supplying location |
| `261` | Consumption by production order | **yes** — dependent demand for components |
| `101` | Goods receipt | no |
| `201` | Issue to a cost centre (samples, lab, marketing) | **no** |
| `551` | Scrapping / write-off | **no** |
| `309` | Material-to-material rebooking | **no** |

**If missed:** samples and scrapping get counted as customer demand. This
inflates safety stock, and it does so hardest on slow-moving materials — where a
handful of extra "demand" events changes the calculated variability a lot, and
where excess stock is most likely to be written off later. The filter is
therefore not cosmetic.

### 7. Cancelled documents

A goods issue posted in error is cancelled by a reversal movement (`602`, `642`,
`262`, `102`). SAP records which document is being reversed in
`SMBLN` / `SJAHR` / `SMBLP`.

**If missed:** counting only the original overstates demand. Counting both
without matching them nets to zero *on average*, but scrambles the daily series
that variability is calculated from.

**Handled by:** matching on the reversal reference and removing both sides.

### 8. Master data nobody maintained

- **`EISBE` = 0** — safety stock never maintained. These records are kept and
  reported rather than silently defaulted: they are a finding, not an error.
- **`PLIFZ` = 0 on externally procured materials** — no planned delivery time.
  A zero lead time drives the calculated safety stock to zero, so these are
  imputed from the median of the same material group, and flagged with
  `lt_imputed` so nothing downstream mistakes an imputation for a fact.
- **In-house materials use `DZEIT`, not `PLIFZ`** — procurement type `BESKZ`
  decides which field applies. Reading `PLIFZ` for everything makes every
  produced material look like it has no lead time.

### 9. A goods receipt does not say what it is a receipt *for*

Movement type `101` covers a receipt against a purchase order, a receipt against
a stock transport order, and a receipt from production. All three look
identical in `MSEG` apart from the document reference: `EBELN` for a purchasing
document, `AUFNR` for a production order.

**If missed:** actual lead times cannot be measured at all. You can compute the
time between deliveries, which is a different and far less useful number.

**Handled by:** a `receipt_kind` column derived from which reference is
populated, and the lead-time measurement in `src/demand_stats.py` splitting on
it.

### 10. The dates you need are not in the movements

A goods movement records when stock *arrived*. It does not record when it was
ordered, or when it was promised. Measuring a lead time therefore needs four
more tables:

| Table | What it adds |
|---|---|
| `EKKO` | purchase order header -- the creation date (`AEDAT`) |
| `EKPO` | purchase order item -- material, plant, quantity |
| `EKET` | schedule line -- the *promised* delivery date (`EINDT`) |
| `AFKO` | production order header -- actual release (`GSTRI`), planned finish |

`AFKO` deserves a note. The obvious shortcut for dating a production order is
its first backflushed component consumption (`261` against the same `AUFNR`).
That works at the bottling plants, and fails completely at the concentrate
plant, whose inputs sit outside the modelled network -- it consumes no
components, so it posts no `261`, so the shortcut leaves the entire central
echelon unmeasured. Reading the order header instead is both simpler and
correct.

### 11. Export artefacts

Exact duplicate rows (the export was run twice), trailing blanks on `WERKS`,
blank `LGORT`, and movements for material numbers that no longer exist in
`MARA` (archived or deleted masters).

**If missed:** trailing blanks are the nastiest of these — `"2000 "` and
`"2000"` become two different plants in every group-by, and the split is
invisible until totals stop reconciling.

---

## What the extract layer cannot fix

Two limitations deserve stating plainly, because no amount of cleaning removes
them.

### Lead-time variability is not stored anywhere

`MARC` has a field for the planned delivery time. It has no field for how much
that time varies. Neither does any other standard table. The variability can
only be *measured*, by pairing purchasing documents against goods receipts --
which is why the tables above are pulled at all. In this network it comes to
roughly four days of standard deviation on a twenty-day external lead time, and
about EUR 0.86M of the buffer being carried.

### ERP demand history is censored

> When a customer order cannot be served, nothing is posted. The goods movement that would have recorded that demand
> never exists. So the demand history in *any* ERP system sits systematically
> below true demand — and it is furthest below exactly where service was worst,
> which is exactly where the planning problem is.

In this dataset the effect is measurable because the true demand is known: the
history understates real demand at the DCs by about **1.8%** at the current
service level. The gap scales with how bad service is -- it is the mirror image
of the fill rate -- so on a client system running at 95% it would be nearer 5%,
and it is unknowable without the true demand the ERP never recorded.

The consequence for the case study: safety stocks computed from ERP history are
slightly optimistic, and that bias is *not* symmetric across materials. It is
recorded in `docs/assumptions_and_limitations.md` and asserted as a test in
`tests/test_extract.py::test_erp_history_understates_true_demand`, so it cannot
quietly disappear later.
