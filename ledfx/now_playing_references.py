"""What the now-playing settings name: the preset track text uses, and the
virtuals each part shows on. When one is deleted, its manager calls these
to drop it from the settings, through the NowPlayingService that owns them."""

from typing import TYPE_CHECKING

from ledfx.configuration.fields import VirtualIdStr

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


def forget_virtual(ledfx: "LedFxCore", virtual_id: VirtualIdStr) -> None:
    """Drop a virtual that was just deleted from what the gradient, track
    text and album art show on. The gradient is switched off when that was
    its only virtual: with none listed, it would go to every virtual."""
    now_playing = ledfx.config.now_playing
    changes: dict[str, dict[str, object]] = {}
    if virtual_id in now_playing.gradient.virtual_ids:
        remaining = _without(virtual_id, now_playing.gradient.virtual_ids)
        enabled = now_playing.gradient.enabled and remaining != []
        changes["gradient"] = {"virtual_ids": remaining, "enabled": enabled}
    if virtual_id in now_playing.track_text.virtual_ids:
        remaining = _without(virtual_id, now_playing.track_text.virtual_ids)
        changes["track_text"] = {"virtual_ids": remaining}
    if virtual_id in now_playing.album_art.virtual_ids:
        remaining = _without(virtual_id, now_playing.album_art.virtual_ids)
        changes["album_art"] = {"virtual_ids": remaining}
    if changes:
        ledfx.now_playing.update_config(changes)


def _without(
    virtual_id: VirtualIdStr, virtual_ids: list[VirtualIdStr]
) -> list[VirtualIdStr]:
    return [other_id for other_id in virtual_ids if other_id != virtual_id]
