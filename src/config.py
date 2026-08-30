"""
Central configuration for the NordBev multi-echelon inventory case study.

Everything that describes *the modelled world* lives here: the network, the
material portfolio, lead times, cost rates and the policy parameters used to
generate the "as-is" situation. Downstream modules import from here rather than
hard-coding numbers, so a reviewer can change one file and re-run the pipeline.

The company, its plants and its products are fictional. See
docs/assumptions_and_limitations.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_RAW = PROJECT_ROOT / "data" / "raw"
DATA_INTERIM = PROJECT_ROOT / "data" / "interim"
DATA_PROCESSED = PROJECT_ROOT / "data" / "processed"

# ---------------------------------------------------------------------------
# Reproducibility and horizon
# ---------------------------------------------------------------------------

RANDOM_SEED = 20260829

HISTORY_START = date(2024, 1, 1)
HISTORY_DAYS = 731  # 2024-01-01 .. 2025-12-31 (2024 is a leap year)
WARMUP_DAYS = 120  # simulated but discarded, so opening stock is not artificial

# ---------------------------------------------------------------------------
# Sizing target
# ---------------------------------------------------------------------------
# The network is calibrated so that the average inventory value under the
# as-is policy lands inside the band below. Demand volumes are scaled by a
# single factor to hit it (see generate_sap_data.calibrate_volume_scale), which
# keeps every other assumption -- prices, lead times, service levels -- honest.

TARGET_BASELINE_INVENTORY_EUR = 10_000_000
TARGET_BASELINE_BAND_EUR = (8_000_000, 12_000_000)

# The rule of thumb, kept only so the modules that quote it can be compared
# against something. `src/holding_cost.py` replaces it with a cost that depends
# on what the stock is and where it sits, which for a beverage network is not a
# refinement but the difference between a right and a wrong answer.
HOLDING_COST_RATE = 0.18  # per year, flat -- superseded, see holding_cost.py

# Cost of capital. The only component that really is the same everywhere.
CAPITAL_COST_RATE = 0.08

# Write-offs, by what the stock is rather than where it is. A litre of
# concentrate is uncommitted -- it can still become any pack, any label, any
# promotion. A finished case is committed to all three and carries a date code.
OBSOLESCENCE_RATE = {"CONC": 0.01, "FG": 0.04, "PKG": 0.02}

# How much fits on a pallet position. This is where value density enters: a
# pallet of finished bottles is worth a few hundred euro, a pallet-equivalent of
# concentrate tens of thousands, and storage is charged per pallet.
PALLET_LITRES_FINISHED = 700.0     # ~60 cases of 12 x 1L
PALLET_LITRES_CONCENTRATE = 1000.0  # one IBC
PACKAGING_UNITS_PER_PALLET = {
    "PREFORM": 8_000.0,
    "CLOSURE": 50_000.0,
    "LABEL": 250_000.0,
    "SECONDARY": 5_000.0,
}

# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
# Three stocking echelons, ten locations:
#   1000        concentrate plant       (supplied externally, produces concentrate)
#   2000-2003   bottling plants         (supplied by 1000, produce finished goods)
#   3000-3004   regional DCs            (supplied by bottling plants, serve customers)

ECHELON_CENTRAL = "CENTRAL"
ECHELON_BOTTLING = "BOTTLING"
ECHELON_DC = "DC"

# Warehouse cost per pallet position per year. A position near the customer
# costs more than one in a plant yard, and bulk tankage at the concentrate works
# is cheaper still.
STORAGE_COST_PER_PALLET_YEAR = {
    ECHELON_CENTRAL: 60.0,
    ECHELON_BOTTLING: 85.0,
    ECHELON_DC: 140.0,
}


@dataclass(frozen=True)
class Plant:
    werks: str
    name: str
    country: str
    echelon: str
    size_factor: float  # relative demand weight for DCs


PLANTS: tuple[Plant, ...] = (
    Plant("1000", "NordBev Konzentratwerk Hamburg", "DE", ECHELON_CENTRAL, 0.0),
    Plant("2000", "NordBev Abfuellwerk Bremen", "DE", ECHELON_BOTTLING, 0.0),
    Plant("2001", "NordBev Abfuellwerk Leipzig", "DE", ECHELON_BOTTLING, 0.0),
    Plant("2002", "NordBev Bottling Rotterdam", "NL", ECHELON_BOTTLING, 0.0),
    Plant("2003", "NordBev Bottling Wien", "AT", ECHELON_BOTTLING, 0.0),
    Plant("3000", "NordBev DC Nord", "DE", ECHELON_DC, 1.00),
    Plant("3001", "NordBev DC West", "DE", ECHELON_DC, 0.85),
    Plant("3002", "NordBev DC Sued", "DE", ECHELON_DC, 0.95),
    Plant("3003", "NordBev DC Benelux", "NL", ECHELON_DC, 0.55),
    Plant("3004", "NordBev DC Oesterreich", "AT", ECHELON_DC, 0.45),
)

PLANTS_BY_WERKS = {p.werks: p for p in PLANTS}
DC_WERKS = tuple(p.werks for p in PLANTS if p.echelon == ECHELON_DC)
BOTTLING_WERKS = tuple(p.werks for p in PLANTS if p.echelon == ECHELON_BOTTLING)
CENTRAL_WERKS = "1000"

# DC 3004 (Austria) opened during the history window. Nothing is stocked or
# moved there before this date -- the extract layer has to cope with a location
# whose history simply starts later, and milestone 2 must not read the leading
# zeros as low demand.
PLANT_GO_LIVE: dict[str, date] = {"3004": date(2024, 7, 1)}

# Product lifecycle: one launch and one phase-out inside the history window, so
# that the demand statistics cannot naively use the full 24 months for every
# material.
FAMILY_LAUNCH: dict[str, date] = {"RHAB": date(2024, 4, 15)}
FAMILY_PHASE_OUT: dict[str, date] = {"KIRS": date(2025, 9, 30)}

# City per location, used for T001W-ORT01. Contains umlauts on purpose: the
# raw extract is written in cp1252, as SAP exports in the DACH region usually
# are, and the extract layer has to decode it correctly.
PLANT_CITY = {
    "1000": "Hamburg",
    "2000": "Bremen",
    "2001": "Leipzig",
    "2002": "Rotterdam",
    "2003": "Wien",
    "3000": "Hannover",
    "3001": "Köln",
    "3002": "München",
    "3003": "Utrecht",
    "3004": "Graz",
}

# Stock transport routes: (supplying plant, receiving plant) -> transit days.
# In a real system this sits in the source list / special procurement key or,
# more often, in a home-grown Z-table. Modelled here as ZROUTE.
TRANSIT_DAYS: dict[tuple[str, str], tuple[int, float]] = {
    # supplying -> receiving : (mean transit days, std dev)
    # Concentrate plant to the bottling plants (bulk road tanker).
    ("1000", "2000"): (2, 0.4),
    ("1000", "2001"): (3, 0.6),
    ("1000", "2002"): (3, 0.7),
    ("1000", "2003"): (5, 1.1),
    # Every bottling plant can serve every DC; the preference list decides who
    # normally does. Transit times follow the real geography of the cities.
    ("2000", "3000"): (1, 0.3),  # Bremen -> Hannover
    ("2000", "3001"): (2, 0.4),  # Bremen -> Koeln
    ("2000", "3002"): (3, 0.6),  # Bremen -> Muenchen
    ("2000", "3003"): (2, 0.5),  # Bremen -> Utrecht
    ("2000", "3004"): (4, 0.9),  # Bremen -> Graz
    ("2001", "3000"): (2, 0.5),  # Leipzig -> Hannover
    ("2001", "3001"): (2, 0.5),  # Leipzig -> Koeln
    ("2001", "3002"): (2, 0.4),  # Leipzig -> Muenchen
    ("2001", "3003"): (3, 0.7),  # Leipzig -> Utrecht
    ("2001", "3004"): (3, 0.7),  # Leipzig -> Graz
    ("2002", "3000"): (2, 0.5),  # Rotterdam -> Hannover
    ("2002", "3001"): (2, 0.4),  # Rotterdam -> Koeln
    ("2002", "3002"): (3, 0.7),  # Rotterdam -> Muenchen
    ("2002", "3003"): (1, 0.3),  # Rotterdam -> Utrecht
    ("2002", "3004"): (4, 0.9),  # Rotterdam -> Graz
    ("2003", "3000"): (4, 0.9),  # Wien -> Hannover
    ("2003", "3001"): (4, 0.8),  # Wien -> Koeln
    ("2003", "3002"): (2, 0.5),  # Wien -> Muenchen
    ("2003", "3003"): (5, 1.0),  # Wien -> Utrecht
    ("2003", "3004"): (1, 0.3),  # Wien -> Graz
}

# Which bottling plant supplies which DC, in order of preference. A DC falls
# back to the next plant in the list if the family is not produced at the first.
DC_SOURCING_PREFERENCE: dict[str, tuple[str, ...]] = {
    "3000": ("2000", "2001", "2002", "2003"),
    "3001": ("2000", "2002", "2001", "2003"),
    "3002": ("2001", "2003", "2000", "2002"),
    "3003": ("2002", "2000", "2001", "2003"),
    "3004": ("2003", "2001", "2002", "2000"),
}

# In-house production time (days) by echelon -- MARC-DZEIT.
PRODUCTION_DAYS = {
    ECHELON_CENTRAL: (10, 16),  # concentrate batching + QA release
    ECHELON_BOTTLING: (2, 5),  # bottling campaign
}

# External procurement lead time (days) for what plant 1000 buys in -- MARC-PLIFZ.
EXTERNAL_LT_CONCENTRATE_INPUT = (21, 35)
EXTERNAL_LT_PACKAGING = (14, 28)

# ---------------------------------------------------------------------------
# Material portfolio
# ---------------------------------------------------------------------------
# SAP number ranges by material type, the way a real system is set up:
#   10xxxxxx  ROH   packaging (bought in)
#   20xxxxxx  HALB  concentrate (produced at 1000)
#   30xxxxxx  FERT  finished beverage (produced at bottling plants)

MATNR_RANGE_ROH = 10_000_000
MATNR_RANGE_HALB = 20_000_000
MATNR_RANGE_FERT = 30_000_000

PROFILE_STABLE = "STABLE"
PROFILE_SEASONAL = "SEASONAL"
PROFILE_VOLATILE = "VOLATILE"
PROFILE_INTERMITTENT = "INTERMITTENT"


@dataclass(frozen=True)
class Family:
    """A beverage product family: one concentrate + one finished good."""

    code: str
    name_de: str
    name_en: str
    segment: str
    profile: str
    base_daily_cases: float  # network-wide, before volume calibration
    cv: float  # coefficient of variation of daily demand
    season_amplitude: float  # 0 = flat, 0.6 = +/-60% over the year
    season_peak_doy: int  # day of year of the seasonal peak
    trend_per_year: float  # +0.10 = growing 10% p.a.
    promo_rate: float  # probability of a promotion week starting
    bottle_size_l: float
    pack_size: int  # bottles per case
    conc_l_per_case: float  # concentrate litres per case of finished goods
    price_fg_eur: float  # standard price per case
    price_conc_eur: float  # standard price per litre of concentrate


# Seasonal peaks: 196 = mid-July (summer), 345 = mid-December (winter).
#
# On concentrate quantities: beverage concentrate is genuinely concentrated --
# a litre of cola concentrate makes on the order of a hundred litres of finished
# drink. The figures below are set so that the concentrate in one case costs
# between 6% and 30% of that case's standard price, which is the range a real
# recipe costing lands in. Value has to increase down the chain; if the input
# were worth more than the output the whole valuation would be nonsense.
FAMILIES: tuple[Family, ...] = (
    # code    name_de                  name_en                segment    profile              vol    cv   amp  peak  trend promo  size pack  conc   p_fg  p_conc
    Family("COLA", "Cola Classic", "Cola Classic", "COLA", PROFILE_STABLE, 4200, 0.22, 0.18, 196, 0.01, 0.06, 1.0, 12, 0.097, 6.40, 14.50),
    Family("COLZ", "Cola Zero", "Cola Zero", "COLA", PROFILE_STABLE, 2600, 0.24, 0.20, 196, 0.06, 0.08, 1.0, 12, 0.091, 6.55, 15.80),
    Family("ORAN", "Orangen-Limonade", "Orange Soda", "SOFT", PROFILE_SEASONAL, 1900, 0.30, 0.45, 196, 0.00, 0.09, 1.0, 12, 0.111, 6.10, 13.20),
    Family("LEMO", "Zitronen-Limonade", "Lemon Soda", "SOFT", PROFILE_SEASONAL, 1500, 0.32, 0.48, 196, -0.02, 0.09, 1.0, 12, 0.113, 6.05, 12.90),
    Family("APSC", "Apfelschorle", "Apple Spritzer", "JUICE", PROFILE_STABLE, 3100, 0.21, 0.25, 196, 0.03, 0.05, 1.0, 12, 0.190, 7.20, 11.40),
    Family("WACL", "Mineralwasser Classic", "Sparkling Water", "WATER", PROFILE_SEASONAL, 5200, 0.26, 0.42, 196, 0.02, 0.04, 1.0, 12, 0.074, 3.90, 4.20),
    Family("WAMD", "Mineralwasser Medium", "Medium Water", "WATER", PROFILE_SEASONAL, 3400, 0.27, 0.40, 196, 0.01, 0.04, 1.0, 12, 0.073, 3.85, 4.20),
    Family("WAST", "Mineralwasser Still", "Still Water", "WATER", PROFILE_STABLE, 2800, 0.23, 0.30, 196, 0.04, 0.03, 1.5, 6, 0.054, 3.60, 4.00),
    Family("ENOR", "Energy Original", "Energy Original", "ENERGY", PROFILE_VOLATILE, 1400, 0.55, 0.15, 196, 0.12, 0.22, 0.33, 24, 0.080, 16.80, 42.00),
    Family("ENZE", "Energy Zero", "Energy Zero", "ENERGY", PROFILE_VOLATILE, 900, 0.60, 0.15, 196, 0.18, 0.24, 0.33, 24, 0.077, 17.20, 44.50),
    Family("ETPF", "Eistee Pfirsich", "Iced Tea Peach", "TEA", PROFILE_SEASONAL, 2200, 0.34, 0.55, 203, 0.05, 0.12, 1.5, 6, 0.064, 5.40, 18.60),
    Family("ETZI", "Eistee Zitrone", "Iced Tea Lemon", "TEA", PROFILE_SEASONAL, 1700, 0.36, 0.52, 203, 0.03, 0.12, 1.5, 6, 0.065, 5.35, 18.20),
    Family("GING", "Ginger Ale", "Ginger Ale", "MIXER", PROFILE_STABLE, 520, 0.38, 0.22, 196, 0.02, 0.07, 0.5, 24, 0.090, 11.90, 26.40),
    Family("TONI", "Tonic Water", "Tonic Water", "MIXER", PROFILE_VOLATILE, 610, 0.42, 0.28, 196, 0.15, 0.10, 0.5, 24, 0.088, 12.40, 28.10),
    Family("BILE", "Bitter Lemon", "Bitter Lemon", "MIXER", PROFILE_INTERMITTENT, 180, 0.85, 0.30, 196, -0.05, 0.05, 0.5, 24, 0.089, 12.10, 27.30),
    Family("MULT", "Multivitamin-Saft", "Multivitamin Juice", "JUICE", PROFILE_STABLE, 1100, 0.28, 0.20, 30, 0.01, 0.06, 1.0, 12, 0.085, 9.60, 31.50),
    Family("KIRS", "Kirsch-Nektar", "Cherry Nectar", "JUICE", PROFILE_INTERMITTENT, 240, 0.90, 0.25, 40, -0.08, 0.04, 1.0, 12, 0.082, 10.20, 34.80),
    Family("RHAB", "Rhabarber-Limo", "Rhubarb Soda", "SOFT", PROFILE_VOLATILE, 380, 0.75, 0.60, 175, 0.35, 0.18, 0.5, 24, 0.090, 13.50, 29.90),
    Family("ISOT", "Sport Isotonic", "Sport Isotonic", "SPORT", PROFILE_SEASONAL, 700, 0.45, 0.50, 182, 0.08, 0.14, 0.5, 24, 0.081, 14.60, 36.20),
    Family("WPUN", "Winterpunsch alkoholfrei", "Winter Punch", "SEASONAL", PROFILE_INTERMITTENT, 300, 1.05, 0.95, 345, 0.06, 0.20, 1.0, 6, 0.078, 11.80, 39.40),
)

FAMILIES_BY_CODE = {f.code: f for f in FAMILIES}

# Which bottling plants produce which family. Deliberately not uniform: real
# networks specialise, which is exactly what makes the sourcing tree interesting.
FAMILY_PRODUCTION_PLANTS: dict[str, tuple[str, ...]] = {
    "COLA": ("2000", "2001"),
    "COLZ": ("2000", "2001"),
    "ORAN": ("2001", "2002"),
    "LEMO": ("2001",),
    "APSC": ("2000", "2003"),
    "WACL": ("2000", "2001", "2002"),
    "WAMD": ("2001", "2002"),
    "WAST": ("2000", "2002"),
    "ENOR": ("2002",),
    "ENZE": ("2002",),
    "ETPF": ("2001", "2003"),
    "ETZI": ("2001",),
    "GING": ("2003",),
    "TONI": ("2003",),
    "BILE": ("2003",),
    "MULT": ("2000",),
    "KIRS": ("2000",),
    "RHAB": ("2002",),
    "ISOT": ("2002", "2003"),
    "WPUN": ("2003",),
}


@dataclass(frozen=True)
class Packaging:
    """A bought-in packaging material, stocked at the bottling plants."""

    code: str
    name_de: str
    name_en: str
    group: str  # PREFORM | CLOSURE | LABEL | SECONDARY
    matkl: str
    price_eur: float  # per piece
    moq: int  # supplier minimum order quantity (pieces)


PACKAGING: tuple[Packaging, ...] = (
    Packaging("PRF033", "PET-Preform 0,33L", "PET preform 0.33L", "PREFORM", "VERP-PRF", 0.038, 250_000),
    Packaging("PRF050", "PET-Preform 0,5L", "PET preform 0.5L", "PREFORM", "VERP-PRF", 0.045, 250_000),
    Packaging("PRF100", "PET-Preform 1,0L", "PET preform 1.0L", "PREFORM", "VERP-PRF", 0.062, 200_000),
    Packaging("PRF150", "PET-Preform 1,5L", "PET preform 1.5L", "PREFORM", "VERP-PRF", 0.078, 200_000),
    Packaging("CLS28S", "Verschluss 28mm Standard", "Closure 28mm standard", "CLOSURE", "VERP-CLS", 0.012, 500_000),
    Packaging("CLS28L", "Verschluss 28mm Leicht", "Closure 28mm lightweight", "CLOSURE", "VERP-CLS", 0.009, 500_000),
    Packaging("CLS38S", "Verschluss 38mm Sport", "Closure 38mm sport", "CLOSURE", "VERP-CLS", 0.028, 200_000),
    Packaging("CLSALU", "Aluminium-Schraubverschluss", "Aluminium screw cap", "CLOSURE", "VERP-CLS", 0.041, 150_000),
    Packaging("LBLCOL", "Etikett Cola-Sortiment", "Label cola range", "LABEL", "VERP-LBL", 0.006, 300_000),
    Packaging("LBLWAT", "Etikett Wasser-Sortiment", "Label water range", "LABEL", "VERP-LBL", 0.005, 300_000),
    Packaging("LBLJUI", "Etikett Saft-Sortiment", "Label juice range", "LABEL", "VERP-LBL", 0.007, 250_000),
    Packaging("LBLENE", "Etikett Energy-Sortiment", "Label energy range", "LABEL", "VERP-LBL", 0.011, 150_000),
    Packaging("LBLTEA", "Etikett Eistee-Sortiment", "Label iced tea range", "LABEL", "VERP-LBL", 0.007, 200_000),
    Packaging("LBLMIX", "Etikett Mixer-Sortiment", "Label mixer range", "LABEL", "VERP-LBL", 0.009, 100_000),
    Packaging("SHRINK", "Schrumpffolie", "Shrink film", "SECONDARY", "VERP-SEK", 0.031, 100_000),
    Packaging("TRAY12", "Tray 12er", "Tray 12-pack", "SECONDARY", "VERP-SEK", 0.115, 80_000),
    Packaging("TRAY24", "Tray 24er", "Tray 24-pack", "SECONDARY", "VERP-SEK", 0.148, 60_000),
    Packaging("CART06", "Karton 6er", "Carton 6-pack", "SECONDARY", "VERP-SEK", 0.210, 50_000),
    Packaging("GRIP12", "Tragegriff 12er", "Carry handle 12-pack", "SECONDARY", "VERP-SEK", 0.026, 120_000),
    Packaging("PALLAY", "Palettenzwischenlage", "Pallet interlayer", "SECONDARY", "VERP-SEK", 0.340, 20_000),
)

PACKAGING_BY_CODE = {p.code: p for p in PACKAGING}

# Bill of material: which packaging a family consumes, keyed by bottle size and
# segment. Quantities per case are derived in generate_sap_data from pack_size.
PREFORM_BY_SIZE = {0.33: "PRF033", 0.5: "PRF050", 1.0: "PRF100", 1.5: "PRF150"}
CLOSURE_BY_SEGMENT = {
    "COLA": "CLS28S",
    "SOFT": "CLS28S",
    "WATER": "CLS28L",
    "JUICE": "CLSALU",
    "ENERGY": "CLS28S",
    "TEA": "CLS38S",
    "MIXER": "CLS28S",
    "SPORT": "CLS38S",
    "SEASONAL": "CLSALU",
}
LABEL_BY_SEGMENT = {
    "COLA": "LBLCOL",
    "SOFT": "LBLCOL",
    "WATER": "LBLWAT",
    "JUICE": "LBLJUI",
    "ENERGY": "LBLENE",
    "TEA": "LBLTEA",
    "MIXER": "LBLMIX",
    "SPORT": "LBLENE",
    "SEASONAL": "LBLJUI",
}
SECONDARY_BY_PACK = {6: "CART06", 12: "TRAY12", 24: "TRAY24"}

# ---------------------------------------------------------------------------
# As-is planning policy
# ---------------------------------------------------------------------------
# This is what the fictional company runs today, and what milestone 3 uses as
# the baseline. Every location plans on its own, against its own full lead time.

REVIEW_PERIOD_DAYS = {ECHELON_DC: 3, ECHELON_BOTTLING: 7, ECHELON_CENTRAL: 14}

# ---------------------------------------------------------------------------
# Service levels
# ---------------------------------------------------------------------------
# THE COMMITMENT. This is the promise made to customers, and it is a constraint
# rather than a lever: it is held identical and fixed in the baseline and in the
# optimised scenario. If it were allowed to differ between them, any reported
# saving would be meaningless -- you can always free up cash by serving
# customers worse, and that is not what this project claims to do.
#
# Every scenario in this repository holds the customer-facing DCs to this
# figure. Milestone 5 then verifies by simulation that the *realised* fill rate
# really is the same under both policies, because an assumed service level and
# an achieved one are not the same thing.
CUSTOMER_SERVICE_LEVEL = 0.99

# A note on what that 99% means, because the two definitions differ materially:
# this is a CYCLE service level -- the probability of not running out during any
# one replenishment cycle. The realised FILL RATE, the share of demand served
# from stock, comes out higher (around 99.4% here) because a stockout late in a
# cycle affects only the demand still to come. Quoting a cycle service level as
# though it were a fill rate is one of the most common ways inventory targets
# get misread.

# What the planners *assumed* when the safety stocks now sitting in MARC were
# first calculated, years before the commitment was raised to 99%. Used only by
# the generator, to produce a legacy EISBE that nobody has recalculated since.
# It is deliberately not the planning target: safety stocks going stale after a
# service target is raised is one of the most common findings in this work.
LEGACY_SERVICE_LEVEL_ASSUMPTION = 0.975

# Upstream service levels are NOT a policy input. In the baseline every location
# gets the same target, because single-echelon planning has no mechanism to
# trade one location off against another. In the multi-echelon scenario the
# customer-facing figure above is pinned and the upstream levels are *derived*
# by the optimiser -- they are decision variables, not assumptions.
#
# The values below are only the judgement-based profile an experienced planner
# might set by hand. They exist as a comparison point, never as the answer.
JUDGEMENT_SERVICE_LEVEL = {
    ECHELON_DC: CUSTOMER_SERVICE_LEVEL,  # pinned: the customer promise
    ECHELON_BOTTLING: 0.95,
    ECHELON_CENTRAL: 0.90,
}

# And the question that profile begs: if 95% upstream costs the customer
# nothing, why 95%? Sweeping the upstream level down to 50% -- which is z = 0,
# meaning no upstream safety stock whatsoever -- costs 0.05 percentage points of
# customer fill rate and releases several million euro. See
# `simulate.upstream_service_sweep`, which measures it rather than assuming it.
#
# The reason it works is not that upstream protection is unnecessary. It is that
# upstream stages are already protected by their cycle and lot-size stock, which
# no safety-stock formula accounts for, and that the customer-facing buffer
# absorbs the misses that do get through. Buffering once, at the customer, beats
# buffering at every stage.
DC_BUFFERED_SERVICE_LEVEL = {
    ECHELON_DC: CUSTOMER_SERVICE_LEVEL,  # pinned: the customer promise
    ECHELON_BOTTLING: 0.50,  # z = 0: cycle stock only, no safety stock
    ECHELON_CENTRAL: 0.50,
}

# Lot sizing: coverage in days used to derive the fixed rounding value (MARC-BSTRF).
LOT_SIZE_COVERAGE_DAYS = {ECHELON_DC: 7, ECHELON_BOTTLING: 14, ECHELON_CENTRAL: 21}

# Deliveries and production run on working days only.
WORKING_WEEKDAYS = (0, 1, 2, 3, 4)  # Monday .. Friday

# ---------------------------------------------------------------------------
# Data quality knobs
# ---------------------------------------------------------------------------
# The realistic defects deliberately injected into the raw extract. Every one of
# these has to be handled by src/extract.py, and each is documented in
# docs/data_quality.md. Set them all to 0.0 to get a clean extract.

DQ = {
    "eisbe_never_maintained": 0.15,  # share of MARC rows with EISBE = 0
    "eisbe_stale_factor_share": 0.25,  # share of MARC rows whose EISBE is badly off
    "plifz_missing_share": 0.08,  # PLIFZ = 0 although externally procured
    "duplicate_row_share": 0.004,  # exact duplicate rows in MSEG (export artefact)
    "orphan_movement_share": 0.002,  # movements for materials missing from MARA
    "reversal_share": 0.012,  # goods issues cancelled by a reversal movement
    "blank_lgort_share": 0.03,  # movements without a storage location
}

# Movement types that appear in the extract. Only the consumption-relevant ones
# may be counted as demand -- the rest is noise that has to be filtered out.
BWART_GOODS_RECEIPT_PRODUCTION = "101"
BWART_GOODS_RECEIPT_REVERSAL = "102"
BWART_CONSUMPTION_ORDER = "261"
BWART_CONSUMPTION_ORDER_REVERSAL = "262"
BWART_STO_ISSUE = "641"
BWART_STO_ISSUE_REVERSAL = "642"
BWART_SALES_ISSUE = "601"
BWART_SALES_ISSUE_REVERSAL = "602"
BWART_COST_CENTRE_ISSUE = "201"  # noise: samples, lab, marketing -- not demand
BWART_SCRAPPING = "551"  # noise: write-offs -- not demand
BWART_TRANSFER_MAT_TO_MAT = "309"  # noise: rebooking -- not demand

DEMAND_BWART = {BWART_SALES_ISSUE, BWART_CONSUMPTION_ORDER, BWART_STO_ISSUE}
REVERSAL_OF = {
    BWART_GOODS_RECEIPT_REVERSAL: BWART_GOODS_RECEIPT_PRODUCTION,
    BWART_CONSUMPTION_ORDER_REVERSAL: BWART_CONSUMPTION_ORDER,
    BWART_STO_ISSUE_REVERSAL: BWART_STO_ISSUE,
    BWART_SALES_ISSUE_REVERSAL: BWART_SALES_ISSUE,
}
