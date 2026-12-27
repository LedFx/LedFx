"""New cells on the beat, in the Game of Life."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects.game_of_life import GameOfLifeVisualiser
from tests.test_utilities.matrix import MatrixEffects, drawn, matrix_effects


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


def _beat() -> MagicMock:
    sound = MagicMock()
    sound.volume_beat_now.return_value = True
    sound.lows_power.return_value = 0.5
    return sound


@pytest.mark.parametrize(("rows", "columns"), [(1, 100), (4, 16), (16, 4)])
def test_a_beat_after_a_changed_setting_on_a_small_light(
    effects: MatrixEffects, rows: int, columns: int
) -> None:
    """Bug fix: a changed setting let beats put new cells on a light that has no
    room for them, until its next frame. Each such beat was an error in the log."""
    effect = effects.start(GameOfLifeVisualiser, rows, columns)
    drawn(effect)
    game = effect.game
    assert game is not None
    game.board[:] = False

    effect.update_config({"base_game_speed": 10})
    for _ in range(20):  # which cells come is up to chance
        effect.audio_data_updated(_beat())

    assert not game.board.any()


def test_a_beat_puts_new_cells_on_a_matrix(effects: MatrixEffects) -> None:
    effect = effects.start(GameOfLifeVisualiser, 5, 5)
    drawn(effect)
    game = effect.game
    assert game is not None
    game.board[:] = False

    effect.audio_data_updated(_beat())

    assert np.count_nonzero(game.board) >= 3
