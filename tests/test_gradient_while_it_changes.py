"""A change of the settings clears an effect's gradient, and the drawing thread may be
in the middle of a step then."""

from unittest.mock import MagicMock

import numpy as np
import numpy.typing as npt
import pytest

from ledfx.effects import EffectRegistry
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.temporal import TemporalEffect
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source
from tests.test_utilities.matrix import MatrixVirtual

Curve = npt.NDArray[np.float64] | None


class ClearedAfterEachLook:
    """In place of _gradient_curve."""

    def __get__(self, effect: GradientEffect, _owner: type[GradientEffect]) -> Curve:
        curve = vars(effect).get("curve")
        vars(effect)["curve"] = None
        return curve

    def __set__(self, effect: GradientEffect, curve: Curve) -> None:
        vars(effect)["curve"] = curve


def with_a_gradient() -> dict[str, type[GradientEffect]]:
    classes = EffectRegistry(fake_ledfx()).classes()
    return {n: c for n, c in classes.items() if issubclass(c, GradientEffect)}


@pytest.mark.parametrize(("rows", "columns"), [(1, 1), (1, 60), (20, 20)])
@pytest.mark.parametrize("name", sorted(with_a_gradient()))
def test_an_effect_draws_while_its_gradient_is_cleared(
    monkeypatch: pytest.MonkeyPatch, name: str, rows: int, columns: int
) -> None:
    monkeypatch.setattr(GradientEffect, "_gradient_curve", ClearedAfterEachLook())
    core = fake_ledfx()
    give_audio_source(core, MagicMock(spec=AudioAnalysisSource))
    effect_class = with_a_gradient()[name]
    config = effect_class.config_model().model_validate({"gradient_roll": 5})
    effect = effect_class(core, config)
    effect.activate(MatrixVirtual(rows, columns))
    for _ in range(3):
        if isinstance(effect, TemporalEffect):
            effect.effect_loop()  # step only logs what it raises
        effect._render()
    effect._deactivate()
