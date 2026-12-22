"""Effects that are being made: a client shows a draft on a light, and changes it
while it runs. Nothing of a draft is ever stored."""

from enum import StrEnum


class LightLost(StrEnum):
    """Why a draft no longer shows on its light, though nobody took it off."""

    EFFECT = "effect"  # somebody started, changed or stopped the light's effect
    OFF = "off"  # somebody turned the light off
    OTHER_DRAFT = "other_draft"
    OTHER_LIGHT = "other_light"  # another light runs on these pixels
    GONE = "gone"  # the light was deleted, or has no pixels any more
