"""The Monte Carlo placement game behind the app's game tab.

The tab claims that every split of the budget was simulated on the same
demand, that the recommendation is the best split that reaches the target,
and that keeping everything in one place fails. These tests hold it to that.
Small grids and few simulated years keep them fast.
"""

from __future__ import annotations

import numpy as np
import pytest

from src import mc_game as mg

FAST = mg.GameSettings(runs=40, step=10)


@pytest.fixture(scope="module")
def grid():
    return mg.run_all(FAST)


def test_defaults_match_the_brief():
    s = mg.GameSettings()
    assert s.lt_factory == 14
    assert s.lt_ldc == (3, 14, 30)
    assert s.target == 0.99


@pytest.mark.parametrize("k, n", [(10, 286), (20, 1771)])
def test_every_split_is_enumerated_once(k, n):
    g = mg.splits(k)
    assert len(g) == n
    assert (g.sum(axis=1) == k).all()
    assert len({tuple(r) for r in g}) == n


def test_no_local_safety_stock_runs_out_on_about_half_the_days():
    """With a CDC that never runs short and nothing extra locally, the shelf
    is empty roughly every other day."""
    res = mg.simulate(FAST, np.array([[1e6, 0, 0, 0]]))
    assert res["service"] == pytest.approx(np.full((1, 3), 0.5), abs=0.05)


def test_the_same_split_gives_the_same_answer():
    """Common random numbers: placement, not luck, separates the splits."""
    d = mg.demand(FAST)
    ss = np.array([[300.0, 200, 300, 400]])
    a, b = mg.simulate(FAST, ss, d), mg.simulate(FAST, ss, d)
    assert np.array_equal(a["service"], b["service"])


def test_more_local_stock_never_hurts_that_ldc():
    base = mg.simulate(FAST, np.array([[300.0, 100, 300, 400]]))
    more = mg.simulate(FAST, np.array([[300.0, 300, 300, 400]]))
    assert more["service"][0, 0] >= base["service"][0, 0]


def test_everything_central_fails_the_far_away_ldc(grid):
    ps = mg.per_share(grid)
    assert ps.iloc[-1]["worst_service"] < 0.7


def test_the_recommendation_is_the_cheapest_split_that_meets_the_target(grid):
    opt = mg.best(grid, "cost")
    assert opt["meets_target"]
    assert opt["cost"] == pytest.approx(grid[grid["meets_target"]]["cost"].min())
    assert 0 < opt["cdc_share"] < 100     # neither extreme


def test_the_service_objective_maximises_the_weakest_ldc(grid):
    assert mg.best(grid, "service")["worst_service"] == grid["worst_service"].max()


def test_common_practice_follows_the_textbook_formula():
    ss = mg.common_practice_ss(mg.GameSettings())
    assert ss.round().tolist() == [452, 121, 261, 382]


def test_the_network_view_needs_no_more_than_its_budget(grid):
    opt = mg.best(grid)
    small = mg.smallest_budget(FAST, opt)
    assert small is not None and small["meets_target"]
    assert small["budget"] <= FAST.budget + 1e-6


@pytest.mark.parametrize("lang, word", [("en", "central warehouse"),
                                        ("de", "Zentrallager")])
def test_the_template_names_the_answer(grid, lang, word):
    f = mg.facts(FAST, grid, 30, "cost", mg.common_practice(FAST),
                 mg.smallest_budget(FAST, mg.best(grid)))
    text = mg.template_explanation(f, lang)
    assert f"{f['recommended']['cdc_share_pct']}%" in text
    assert word in text
    assert "CDC" not in text and "LDC" not in text   # plain words only


def test_the_prompt_carries_the_numbers_and_the_language(grid):
    f = mg.facts(FAST, grid, 30)
    prompt = mg.claude_prompt(f, FAST, "de")
    assert "German" in prompt and '"recommended"' in prompt
