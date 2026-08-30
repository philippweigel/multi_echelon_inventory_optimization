"""
Sanity checks on the modelled world itself.

These guard against errors that produce a perfectly working pipeline over a
network that could not exist -- the kind of thing that survives every technical
test and then falls apart the moment somebody with domain knowledge reads the
numbers.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config as cfg


def _component_cost_per_case(fam: cfg.Family) -> tuple[float, float]:
    """(concentrate cost, packaging cost) for one case of finished goods."""
    conc = fam.conc_l_per_case * fam.price_conc_eur
    pkg = cfg.PACKAGING_BY_CODE[cfg.PREFORM_BY_SIZE[fam.bottle_size_l]].price_eur * fam.pack_size
    pkg += cfg.PACKAGING_BY_CODE[cfg.CLOSURE_BY_SEGMENT[fam.segment]].price_eur * fam.pack_size
    pkg += cfg.PACKAGING_BY_CODE[cfg.LABEL_BY_SEGMENT[fam.segment]].price_eur * fam.pack_size
    pkg += cfg.PACKAGING_BY_CODE[cfg.SECONDARY_BY_PACK[fam.pack_size]].price_eur
    return conc, pkg


@pytest.mark.parametrize("fam", cfg.FAMILIES, ids=[f.code for f in cfg.FAMILIES])
def test_value_increases_down_the_chain(fam: cfg.Family):
    """A case cannot be worth less than the materials that go into it.

    Guards the failure this test was written for: concentrate priced per litre
    against a dilution ratio that made the input more valuable than the output.
    """
    conc, pkg = _component_cost_per_case(fam)
    assert conc + pkg < fam.price_fg_eur, (
        f"{fam.code}: components cost EUR {conc + pkg:.2f} but the case is valued "
        f"at EUR {fam.price_fg_eur:.2f}"
    )


@pytest.mark.parametrize("fam", cfg.FAMILIES, ids=[f.code for f in cfg.FAMILIES])
def test_concentrate_is_a_plausible_share_of_recipe_cost(fam: cfg.Family):
    conc, _ = _component_cost_per_case(fam)
    share = conc / fam.price_fg_eur
    assert 0.03 <= share <= 0.35, f"{fam.code}: concentrate is {share:.1%} of case value"


@pytest.mark.parametrize("fam", cfg.FAMILIES, ids=[f.code for f in cfg.FAMILIES])
def test_every_family_is_produced_somewhere(fam: cfg.Family):
    plants = cfg.FAMILY_PRODUCTION_PLANTS[fam.code]
    assert plants, f"{fam.code} has no production plant"
    assert set(plants) <= set(cfg.BOTTLING_WERKS)


def test_every_dc_can_be_supplied_for_every_family():
    """The sourcing preference must resolve for every combination, and the
    resulting lane must have a transit time."""
    for dc in cfg.DC_WERKS:
        for fam in cfg.FAMILIES:
            producers = set(cfg.FAMILY_PRODUCTION_PLANTS[fam.code])
            chosen = next(
                (p for p in cfg.DC_SOURCING_PREFERENCE[dc] if p in producers), None
            )
            assert chosen is not None, f"{dc} cannot source {fam.code}"
            assert (chosen, dc) in cfg.TRANSIT_DAYS, f"no lane {chosen} -> {dc}"


def test_every_bottling_plant_is_supplied_from_the_central_plant():
    for werks in cfg.BOTTLING_WERKS:
        assert (cfg.CENTRAL_WERKS, werks) in cfg.TRANSIT_DAYS


def test_service_levels_are_ordered_customer_first():
    """The customer-facing promise is the binding one; upstream stages are free
    to sit lower. If this inverts, the optimisation is being asked to protect
    the wrong end of the chain."""
    t = cfg.JUDGEMENT_SERVICE_LEVEL
    assert t[cfg.ECHELON_DC] >= t[cfg.ECHELON_BOTTLING] >= t[cfg.ECHELON_CENTRAL]
    assert all(0.5 < v < 1.0 for v in t.values())


def test_the_customer_commitment_is_pinned_at_the_dcs():
    """The one number that must never differ between scenarios.

    Every saving this project reports is conditional on serving customers
    exactly as well as before. If the DC service level were allowed to drift
    between the baseline and the optimised run, the comparison would be
    measuring a service cut rather than an improvement in how stock is placed.
    """
    assert cfg.JUDGEMENT_SERVICE_LEVEL[cfg.ECHELON_DC] == cfg.CUSTOMER_SERVICE_LEVEL
    assert 0.90 <= cfg.CUSTOMER_SERVICE_LEVEL < 1.0


def test_legacy_assumption_is_distinct_from_the_current_commitment():
    """Two different things that a single constant used to conflate.

    LEGACY_SERVICE_LEVEL_ASSUMPTION is what the safety stocks in MARC were
    originally calculated against. CUSTOMER_SERVICE_LEVEL is what the business
    commits to now. Collapsing them would hide the finding that the maintained
    safety stocks were never recalculated after the target was raised.
    """
    assert cfg.LEGACY_SERVICE_LEVEL_ASSUMPTION < cfg.CUSTOMER_SERVICE_LEVEL


def test_material_number_ranges_do_not_overlap():
    ranges = [cfg.MATNR_RANGE_ROH, cfg.MATNR_RANGE_HALB, cfg.MATNR_RANGE_FERT]
    assert ranges == sorted(ranges)
    # 60 materials, spaced by at most 17 -- comfortably inside each range.
    assert cfg.MATNR_RANGE_ROH + 17 * len(cfg.PACKAGING) < cfg.MATNR_RANGE_HALB
    assert cfg.MATNR_RANGE_HALB + 13 * len(cfg.FAMILIES) < cfg.MATNR_RANGE_FERT


def test_portfolio_covers_every_demand_profile():
    profiles = {f.profile for f in cfg.FAMILIES}
    assert profiles == {
        cfg.PROFILE_STABLE, cfg.PROFILE_SEASONAL,
        cfg.PROFILE_VOLATILE, cfg.PROFILE_INTERMITTENT,
    }


def test_dc_size_factors_are_positive():
    dcs = [p for p in cfg.PLANTS if p.echelon == cfg.ECHELON_DC]
    assert len(dcs) == 5
    assert all(p.size_factor > 0 for p in dcs)
