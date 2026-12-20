"""The user's effect presets, and the one place that changes them."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ledfx.configuration.models import Preset
from ledfx.configuration.presets import PresetCategory, resolve_preset
from ledfx.errors import NotFound, ensure_writable
from ledfx.names import (
    NAME_IN_BODY,
    ensure_unique_name,
    keeps_its_name,
    name_in_use,
)
from ledfx.now_playing_references import forget_preset
from ledfx.utils import generate_id

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


class PresetManager:
    """Owns the user presets (config.user_presets): stores, renames and
    deletes them, and looks up any preset, built-in or the user's. The
    built-in presets (ledfx.presets) are read-only. Every change is refused
    in safe mode, and saved when made."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    @property
    def _user_presets(self) -> dict[str, dict[str, Preset]]:
        return self._ledfx.config.user_presets

    def resolve(
        self,
        effect_type: str,
        preset_id: str,
        category: PresetCategory | None = None,
    ) -> dict[str, object] | None:
        """The settings a preset gives an effect of effect_type, or None when
        there is no such preset. See resolve_preset for the order searched."""
        return resolve_preset(
            effect_type,
            preset_id,
            user_presets=self._user_presets,
            effects=self._ledfx.effects,
            category=category,
        )

    def create_or_replace(
        self, effect_type: str, name: str, settings: Mapping[str, object]
    ) -> str:
        """Store settings as the user preset called name for effect_type, and
        save. Its id is made from the name ("My Preset" is "my-preset"). A
        save updates the preset already at that id when it is called name,
        ignoring case and surrounding spaces. Returns the id.

        Raises Invalid when the name is blank. Raises Conflict when another
        preset of effect_type has the name, or the preset at the id is
        called something else ("Slow!" gives the id of "Slow", and would
        overwrite it). A preset renamed to a name that gives another id is
        refused too: once "my-rainbow" is renamed "Calm", saving "Calm"
        would make a second "Calm" at "calm". Raises ValidationError for a
        name the Preset model refuses. Nothing is stored when it raises."""
        ensure_writable(self._ledfx)
        preset = Preset(name=name, config=dict(settings))
        preset_id = generate_id(name)
        held = self._user_presets.get(effect_type, {}).get(preset_id)
        if held is None or not keeps_its_name(held.name, name):
            ensure_unique_name(
                "preset", name, self._names(effect_type), loc=NAME_IN_BODY
            )
            if held is not None:
                raise name_in_use("preset", preset_id, held.name, loc=NAME_IN_BODY)
        self._user_presets.setdefault(effect_type, {})[preset_id] = preset
        self._save()
        return preset_id

    def rename(self, effect_type: str, preset_id: str, name: str) -> None:
        """Give a user preset a new name, and save. Its id stays the same.

        Raises NotFound when there is no such preset, Invalid when the name
        is blank, Conflict when another preset of effect_type has it
        (ignoring case and surrounding spaces), and ValidationError for a
        name the Preset model refuses (the name is then unchanged)."""
        ensure_writable(self._ledfx)
        preset = self._user_preset_or_raise(effect_type, preset_id)
        ensure_unique_name(
            "preset",
            name,
            self._names(effect_type),
            exclude_id=preset_id,
            loc=NAME_IN_BODY,
        )
        preset.name = name
        self._save()

    def delete(self, effect_type: str, preset_id: str) -> None:
        """Delete a user preset, and save once. The now-playing track text
        stops using it. The effect keeps its entry in config.user_presets
        even when that was its last preset: v1 answers differently for an
        effect that never had presets.

        Raises NotFound when there is no such preset."""
        ensure_writable(self._ledfx)
        self._user_preset_or_raise(effect_type, preset_id)
        with self._ledfx.config_store.transaction(virtuals=()):
            del self._user_presets[effect_type][preset_id]
            forget_preset(self._ledfx, effect_type, preset_id)

    def _names(self, effect_type: str) -> dict[str, str]:
        """The name of each user preset of effect_type, by its id."""
        stored = self._user_presets.get(effect_type, {})
        return {preset_id: preset.name for preset_id, preset in stored.items()}

    def _user_preset_or_raise(self, effect_type: str, preset_id: str) -> Preset:
        preset = self._user_presets.get(effect_type, {}).get(preset_id)
        if preset is None:
            raise NotFound("Preset", preset_id)
        return preset

    def _save(self) -> None:
        self._ledfx.config_store.request_save()
