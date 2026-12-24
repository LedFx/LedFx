"""What LedFx has to know of each source of tracks. The source says it for itself."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    id: str
    # One with a higher number takes over from the active one.
    rank: int = 0
    # A new track of it starts no lookup. One that has no cover for a track after all
    # can ask for one with request_album_art_lookup.
    brings_covers: bool = False
    # A player on this computer, which now_playing_enabled switches. A server that
    # the user added is not one.
    is_switched: bool = False

    @property
    def covers_are_switched(self) -> bool:
        """Its covers are there only while now_playing_enabled is on, and come after
        their track: LedFx looks them up, or a player on this computer has them."""
        return self.is_switched or not self.brings_covers


_known: dict[str, Source] = {}


def add_source(source: Source) -> None:
    _known[source.id] = source


def source_of(source_id: str | None) -> Source:
    """A source with several players has an id for each, such as mpris:firefox."""
    name = (source_id or "").partition(":")[0]
    return _known.get(name, Source(name))
