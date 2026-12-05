"""The step-by-step SEIO vs MEIO walkthrough. Every number on the page is
small enough to check by hand; these tests check them."""

from __future__ import annotations

import math

import pytest

from src import how_example as hx


def test_seio_numbers_for_one_store():
    a = hx.seio(1)
    assert a.central_units == pytest.approx(hx.z() * 30 * math.sqrt(14))
    assert a.per_store_units == pytest.approx(hx.z() * 30 * math.sqrt(5))
    assert round(a.total_units) == 417


def test_one_store_meio_drops_the_middle_buffer():
    best = hx.meio(1)
    assert best.central_days == 0 and best.central_units == 0
    assert best.store_days == 19
    assert round(best.total_units) == 304


def test_sharing_flips_the_answer_at_four_stores():
    assert hx.break_even_stores() == 4
    assert hx.meio(3).central_days == 0
    assert hx.meio(4).central_days == hx.SUPPLIER_DAYS


@pytest.mark.parametrize("n", range(1, 9))
def test_meio_never_worse_than_seio(n):
    assert hx.meio(n).total_units <= hx.seio(n).total_units


def test_pooled_swing():
    assert hx.pooled_swing(4) == pytest.approx(60.0)
