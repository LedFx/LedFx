"""LedFxCore satisfies DeviceHost and EffectHost (ledfx/plugin_host.py)."""

from ledfx.core import LedFxCore
from ledfx.plugin_host import DeviceHost, EffectHost


def test_the_core_is_a_device_host_and_an_effect_host() -> None:
    """pyrefly checks these two assignments, so the Protocols cannot drift
    from the real core: a member the core lacks, or one whose type changed,
    fails the type check."""
    core = object.__new__(LedFxCore)
    device_host: DeviceHost = core
    effect_host: EffectHost = core
    assert device_host is effect_host
