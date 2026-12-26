"""Texter and Number on a light with so few rows that a small text size rounds to 0."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import replace_model
from ledfx.effects.utils.words import FONT_MAPPINGS
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualId("matrix")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        light = core.virtuals.get_or_raise(MATRIX)
        light.replace_config(replace_model(light.config, rows=4))
        yield core


@pytest.mark.parametrize("font", FONT_MAPPINGS)
@pytest.mark.parametrize("effect", ["texter2d", "number"])
def test_the_smallest_text_size_draws(ledfx: MagicMock, effect: str, font: str) -> None:
    virtual = ledfx.virtuals.set_effect(
        MATRIX, effect, cfg({"height_percent": 10, "font": font})
    )
    running = virtual.active_effect
    running.passed = 0.0
    running.render()

    assert np.asarray(running.sentence.wordblocks[0].image).any()
