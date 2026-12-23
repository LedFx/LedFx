"""What the now-playing settings name: the preset track text uses, and the
virtuals each part shows on. When one is deleted, its manager calls forget_*
to drop it from the settings, through the NowPlayingService that owns them."""

from collections.abc import Collection
from typing import TYPE_CHECKING, Literal

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import NowPlayingConfig
from ledfx.errors import Invalid, UnknownId
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

TRACK_TEXT_EFFECT_TYPE = "texter2d"
"""The effect that shows the track text, so whose presets it can use."""

ALBUM_ART_EFFECT_TYPE = "imagespin"
"""The effect that shows the cover."""

NowPlayingPart = Literal["gradient", "track_text", "album_art"]
"""A part of the now-playing settings that lists virtuals to show on."""


def ensure_references_exist(
    ledfx: "LedFxCore", settings: NowPlayingConfig, *, loc: tuple[str, ...]
) -> None:
    """Raise Invalid for the first virtual or preset in settings that does not
    exist, unless the stored settings already name it in the same place. loc is
    where settings stand in the request, whose names are v2's."""
    stored = ledfx.config.now_playing
    for section, new_ids, stored_ids in (
        ("gradient", settings.gradient.virtual_ids, stored.gradient.virtual_ids),
        ("track_text", settings.track_text.virtual_ids, stored.track_text.virtual_ids),
        ("album_art", settings.album_art.virtual_ids, stored.album_art.virtual_ids),
    ):
        for index, virtual_id in enumerate(new_ids):
            if virtual_id not in stored_ids and ledfx.virtuals.get(virtual_id) is None:
                raise UnknownId(
                    "virtual", virtual_id, loc=(*loc, section, "virtual_ids", index)
                )
    preset = settings.track_text.preset
    if (
        preset not in ("", stored.track_text.preset)
        and ledfx.presets.resolve(TRACK_TEXT_EFFECT_TYPE, preset) is None
    ):
        raise Invalid(
            Message(
                "effect_preset_unknown",
                "{effect_type} has no preset '{preset}'",
                effect_type=TRACK_TEXT_EFFECT_TYPE,
                preset=preset,
            ),
            loc=(*loc, "track_text", "preset_id"),
        )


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


def parts_showing_on(
    ledfx: "LedFxCore", virtual_ids: Collection[VirtualIdStr]
) -> list[NowPlayingPart]:
    """The parts that list one of these virtuals: what forget_virtual changes."""
    now_playing = ledfx.config.now_playing
    listed: dict[NowPlayingPart, list[VirtualIdStr]] = {
        "gradient": now_playing.gradient.virtual_ids,
        "track_text": now_playing.track_text.virtual_ids,
        "album_art": now_playing.album_art.virtual_ids,
    }
    return [
        part
        for part, listed_ids in listed.items()
        if any(virtual_id in listed_ids for virtual_id in virtual_ids)
    ]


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
