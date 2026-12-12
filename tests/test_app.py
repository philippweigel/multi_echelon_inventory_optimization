"""The Streamlit app, executed rather than merely imported.

`test_scenario.py` proves the arithmetic. These tests prove the page actually
runs it: a chart encoding that references a column which no longer exists, or a
metric formatted from a key that was renamed, raises at render time and nowhere
else. Streamlit's own harness runs the script end to end without a browser.

The interesting assertions are the last two. They check that moving one slider
reproduces the study's central trade-off, and that the app never claims to have
simulated something it did not.
"""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit", reason="app dependencies are optional")

from streamlit.testing.v1 import AppTest  # noqa: E402

from src import config as cfg  # noqa: E402

APP = str(cfg.PROJECT_ROOT / "app" / "streamlit_app.py")
TIMEOUT = 180


def _run():
    return AppTest.from_file(APP, default_timeout=TIMEOUT).run()


def _metrics(app) -> dict[str, str]:
    return {m.label: m.value for m in app.metric}


@pytest.fixture(scope="module")
def app():
    return _run()


def test_the_page_renders(app):
    assert not app.exception, [e.value for e in app.exception]
    assert [t.label for t in app.tabs] == [
        "Try it: guess the safety days", "Game: Monte Carlo placement",
        "How do SEIO and MEIO work?", "Start here: the idea in 2 minutes", "Next: a simple network", "Scenario",
        "What money can't buy", "What is MEIO?"]


def test_the_ceiling_is_reported_to_the_digit_that_makes_the_point(app):
    """99.4% would be unremarkable. 99.4079%, unchanged at 5x, 8x and 12x, is
    the whole finding, so the app has to show enough decimals to carry it."""
    assert _metrics(app)["The ceiling"] == "99.4079%"


def test_moving_one_slider_reproduces_the_studys_trade_off():
    """The point of building this at all.

    At an upstream target of 50% the network holds far less and misses a
    noticeable share of *internal* promises. At 99% it holds much more and
    misses almost none. The customer sees essentially the same service either
    way -- which is the argument, made by dragging one control.
    """
    lean = _run()
    lean_capital = _metrics(lean)["Your scenario"]
    lean_late = _metrics(lean)["Internal delivery promises missed"]
    lean_fill = _metrics(lean)["Simulated fill rate"]

    protected = _run()
    protected.sidebar.slider[1].set_value(0.99).run()
    assert not protected.exception, [e.value for e in protected.exception]
    protected_late = _metrics(protected)["Internal delivery promises missed"]
    protected_fill = _metrics(protected)["Simulated fill rate"]

    def millions(text: str) -> float:
        return float(text.replace("€", "").replace("M", "").replace(",", ""))

    assert millions(lean_capital) < millions(_metrics(protected)["Your scenario"])
    assert float(lean_late.rstrip("%")) > float(protected_late.rstrip("%")) + 5
    # The customer barely notices, which is the entire point.
    assert abs(float(lean_fill.rstrip("%"))
               - float(protected_fill.rstrip("%"))) < 0.1


def test_the_app_never_implies_it_simulated_what_it_did_not():
    """Euros are recomputed live; fill rates cannot be.

    At an upstream level that was actually simulated the app says so. At one
    between simulated points it must say that it interpolated -- otherwise a
    visitor reasonably reads a live-looking number as a live result, which is
    exactly the confusion the study exists to avoid.
    """
    exact = _run()
    captions = " ".join(c.value for c in exact.caption)
    assert "simulated directly" in captions

    between = _run()
    between.sidebar.slider[1].set_value(0.73).run()
    assert not between.exception, [e.value for e in between.exception]
    captions = " ".join(c.value for c in between.caption)
    assert "Interpolated between simulated points" in captions
    assert "fill rates are not" in captions


def test_leaving_the_coverage_gap_open_is_flagged_not_rewarded():
    """Unticking the fix makes the network *cheaper*, which is a trap.

    A scenario tool that showed only the euros would present today's worst
    data-quality defect as a saving. The app has to say what it costs.
    """
    app = _run()
    app.sidebar.checkbox[0].set_value(False).run()
    assert not app.exception, [e.value for e in app.exception]

    errors = " ".join(e.value for e in app.error)
    assert "coverage gap is left open" in errors
    assert "service ceiling" in errors


def test_analytic_and_simulated_figures_are_reconciled_on_the_page(app):
    """The app shows EUR 9.87M held today; the case study headlines EUR 10.62M.

    Both are right -- one is a closed form, the other a simulation -- but a
    visitor comparing them deserves to be told why they differ rather than
    left to assume one of them is wrong.
    """
    captions = " ".join(c.value for c in app.caption)
    assert "analytic" in captions.lower()
    assert "10.62" in captions and "9.87" in captions


