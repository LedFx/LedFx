"""LedFxCore satisfies EffectHost (ledfx/plugin_host.py)."""

from ledfx.core import LedFxCore
from ledfx.plugin_host import EffectHost


def test_the_core_is_an_effect_host() -> None:
    """pyrefly checks this assignment, so the Protocol cannot drift from
    the real core: a member the core lacks, or one whose type changed,
    fails the type check. DeviceContext.of_core is checked the same way
    where the core calls it."""
    core = object.__new__(LedFxCore)
    effect_host: EffectHost = core
    assert effect_host is core
