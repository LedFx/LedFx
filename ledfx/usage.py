"""What uses something that people made: what changes with it, and what keeps it
from being deleted."""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field

from ledfx.errors import InUse, for_people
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

    def refusal(self, what: str) -> InUse | None:
        """Why what, as in 'The color "Teal"', can't be deleted: it names every
        user, and points to the first. None when nothing uses it."""
        users = list(self._users())
        if not users:
            return None
        kind, first_id, _ = users[0]
        in_words = ", ".join(f'{for_people(kind)} "{name}"' for kind, _, name in users)
        # v1 and the log call a light a virtual.
        of_v1 = ", ".join(f'{kind} "{name}"' for kind, _, name in users)
        return InUse(
            f"{what} is used by {in_words}",
            kind,
            first_id,
            with_ids=f"{what} is used by {of_v1}",
        )

    def _users(self) -> Iterator[tuple[str, str, str]]:
        """The kind, the id and the name of each."""
        for virtual_id, name in self.virtuals.items():
            yield "virtual", virtual_id, name
        for scene_id, name in self.scenes.items():
            yield "scene", scene_id, name
        for key, name in self.presets.items():
            yield "preset", key.preset_id, name
        for effect_id, name in self.effects.items():
            yield "effect", effect_id, name
        for playlist_id, name in self.playlists.items():
            yield "playlist", playlist_id, name
