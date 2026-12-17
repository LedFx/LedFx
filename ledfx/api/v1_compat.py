"""Helpers shared by v1 handlers that keep v1's behaviour on top of the strict,
typed managers. Everything here is deleted with v1 (find users with
``grep -rn "v1-compat"``)."""

from ledfx.color import coerce_color
from ledfx.configuration.models import VirtualConfig
from ledfx.virtuals import repaired_config


def v1_color(value: object) -> str:
    """v1-compat: v1 takes a colour as a name, a hex string or an [r, g, b]
    list, and answers anything else with "Invalid color: ...". The managers
    and v2 take only the string form (validate_color). Raises ValueError."""
    return coerce_color(value)


def repaired_virtual_config(config: VirtualConfig) -> VirtualConfig:
    """v1-compat: v1 repairs a virtual's config instead of refusing it: a
    reversed or zero-width frequency range is swapped or widened and a rotate
    on one row is zeroed. The manager (and v2) refuse both with Invalid."""
    return repaired_config(config)
