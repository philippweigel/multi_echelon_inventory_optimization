"""The concept illustrations quote the study's own numbers.

They are schematics, but a reader compares the euro figures in the pictures with
the text beside them. These tests keep the two from drifting apart, and check
that the module still draws.
"""

from __future__ import annotations

from src import concept_figures as cf
from src import config as cfg


def _readme() -> str:
    return (cfg.PROJECT_ROOT / "README.md").read_text(encoding="utf-8")


def test_the_waterfall_uses_the_equal_service_figures_quoted_in_the_readme():
    quoted = (f"€{cf.TODAY_EQUAL_SERVICE:.2f}M → €{cf.AFTER_RIGHT_SIZING:.2f}M → "
              f"€{cf.AFTER_RE_PLACING:.2f}M")
    assert quoted in _readme()


def test_the_two_steps_add_up_to_the_figures_in_the_text():
    step1 = cf.TODAY_EQUAL_SERVICE - cf.AFTER_RIGHT_SIZING
    step2 = cf.AFTER_RIGHT_SIZING - cf.AFTER_RE_PLACING
    assert round(step1, 1) == 3.2
    assert round(step2, 1) == 2.4


def test_network_placement_holds_no_safety_stock_upstream():
    assert cf.SAFETY_NETWORK["Concentrate works"] == 0
    assert cf.SAFETY_NETWORK["Bottling plants"] == 0
    assert sum(cf.SAFETY_NETWORK.values()) < sum(cf.SAFETY_TODAY.values())


def test_every_figure_renders(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "DOCS_IMG", tmp_path)
    cf.main()
    for name in ("concept", "pooling", "two_steps"):
        assert (tmp_path / f"{name}.png").stat().st_size > 0
        assert (tmp_path / f"{name}.svg").stat().st_size > 0
