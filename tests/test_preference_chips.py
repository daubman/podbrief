"""Tri-state preference chips must agree with the score they display.

The chip is a three-way control but the endpoint applied a cumulative nudge, so
green -> red sent +0.15 then -0.15 and netted zero: the chip showed red while
the stored preference was neutral. Cycling back to grey did not call the server
at all, leaving the score behind entirely.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routes.ratings import CHIP_STEP, chip_delta


def test_first_click_applies_a_full_step():
    assert chip_delta(1, 0) == CHIP_STEP
    assert chip_delta(-1, 0) == -CHIP_STEP


def test_green_to_red_lands_on_negative_not_neutral():
    """The bug: this used to net zero across the two clicks."""
    total = chip_delta(1, 0) + chip_delta(-1, 1)
    assert total == -CHIP_STEP


def test_returning_to_grey_undoes_exactly_what_the_chip_applied():
    for first in (1, -1):
        assert chip_delta(first, 0) + chip_delta(0, first) == 0


def test_a_full_cycle_is_a_no_op():
    total = chip_delta(1, 0) + chip_delta(-1, 1) + chip_delta(0, -1)
    assert total == 0


def test_no_move_produces_no_delta():
    for state in (1, 0, -1):
        assert chip_delta(state, state) == 0
