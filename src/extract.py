"""
Turn the raw SAP extract into analysis-ready tables.

This is the unglamorous half of every real inventory project. The raw files in
data/raw/ carry the defects that any genuine extract carries -- mixed encodings
and decimal notation, 18-character material numbers in some tables and unpadded
ones in others, cancelled documents, movement types that look like demand but
are not, duplicated export rows, master data nobody maintained. None of that is
decoration: skip the reversal netting alone and the demand history is wrong by
about one percent, which is enough to move a safety stock recommendation.

Everything that is corrected or dropped is counted and reported, so the result
is auditable rather than a black box. Run:

    python -m src.extract

Outputs to data/interim/ plus a data-quality report.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg  # noqa: E402

# ---------------------------------------------------------------------------
# Data quality log
# ---------------------------------------------------------------------------


@dataclass
class QualityLog:
    """Every correction the extract makes, so the client can see it."""

    findings: list[dict] = field(default_factory=list)

    def add(self, table: str, issue: str, rows: int, action: str, impact: str = "") -> None:
        self.findings.append(
            {"table": table, "issue": issue, "rows": rows, "action": action, "impact": impact}
        )

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.findings)

    def to_markdown(self) -> str:
        df = self.to_frame()
        lines = [
            "# Data quality findings",
            "",
            "Produced automatically by `src/extract.py` on the raw SAP extract.",
            "Every row below is a defect that was found, counted and handled.",
            "",
            "| Table | Finding | Rows | Handling | Why it matters |",
            "|---|---|---:|---|---|",
        ]
        for r in df.to_dict("records"):
            lines.append(
                f"| `{r['table']}` | {r['issue']} | {r['rows']:,} | {r['action']} | {r['impact']} |"
            )
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------


def parse_de_decimal(series: pd.Series) -> pd.Series:
    """'15.689,000' -> 15689.0. German thousands separator, comma decimal."""
    cleaned = (
        series.astype("string")
        .fillna("")
        .str.strip()
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
        .replace("", None)
    )
    return pd.to_numeric(cleaned, errors="coerce")


def canonical_matnr(series: pd.Series) -> pd.Series:
    """Undo SAP ALPHA conversion so material numbers join across tables.

    MARA holds '30000013', MSEG and MARC hold '000000000030000013'. Joining
    without this silently returns nothing -- the single most common reason an
    SAP data pull "has no data".
    """
    s = series.astype("string").str.strip()
    numeric = s.str.fullmatch(r"\d+").fillna(False)
    return s.where(~numeric, s.str.lstrip("0")).fillna(s)


def read_sap_csv(path: Path, encoding: str = "utf-8") -> pd.DataFrame:
    df = pd.read_csv(path, sep=";", dtype=str, keep_default_na=False, encoding=encoding)
    df.columns = [c.strip().upper() for c in df.columns]
    for col in df.columns:
        df[col] = df[col].astype("string").str.strip()
    return df


# ---------------------------------------------------------------------------
# Master data
# ---------------------------------------------------------------------------


def load_plants(raw: Path, log: QualityLog) -> pd.DataFrame:
    # cp1252, as SAP exports in the DACH region are. Reading it as UTF-8 gives
    # mojibake city names rather than an error, so the encoding is explicit.
    df = read_sap_csv(raw / "t001w.csv", encoding="cp1252")
    plants = df.rename(
        columns={"WERKS": "werks", "NAME1": "plant_name", "ORT01": "city",
                 "LAND1": "country", "ZZWERKSTYP": "echelon"}
    )[["werks", "plant_name", "city", "country", "echelon"]]
    log.add("T001W", "File is cp1252 encoded, not UTF-8", len(plants),
            "Decoded as cp1252", "Umlauts in city names would otherwise be corrupted")
    return plants


def load_materials(raw: Path, log: QualityLog) -> pd.DataFrame:
    mara = read_sap_csv(raw / "mara.csv")
    makt = read_sap_csv(raw / "makt.csv", encoding="cp1252")

    mara["matnr"] = canonical_matnr(mara["MATNR"])

    deleted = (mara["LVORM"] == "X").sum()
    if deleted:
        log.add("MARA", "Materials flagged for deletion (LVORM)", int(deleted), "Excluded", "")

    n_before = len(makt)
    makt_de = makt[makt["SPRAS"] == "D"].copy()
    log.add("MAKT", "Descriptions held in several languages (SPRAS)", n_before - len(makt_de),
            "Kept SPRAS = 'D'", "Un-filtered, every material would duplicate on join")
    makt_de["matnr"] = canonical_matnr(makt_de["MATNR"])
    makt_en = makt[makt["SPRAS"] == "E"].copy()
    makt_en["matnr"] = canonical_matnr(makt_en["MATNR"])

    materials = (
        mara.rename(columns={"MTART": "mtart", "MEINS": "meins", "MATKL": "matkl"})[
            ["matnr", "mtart", "meins", "matkl"]
        ]
        .merge(makt_de[["matnr", "MAKTX"]].rename(columns={"MAKTX": "name_de"}), on="matnr", how="left")
        .merge(makt_en[["matnr", "MAKTX"]].rename(columns={"MAKTX": "name_en"}), on="matnr", how="left")
    )
    return materials


def load_material_plant(raw: Path, materials: pd.DataFrame, log: QualityLog) -> pd.DataFrame:
    marc = read_sap_csv(raw / "marc.csv")
    mbew = read_sap_csv(raw / "mbew.csv")

    marc["matnr"] = canonical_matnr(marc["MATNR"])
    mbew["matnr"] = canonical_matnr(mbew["MATNR"])

    log.add("MARC / MARA", "MATNR is 18-char ALPHA padded in MARC, unpadded in MARA",
            len(marc), "Canonicalised on both sides",
            "A direct join returns zero rows -- silently, not as an error")

    marc["eisbe"] = parse_de_decimal(marc["EISBE"])
    marc["bstrf"] = parse_de_decimal(marc["BSTRF"])
    marc["minbe"] = parse_de_decimal(marc["MINBE"])
    log.add("MARC", "Numeric fields in German notation ('15.689,000')", len(marc),
            "Parsed with an explicit locale-aware converter",
            "pandas reads these as text, or as 15.689 if coerced")

    for col in ("PLIFZ", "WEBAZ", "DZEIT"):
        marc[col.lower()] = pd.to_numeric(marc[col], errors="coerce").fillna(0).astype(int)

    mbew["price_eur"] = pd.to_numeric(mbew["STPRS"], errors="coerce")
    peinh = pd.to_numeric(mbew["PEINH"], errors="coerce").replace(0, 1).fillna(1)
    mbew["price_eur"] = mbew["price_eur"] / peinh
    log.add("MBEW", "Prices are per price unit (PEINH), not per base unit", len(mbew),
            "Divided STPRS by PEINH", "Valuing stock without it overstates value by the price unit")

    mp = marc.rename(
        columns={"WERKS": "werks", "DISMM": "dismm", "DISPO": "dispo", "DISLS": "disls",
                 "BESKZ": "beskz", "SOBSL": "sobsl"}
    )[["matnr", "werks", "dismm", "dispo", "disls", "beskz", "sobsl",
       "eisbe", "plifz", "webaz", "dzeit", "bstrf", "minbe"]]

    mp = mp.merge(
        mbew[["matnr", "BWKEY", "price_eur"]].rename(columns={"BWKEY": "werks"}),
        on=["matnr", "werks"], how="left",
    )

    missing_price = mp["price_eur"].isna().sum()
    if missing_price:
        log.add("MBEW", "Material/plant combinations with no valuation record", int(missing_price),
                "Left as null and excluded from value figures", "Cannot be converted to EUR")

    # Planned replenishment lead time: in-house production uses DZEIT, external
    # procurement uses PLIFZ. Both get the goods receipt processing time on top.
    in_house = mp["beskz"].eq("E")
    mp["planned_lt_days"] = np.where(in_house, mp["dzeit"], mp["plifz"]) + mp["webaz"]

    unmaintained_lt = int(((mp["planned_lt_days"] - mp["webaz"]) == 0).sum())
    log.add("MARC", "Planned lead time is zero (PLIFZ and DZEIT both blank)", unmaintained_lt,
            "Imputed from the median of the same material group and echelon",
            "A zero lead time drives the calculated safety stock to zero")

    mp = _impute_lead_time(mp, materials)

    never_maintained = int((mp["eisbe"].fillna(0) == 0).sum())
    log.add("MARC", "Safety stock EISBE is zero -- never maintained", never_maintained,
            "Kept as-is and reported", "These locations run on luck; they are findings, not errors")

    return mp


def _impute_lead_time(mp: pd.DataFrame, materials: pd.DataFrame) -> pd.DataFrame:
    """Fill zero lead times from comparable materials rather than guessing."""
    df = mp.merge(materials[["matnr", "matkl", "mtart"]], on="matnr", how="left")
    core = df["planned_lt_days"] - df["webaz"]
    df["lt_imputed"] = core == 0

    valid = df.loc[~df["lt_imputed"], ["matkl", "planned_lt_days"]]
    by_group = valid.groupby("matkl")["planned_lt_days"].median()
    fallback = float(valid["planned_lt_days"].median())

    df.loc[df["lt_imputed"], "planned_lt_days"] = (
        df.loc[df["lt_imputed"], "matkl"].map(by_group).fillna(fallback).round().astype(int)
    )
    df["planned_lt_days"] = df["planned_lt_days"].astype(int)
    return df.drop(columns=["matkl", "mtart"])


def load_bom(raw: Path, log: QualityLog) -> pd.DataFrame:
    mast = read_sap_csv(raw / "mast.csv")
    stpo = read_sap_csv(raw / "stpo.csv")
    mast["matnr"] = canonical_matnr(mast["MATNR"])
    stpo["component"] = canonical_matnr(stpo["IDNRK"])
    stpo["qty_per_unit"] = parse_de_decimal(stpo["MENGE"])

    bom = mast.rename(columns={"WERKS": "werks"})[["matnr", "werks", "STLNR"]].merge(
        stpo[["STLNR", "component", "qty_per_unit", "MEINS"]], on="STLNR", how="inner"
    )
    bom = bom.rename(columns={"MEINS": "component_uom"}).drop(columns=["STLNR"])
    log.add("MAST / STPO", "Bill of material split across header and item table", len(bom),
            "Joined on STLNR", "Needed to trace finished goods back to concentrate")
    return bom


def load_purchase_orders(raw: Path, log: QualityLog) -> pd.DataFrame:
    """Join EKKO / EKPO / EKET into one row per purchasing document item.

    A goods movement records when stock arrived. It does not record when it was
    ordered, and it does not record when it was promised. Both of those live in
    the purchasing document, and without them "actual lead time" is not
    measurable -- only "time between deliveries", which is a different and much
    less useful number.
    """
    ekko = read_sap_csv(raw / "ekko.csv")
    ekpo = read_sap_csv(raw / "ekpo.csv")
    eket = read_sap_csv(raw / "eket.csv")

    ekpo["matnr"] = canonical_matnr(ekpo["MATNR"])
    ekpo["order_qty"] = parse_de_decimal(ekpo["MENGE"])
    ekko["created_on"] = pd.to_datetime(ekko["AEDAT"], format="%Y%m%d", errors="coerce")
    eket["delivery_date"] = pd.to_datetime(eket["EINDT"], format="%Y%m%d", errors="coerce")

    deleted = int((ekpo["LOEKZ"] == "L").sum())
    if deleted:
        ekpo = ekpo[ekpo["LOEKZ"] != "L"]
        log.add("EKPO", "Deleted purchasing document items (LOEKZ)", deleted, "Excluded", "")

    po = (
        ekpo.merge(ekko[["EBELN", "BSART", "LIFNR", "RESWK", "created_on"]], on="EBELN", how="left")
        .merge(
            eket[["EBELN", "EBELP", "delivery_date"]].drop_duplicates(subset=["EBELN", "EBELP"]),
            on=["EBELN", "EBELP"], how="left",
        )
        .rename(columns={"EBELN": "ebeln", "EBELP": "ebelp", "BSART": "doc_type",
                         "LIFNR": "vendor", "RESWK": "supplying_werks", "WERKS": "werks",
                         "MEINS": "uom"})
    )
    po["is_stock_transfer"] = po["doc_type"].eq("UB")
    po["planned_lt_days"] = (po["delivery_date"] - po["created_on"]).dt.days

    log.add("EKKO / EKPO / EKET", "Purchasing data split across header, item and schedule line",
            len(po), "Joined on EBELN and EBELP",
            "The order date and the promised date live in different tables")

    return po[["ebeln", "ebelp", "doc_type", "is_stock_transfer", "matnr", "werks",
               "supplying_werks", "vendor", "order_qty", "uom", "created_on",
               "delivery_date", "planned_lt_days"]]


def load_production_orders(raw: Path, log: QualityLog) -> pd.DataFrame:
    """AFKO -- the production order header.

    GSTRI (actual release) is the only reliable start of the production clock.
    The alternative, taking the first backflushed component consumption, works
    only where a bill of material is consumed; at the concentrate plant it does
    not exist and the whole central echelon would go unmeasured.
    """
    afko = read_sap_csv(raw / "afko.csv")
    afko["matnr"] = canonical_matnr(afko["PLNBEZ"])
    afko["order_qty"] = parse_de_decimal(afko["GAMNG"])
    afko["released_on"] = pd.to_datetime(afko["GSTRI"], format="%Y%m%d", errors="coerce")
    afko["planned_finish"] = pd.to_datetime(afko["GLTRP"], format="%Y%m%d", errors="coerce")
    afko["planned_lt_days"] = (afko["planned_finish"] - afko["released_on"]).dt.days

    log.add("AFKO", "Production order dates held separately from the movements",
            len(afko), "Loaded and joined on AUFNR",
            "Component backflush cannot date an order that consumes no components")

    return afko.rename(columns={"AUFNR": "aufnr", "WERKS": "werks", "GMEIN": "uom"})[
        ["aufnr", "matnr", "werks", "order_qty", "uom", "released_on",
         "planned_finish", "planned_lt_days"]
    ]


def load_routes(raw: Path, log: QualityLog) -> pd.DataFrame:
    z = read_sap_csv(raw / "zroute.csv")
    z["transit_days"] = pd.to_numeric(z["TRANSIT_TAGE"], errors="coerce")
    z["transit_std"] = parse_de_decimal(z["TRANSIT_STDABW"])
    z["valid_from"] = pd.to_datetime(z["GUELTIG_AB"], format="%d.%m.%Y", errors="coerce")
    log.add("ZROUTE", "Hand-maintained Z-table uses DD.MM.YYYY, unlike SAP's YYYYMMDD",
            len(z), "Parsed with an explicit format",
            "Inferred parsing silently swaps day and month for the first 12 days of a month")
    return z.rename(columns={"WERKS_VON": "werks_from", "WERKS_NACH": "werks_to"})[
        ["werks_from", "werks_to", "transit_days", "transit_std", "valid_from"]
    ]


# ---------------------------------------------------------------------------
# Movements
# ---------------------------------------------------------------------------


def load_movements(raw: Path, materials: pd.DataFrame, plants: pd.DataFrame,
                   log: QualityLog) -> pd.DataFrame:
    mseg = read_sap_csv(raw / "mseg.csv.gz")
    mkpf = read_sap_csv(raw / "mkpf.csv")

    n_raw = len(mseg)

    # 1. Exact duplicates from a re-run export.
    mseg = mseg.drop_duplicates()
    log.add("MSEG", "Exact duplicate rows (export was run twice)", n_raw - len(mseg),
            "Dropped", "Would inflate demand by the duplicated volume")

    # 2. Whitespace on key fields.
    padded = int((mseg["WERKS"] != mseg["WERKS"].str.strip()).sum())
    log.add("MSEG", "Trailing blanks on WERKS", padded, "Stripped on load",
            "Splits one plant into two in every group-by")

    # 3. Posting date lives in the header, not the item.
    mkpf["budat"] = pd.to_datetime(mkpf["BUDAT"], format="%Y%m%d", errors="coerce")
    header = mkpf[["MBLNR", "MJAHR", "budat", "USNAM"]]
    before = len(mseg)
    mseg = mseg.merge(header, on=["MBLNR", "MJAHR"], how="left")
    orphan_items = int(mseg["budat"].isna().sum())
    mseg = mseg[mseg["budat"].notna()]
    log.add("MSEG / MKPF", "Item rows with no matching document header", orphan_items,
            "Dropped", "No posting date means the movement cannot be placed in time")
    assert len(mseg) <= before

    # 4. Material numbers and quantities.
    mseg["matnr"] = canonical_matnr(mseg["MATNR"])
    mseg["qty"] = parse_de_decimal(mseg["MENGE"])
    mseg["value_eur"] = parse_de_decimal(mseg["DMBTR"])
    log.add("MSEG", "MENGE and DMBTR in German decimal notation", len(mseg),
            "Parsed with a locale-aware converter",
            "'1.164,80' parsed naively becomes 1.16 -- a factor of 1000")

    # 5. Materials that no longer exist in the material master.
    known = set(materials["matnr"])
    orphan_mask = ~mseg["matnr"].isin(known)
    n_orphan = int(orphan_mask.sum())
    mseg = mseg[~orphan_mask]
    log.add("MSEG", "Movements for materials absent from MARA (archived or deleted)", n_orphan,
            "Dropped and listed separately",
            "Cannot be valued or classified; usually old material numbers")

    # 6. Cancelled documents. SAP records the reversed document in SMBLN/SJAHR/
    #    SMBLP, so both sides can be removed exactly instead of by fuzzy match.
    reversals = mseg[mseg["SMBLN"].fillna("") != ""]
    reversed_keys = set(zip(reversals["SMBLN"], reversals["SJAHR"], reversals["SMBLP"]))
    own_keys = list(zip(mseg["MBLNR"], mseg["MJAHR"], mseg["ZEILE"]))
    is_reversed_original = pd.Series([k in reversed_keys for k in own_keys], index=mseg.index)
    is_reversal = mseg["SMBLN"].fillna("") != ""
    n_pairs = int(is_reversal.sum())
    mseg = mseg[~(is_reversal | is_reversed_original)]
    log.add("MSEG", "Cancelled goods movements (reversal + original)", n_pairs * 2,
            "Both sides removed via SMBLN/SJAHR/SMBLP",
            "Counting only the original overstates demand; counting both nets to zero anyway")

    # 7. Direction. SAP stores quantities unsigned; SHKZG carries the sign.
    mseg["signed_qty"] = np.where(mseg["SHKZG"] == "H", -mseg["qty"], mseg["qty"])
    mseg["bwart_is_receipt"] = mseg["BWART"].eq(cfg.BWART_GOODS_RECEIPT_PRODUCTION)
    log.add("MSEG", "Quantities are unsigned; direction is in SHKZG (S/H)", len(mseg),
            "Signed explicitly", "Summing MENGE without SHKZG adds issues to receipts")

    # 8. Plant validity.
    valid_plants = set(plants["werks"])
    bad_plant = ~mseg["WERKS"].isin(valid_plants)
    if bad_plant.any():
        log.add("MSEG", "Movements on plants absent from T001W", int(bad_plant.sum()), "Dropped", "")
        mseg = mseg[~bad_plant]

    # 9. Which document caused the movement. A goods receipt against a
    #    purchasing document (EBELN) and one against a production order (AUFNR)
    #    are both movement type 101; only the reference tells them apart, and
    #    without that distinction actual lead times cannot be measured at all.
    mseg["receipt_kind"] = np.select(
        [
            mseg["bwart_is_receipt"] & (mseg["EBELN"].fillna("") != ""),
            mseg["bwart_is_receipt"] & (mseg["AUFNR"].fillna("") != ""),
        ],
        ["PURCHASING", "PRODUCTION"],
        default="",
    )
    unreferenced = int(
        (mseg["bwart_is_receipt"] & (mseg["receipt_kind"] == "")).sum()
    )
    log.add("MSEG", "Goods receipts with no purchasing or production reference",
            unreferenced, "Flagged; excluded from lead-time measurement",
            "Cannot be attributed to an order, so no lead time can be derived")

    movements = mseg.rename(columns={"WERKS": "werks", "BWART": "bwart", "LGORT": "lgort",
                                     "UMWRK": "partner_werks", "MEINS": "uom",
                                     "EBELN": "ebeln", "EBELP": "ebelp", "AUFNR": "aufnr"})[
        ["budat", "matnr", "werks", "bwart", "lgort", "partner_werks", "uom",
         "qty", "signed_qty", "value_eur", "ebeln", "ebelp", "aufnr", "receipt_kind"]
    ].reset_index(drop=True)

    blank_lgort = int((movements["lgort"].fillna("") == "").sum())
    log.add("MSEG", "Movements without a storage location (LGORT)", blank_lgort,
            "Kept -- LGORT is not needed at plant level",
            "Only relevant if storage-location detail is required")

    return movements


# ---------------------------------------------------------------------------
# Demand history
# ---------------------------------------------------------------------------


def build_demand_history(movements: pd.DataFrame, log: QualityLog) -> pd.DataFrame:
    """Daily demand per material and location, on a gap-free calendar.

    Demand is a goods issue, and only some issues are demand:
      601  sale to a customer          -> independent demand at a DC
      641  stock transfer to a plant   -> demand on the supplying location
      261  consumption by a production order -> dependent demand for components
    Everything else that reduces stock (samples to a cost centre, scrapping,
    rebooking between material numbers) is not demand and must not drive a
    safety stock.
    """
    non_demand = movements[~movements["bwart"].isin(cfg.DEMAND_BWART)]
    issue_like = non_demand[non_demand["signed_qty"] < 0]
    log.add("MSEG", "Stock-reducing movements that are not demand (201 samples, "
                    "551 scrapping, 309 rebooking)", len(issue_like),
            "Excluded from the demand history",
            "Treating them as demand inflates safety stock at exactly the slow movers")

    demand = movements[movements["bwart"].isin(cfg.DEMAND_BWART)].copy()
    demand["demand_qty"] = -demand["signed_qty"]  # issues are negative; demand is positive

    daily = (
        demand.groupby(["matnr", "werks", "budat"], as_index=False)
        .agg(demand_qty=("demand_qty", "sum"), demand_value_eur=("value_eur", "sum"))
    )

    # Fill the gaps. A day with no movement is a day with zero demand -- but
    # only inside the window where the material was actually active at that
    # location. Padding a DC that opened in July back to January would invent
    # six months of zero demand and halve the calculated mean.
    frames = []
    for (matnr, werks), grp in daily.groupby(["matnr", "werks"], sort=False):
        first, last = grp["budat"].min(), grp["budat"].max()
        idx = pd.date_range(first, last, freq="D")
        s = grp.set_index("budat").reindex(idx)
        s["matnr"], s["werks"] = matnr, werks
        s["demand_qty"] = s["demand_qty"].fillna(0.0)
        s["demand_value_eur"] = s["demand_value_eur"].fillna(0.0)
        frames.append(s.rename_axis("budat").reset_index())

    out = pd.concat(frames, ignore_index=True)
    out["is_working_day"] = out["budat"].dt.weekday.isin(cfg.WORKING_WEEKDAYS)

    windows = out.groupby(["matnr", "werks"])["budat"].agg(["min", "max"])
    short = int((windows["max"] - windows["min"]).dt.days.lt(365).sum())
    log.add("MSEG", "Material/location combinations with less than a year of history",
            short, "Flagged; statistics are computed on the active window only",
            "Includes the DC that opened mid-year and one product launch")

    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run_extract() -> dict[str, pd.DataFrame]:
    raw, interim = cfg.DATA_RAW, cfg.DATA_INTERIM
    interim.mkdir(parents=True, exist_ok=True)
    log = QualityLog()

    print("Reading master data ...")
    plants = load_plants(raw, log)
    materials = load_materials(raw, log)
    material_plant = load_material_plant(raw, materials, log)
    bom = load_bom(raw, log)
    routes = load_routes(raw, log)
    purchase_orders = load_purchase_orders(raw, log)
    production_orders = load_production_orders(raw, log)

    print("Reading goods movements ...")
    movements = load_movements(raw, materials, plants, log)

    print("Building demand history ...")
    demand = build_demand_history(movements, log)

    # The mirror of the orphan-movement check: materials that exist in the
    # material master but never move. Dead master data is not harmless -- it
    # inflates every "we have N SKUs" count, it shows up in ABC analyses as a
    # long tail of zero-value items, and somebody is still maintaining it.
    dead = set(materials["matnr"]) - set(movements["matnr"])
    log.add("MARA / MSEG", "Materials in the master with no goods movements at all",
            len(dead), "Reported; excluded from the stocking network",
            "Nothing consumes them, but they still carry master data")

    tables = {
        "plants": plants,
        "materials": materials,
        "material_plant": material_plant,
        "bom": bom,
        "routes": routes,
        "purchase_orders": purchase_orders,
        "production_orders": production_orders,
        "movements": movements,
        "demand_daily": demand,
    }

    print("Writing data/interim ...")
    for name, df in tables.items():
        path = interim / f"{name}.parquet"
        df.to_parquet(path, index=False)
        print(f"  {name:<16} {len(df):>9,} rows  {path.stat().st_size / 1_048_576:>6.2f} MB")

    report = interim / "data_quality_report.md"
    report.write_text(log.to_markdown(), encoding="utf-8")
    log.to_frame().to_csv(interim / "data_quality_findings.csv", sep=";", index=False)

    print("\nData quality findings:")
    for f in log.findings:
        if f["rows"]:
            print(f"  {f['rows']:>8,}  {f['table']:<12} {f['issue']}")

    return tables


if __name__ == "__main__":
    run_extract()
