"""What uses something that people made: what changes with it, and what keeps it
from being deleted."""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field

from ledfx.errors import InUse
from ledfx.messages import Sentence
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

    def refusal(self, in_use: Sentence, name: str) -> InUse | None:
        """in_use, why the thing called name can't be deleted: it names every user,
        and points to the first. None when nothing uses it."""
        users = list(self._users())
        if not users:
            return None
        kind, first_id, _ = users[0]
        names = ", ".join(f'"{user}"' for _, _, user in users)
        # v1 and the log also say what each is.
        of_v1 = ", ".join(f'{kind} "{user}"' for kind, _, user in users)
        return InUse(
            in_use(name=name, users=names),
            kind,
            first_id,
            with_ids=str(in_use(name=name, users=of_v1)),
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