def test_the_learning_tab_reacts_to_the_objective():
    """Switching the objective has to move the buffer on the page, not just
    the label -- otherwise the tab teaches nothing."""
    app = _run()
    radio = next(r for r in app.radio if r.key == "learn_objective")
    texts = {}
    for objective in ("inventory", "cost", "cash"):
        radio.set_value(objective).run()
        assert not app.exception, [e.value for e in app.exception]
        texts[objective] = next(m.value for m in app.markdown
                                if m.value.startswith("**Result:"))
    assert len(set(texts.values())) == 3
    assert "Central buffer at the DC" in texts["inventory"]
    assert "cross-dock" in texts["cost"]


def test_the_intro_tab_moves_the_buffer_and_reports_pooling():
    """Dragging the DC's promise has to move stock from the DC to the stores,
    and the jump button has to land on the cheapest end."""
    app = _run()
    promise = next(s for s in app.slider if s.key == "intro_promise")
    totals = {}
    for days in (0, 14):
        promise.set_value(days).run()
        assert not app.exception, [e.value for e in app.exception]
        totals[days] = _metrics(app)["Safety stock in the network"]
    assert totals[0] != totals[14]

    infos = " ".join(i.value for i in app.info)
    assert "Cheapest here: Central buffer at the DC" in infos

    next(b for b in app.button if b.key == "intro_jump").click().run()
    assert next(s for s in app.slider if s.key == "intro_promise").value == 0

    corr = next(s for s in app.slider if s.key == "intro_corr")
    corr.set_value(1.0).run()
    assert not app.exception, [e.value for e in app.exception]
    infos = " ".join(i.value for i in app.info)
    assert "Cheapest here: Every store for itself" in infos


def test_the_guess_tab_scores_a_guess_and_reveals_the_optimum():
    """A thin guess has to be flagged as missing the target, and revealing the
    optimum has to show what it would save."""
    app = _run()
    assert not app.exception, [e.value for e in app.exception]
    assert "MEIO safety stock" not in _metrics(app)

    # The default guess leaves Local C (90-day lead time) short of 99 %.
    assert any("Local C" in w.value for w in app.warning)

    next(t for t in app.toggle if t.key == "guess_reveal").set_value(True).run()
    assert not app.exception, [e.value for e in app.exception]
    metrics = _metrics(app)
    assert metrics["MEIO safety stock"] == "1,086 units"
    assert metrics["MEIO saves vs SEIO"] == "111 units"
    assert "Keep no buffer at the central warehouse" in " ".join(i.value for i in app.info)

    # A cheap central warehouse flips the optimum to a central buffer.
    next(n for n in app.number_input if n.key == "guess_cost_central").set_value(1.0).run()
    assert not app.exception, [e.value for e in app.exception]
    assert "Keep a buffer at the central warehouse" in " ".join(
        i.value for i in app.info)


def test_view_guess_shows_only_the_guess_tab():
    """`?view=guess` is the link to hand out as a first example."""
    at = AppTest.from_file(APP, default_timeout=TIMEOUT)
    at.query_params["view"] = "guess"
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert [t.label for t in at.tabs] == [
        "Try it: guess the safety days", "How does it work?"]
    assert len(at.sidebar.slider) == 0
    assert "Your safety stock" in _metrics(at)


def test_lead_time_swing_raises_the_optimum():
    at = _run()
    next(t for t in at.toggle if t.key == "guess_reveal").set_value(True).run()
    before = _metrics(at)["MEIO safety stock"]
    next(n for n in at.number_input if n.key == "guess_ltstd_local_c").set_value(10.0).run()
    assert not at.exception, [e.value for e in at.exception]
    assert _metrics(at)["MEIO safety stock"] != before


def test_the_how_tab_walks_through_seio_and_meio():
    at = _run()
    text = " ".join(m.value for m in at.markdown)
    assert "Step 3 · SEIO" in text and "Step 4 · MEIO" in text
    successes = " ".join(x.value for x in at.success)
    assert "MEIO picks **option B**" in successes          # one store
    assert "MEIO picks option A, the same as SEIO" in successes   # four stores
    next(sl for sl in at.slider if sl.key == "how_stores").set_value(2).run()
    assert not at.exception, [e.value for e in at.exception]
    assert "MEIO picks option B and saves" in " ".join(x.value for x in at.success)


def test_the_game_reveals_an_answer_and_an_explanation():
    """Locking in a guess runs the whole grid and explains it, with no API key."""
    app = AppTest.from_file(APP, default_timeout=TIMEOUT)
    app.query_params["view"] = "game"
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    app.button(key="mc_reveal").click().run()
    assert not app.exception, [e.value for e in app.exception]
    text = " ".join(m.value for m in app.markdown)
    assert "of the safety stock" in text
    assert "central warehouse" in text
    assert "Common practice holds" in _metrics(app)
