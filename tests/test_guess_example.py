"""The guess-vs-optimum network behind the app's first tab.

The tab makes three claims on screen: the optimum reaches 99 % everywhere, a
guess is scored on the same model (so the optimum's own safety days score
exactly 99 %), and the cheapest setting is never beaten by any other promise.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from src import guess_example as ge


@pytest.fixture(scope="module")
def net() -> ge.GuessNetwork:
    return ge.GuessNetwork()


def test_defaults_match_the_brief(net):
    assert [loc.lead_time for loc in net.locals] == [5, 14, 90]
    assert ge.SUPPLIER_LEAD_TIME == 14
    assert ge.SERVICE_LEVEL == 0.99


def test_the_optimum_is_the_cheapest_promise(net):
    best = ge.optimum(net)
    assert all(best.holding_cost <= s.holding_cost + 1e-9 for s in ge.all_promises(net))
    assert best.promise in (0, ge.SUPPLIER_LEAD_TIME)   # concave: always an end


@pytest.mark.parametrize("promise", [0, 5, 14])
def test_a_99_percent_setting_scores_99_percent(net, promise):
    """Feeding a setting's own safety days back in must reproduce it."""
    s = ge.at_promise(net, promise)
    scored = ge.evaluate_guess(net, s.safety_days(net))
    assert scored.promise == pytest.approx(promise)
    for v in scored.service.values():
        assert v == pytest.approx(ge.SERVICE_LEVEL)
    assert scored.holding_cost == pytest.approx(s.holding_cost)


def test_defaults_put_nothing_central_and_cheap_central_flips_it(net):
    assert ge.optimum(net).promise == ge.SUPPLIER_LEAD_TIME
    cheap = replace(net, central_holding_cost=1.0)
    assert ge.optimum(cheap).promise == 0


def test_a_thin_central_buffer_delays_the_locals(net):
    days = ge.optimum(replace(net, central_holding_cost=1.0)).safety_days(net)
    thin = dict(days, **{ge.CENTRAL: 0.0})
    scored = ge.evaluate_guess(net, thin)
    assert scored.promise == pytest.approx(ge.SUPPLIER_LEAD_TIME)
    assert all(v < ge.SERVICE_LEVEL for v in scored.service.values())


def test_more_stock_never_lowers_service(net):
    base = {ge.CENTRAL: 2.0, "Local A": 2.0, "Local B": 4.0, "Local C": 11.0}
    more = {k: v + 1 for k, v in base.items()}
    a, b = ge.evaluate_guess(net, base), ge.evaluate_guess(net, more)
    assert all(b.service[n] >= a.service[n] for n in a.service)
    assert b.total_units > a.total_units


def test_central_safety_days_use_pooled_demand(net):
    s = ge.evaluate_guess(net, {ge.CENTRAL: 1.0})
    assert s.units[ge.CENTRAL] == pytest.approx(net.central_mean)


def _with_lead_time_swing(net, supplier=3.0, local=2.0):
    return replace(net, supplier_lead_time_std=supplier,
                   locals=tuple(replace(loc, lead_time_std=local) for loc in net.locals))


@pytest.mark.parametrize("promise", [0, 7, 14])
def test_lead_time_swing_round_trips_too(net, promise):
    swung = _with_lead_time_swing(net)
    s = ge.at_promise(swung, promise)
    scored = ge.evaluate_guess(swung, s.safety_days(swung))
    assert scored.promise == pytest.approx(promise)
    for v in scored.service.values():
        assert v == pytest.approx(ge.SERVICE_LEVEL)


def test_lead_time_swing_needs_more_stock(net):
    swung = _with_lead_time_swing(net)
    for promise in (0, 14):
        assert ge.at_promise(swung, promise).total_units > ge.at_promise(net, promise).total_units
    # And the same guess serves worse when deliveries are unreliable.
    guess = {ge.CENTRAL: 5.0, "Local A": 3.0, "Local B": 5.0, "Local C": 10.0}
    plain, unreliable = ge.evaluate_guess(net, guess), ge.evaluate_guess(swung, guess)
    assert all(unreliable.service[n] < plain.service[n] for n in plain.service)


def test_lead_time_term_matches_the_textbook_formula(net):
    """At promise 0 each local covers its own lead time:
    SS = z * sqrt(L * sigma_d^2 + d^2 * sigma_L^2)."""
    swung = _with_lead_time_swing(net, supplier=0.0, local=4.0)
    s = ge.at_promise(swung, 0)
    for loc in swung.locals:
        expected = swung.z * (loc.lead_time * loc.daily_std ** 2
                              + loc.daily_mean ** 2 * 4.0 ** 2) ** 0.5
        assert s.units[loc.name] == pytest.approx(expected)


def test_single_echelon_covers_each_own_lead_time(net):
    seio = ge.single_echelon(net)
    assert seio.units[ge.CENTRAL] == pytest.approx(
        net.z * net.central_std * ge.SUPPLIER_LEAD_TIME ** 0.5)
    for loc in net.locals:
        assert seio.units[loc.name] == pytest.approx(
            net.z * loc.daily_std * loc.lead_time ** 0.5)
    assert all(v == pytest.approx(ge.SERVICE_LEVEL) for v in seio.service.values())


def test_meio_never_does_worse_than_seio(net):
    for change in ({}, {"central_holding_cost": 1.0}, {"local_holding_cost": 10.0}):
        n = replace(net, **change)
        assert ge.optimum(n).holding_cost <= ge.single_echelon(n).holding_cost + 1e-9


def test_summary_measures_against_the_reference(net):
    settings = {"SEIO": ge.single_echelon(net), "MEIO": ge.optimum(net)}
    table = ge.summary(settings, "MEIO").set_index("setting")
    assert table.loc["MEIO", "extra_units"] == 0
    assert table.loc["SEIO", "extra_units"] == pytest.approx(
        settings["SEIO"].total_units - settings["MEIO"].total_units)
    assert len(ge.comparison(net, settings)) == 2 * len(net.names)
