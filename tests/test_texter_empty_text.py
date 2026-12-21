"""Texter with nothing to write: no words are drawn, and nothing fails."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects.texter2d import TEXT_EFFECT_MAPPING, Texter2d
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualIdStr("matrix")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _texter(ledfx: MagicMock, **config: object) -> Texter2d:
    # Speed 0 has Side Scroll show its text from the first frame.
    settings = {"speed_option_1": 0, **config}
    virtual = ledfx.virtuals.set_effect(MATRIX, "texter2d", cfg(settings))
    texter = virtual.active_effect
    assert isinstance(texter, Texter2d)
    return texter


def _frame_shows_something(texter: Texter2d) -> bool:
    texter._render()
    return texter.matrix.getbbox() is not None


@pytest.mark.parametrize("text", ["", "  "])
@pytest.mark.parametrize("text_effect", TEXT_EFFECT_MAPPING)
@pytest.mark.parametrize("use_gradient", [False, True])
def test_no_text_draws_nothing(
    ledfx: MagicMock, text: str, text_effect: str, use_gradient: bool
) -> None:
    texter = _texter(
        ledfx, text=text, text_effect=text_effect, use_gradient=use_gradient
    )
    for _ in range(3):
        assert not _frame_shows_something(texter)


@pytest.mark.parametrize("text_effect", TEXT_EFFECT_MAPPING)
def test_the_text_can_go_and_come_back_while_it_runs(
    ledfx: MagicMock, text_effect: str
) -> None:
    texter = _texter(ledfx, text="one two", text_effect=text_effect)
    assert _frame_shows_something(texter)

    texter.update_config({"text": ""})
    assert not _frame_shows_something(texter)

    texter.update_config({"text": "three"})
    assert _frame_shows_something(texter)
