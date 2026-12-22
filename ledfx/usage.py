"""What uses something that people made: what changes with it, and what keeps it
from being deleted."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from ledfx.preset_manager import PresetKey


@dataclass(frozen=True)
class UsedBy:
    """What uses one thing: names, by id."""

    virtuals: Mapping[str, str]
    scenes: Mapping[str, str]
    presets: Mapping[PresetKey, str] = field(default_factory=dict[PresetKey, str])
    # Saved effects.
    effects: Mapping[str, str] = field(default_factory=dict[str, str])

    def in_words(self) -> str:
        """Each by its name, as in 'virtual "Shelf", scene "Party"'. Empty when
        nothing uses it."""
        return ", ".join(
            f'{kind} "{name}"'
            for kind, names in (
                ("virtual", self.virtuals),
                ("scene", self.scenes),
                ("preset", self.presets),
                ("effect", self.effects),
            )
            for name in names.values()
        )
