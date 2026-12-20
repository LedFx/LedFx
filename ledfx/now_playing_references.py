"""What the now-playing settings name: the preset track text uses, and the
virtuals each part shows on. When one is deleted, its manager calls these
to drop it from the settings, through the NowPlayingService that owns them."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

TRACK_TEXT_EFFECT_TYPE = "texter2d"
"""The effect that shows the track text, so whose presets it can use."""


def forget_preset(ledfx: "LedFxCore", effect_type: str, preset_id: str) -> None:
    """Track text shows with the effect's default settings again, if it used
    the user preset preset_id of effect_type, which was just deleted. It
    keeps the id when a built-in preset has it too: that one is what the
    id finds."""
    if effect_type != TRACK_TEXT_EFFECT_TYPE:
        return
    if ledfx.config.now_playing.track_text.preset != preset_id:
        return
    if ledfx.presets.resolve(effect_type, preset_id) is not None:
        return
    ledfx.now_playing.update_config({"track_text": {"preset": ""}})
