"""What uses something that people made: what changes with it, and what keeps it
from being deleted."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ledfx.errors import for_people
from ledfx.preset_manager import PresetKey

# Whether an effect of this type, with these settings, uses the thing.
UsesIt = Callable[[str, Mapping[str, object]], bool]


@dataclass(frozen=True)
class UsedBy:
    """What uses one thing: names, by id."""

    virtuals: Mapping[str, str]
    scenes: Mapping[str, str]
    presets: Mapping[PresetKey, str] = field(default_factory=dict[PresetKey, str])
    # Saved effects.
    effects: Mapping[str, str] = field(default_factory=dict[str, str])
    playlists: Mapping[str, str] = field(default_factory=dict[str, str])

    def in_words(self) -> str:
        """Each by its name, as in 'light "Shelf", scene "Party"'. Empty when
        nothing uses it."""
        return self._listed(for_people("virtual"))

    def in_words_of_v1(self) -> str:
        """in_words, but v1 and the log call a light a virtual."""
        return self._listed("virtual")

    def _listed(self, virtual: str) -> str:
        return ", ".join(
            f'{kind} "{name}"'
            for kind, names in (
                (virtual, self.virtuals),
                ("scene", self.scenes),
                ("preset", self.presets),
                ("effect", self.effects),
                ("playlist", self.playlists),
            )
            for name in names.values()
        )
