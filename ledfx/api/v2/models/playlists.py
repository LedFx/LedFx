"""v2 playlists models: closed and bounded.

As in models/pad_sets.py, a stored value that breaks a v2 bound is shown as it is:
what a response holds has no request bounds.

An empty stored list of items means every scene there is. v2 says that with
every_scene, and never takes an empty list for it: _items is the one place that
turns a request into a stored list.
"""

from collections.abc import Collection, Sequence
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.partial import Patch
from ledfx.api.v2.models.images import OWN_PICTURE, OwnPicture
from ledfx.api.v2.models.names import Name
from ledfx.api.v2.models.plugins import MAX_TEXT
from ledfx.configuration.fields import X_ENUM_SOURCE, JsonExtra, SceneId
from ledfx.configuration.models import JITTER_MIN_ABOVE_MAX, replace_model
from ledfx.configuration.models import Playlist as StoredPlaylist
from ledfx.configuration.models import PlaylistItem as StoredItem
from ledfx.configuration.models import PlaylistTiming as StoredTiming
from ledfx.errors import Invalid, UnknownId
from ledfx.images import image_of, picture_of
from ledfx.messages import Message

_CLOSED = ConfigDict(extra="forbid", frozen=True)

MIN_DURATION_MS = 500
MAX_DURATION_MS = 7 * 24 * 60 * 60 * 1000  # a week
MAX_ITEMS = 1000
MAX_FACTOR = 100

PlaylistMode = Literal["sequence", "shuffle"]
DurationMs = Annotated[int, Field(ge=MIN_DURATION_MS, le=MAX_DURATION_MS)]
Factor = Annotated[float, Field(ge=0, le=MAX_FACTOR)]
# Not SceneIdParam: a stored item can name a scene that is gone, whose id is too
# long for a path.
ItemSceneId = Annotated[
    SceneId, JsonExtra({X_ENUM_SOURCE: "scenes"}), Field(max_length=MAX_TEXT)
]


class PlaylistItem(BaseModel):
    """A scene of a playlist."""

    model_config = _CLOSED

    scene_id: str
    duration_ms: int | None = Field(
        description="How long it plays; null: the playlist's default_duration_ms"
    )

    @classmethod
    def of(cls, item: StoredItem) -> Self:
        return cls.model_construct(scene_id=item.scene_id, duration_ms=item.duration_ms)


class PlaylistItemView(PlaylistItem):
    """An item in a PlaylistUpdateView: a client may leave out duration_ms."""

    duration_ms: int | None = None


class PlaylistItemPut(BaseModel):
    """A scene of a playlist."""

    model_config = _CLOSED

    scene_id: ItemSceneId
    duration_ms: DurationMs | None = Field(
        None,
        description="How long it plays; null: the playlist's default_duration_ms",
    )


class PlaylistJitter(BaseModel):
    """Random times: each duration is multiplied by a factor between the two."""

    model_config = _CLOSED

    enabled: bool
    factor_min: float
    factor_max: float


class PlaylistTiming(BaseModel):
    model_config = _CLOSED

    jitter: PlaylistJitter

    @classmethod
    def of(cls, timing: StoredTiming) -> Self:
        jitter = timing.jitter
        return cls.model_construct(
            jitter=PlaylistJitter.model_construct(
                enabled=jitter.enabled,
                factor_min=jitter.factor_min,
                factor_max=jitter.factor_max,
            )
        )


class PlaylistJitterPut(BaseModel):
    """Random times: each duration is multiplied by a factor between the two.
    A change of a playlist keeps what is left out. In a new playlist and in a
    start, enabled is then false, and a factor is 1."""

    model_config = _CLOSED

    enabled: bool = False
    factor_min: Factor = 1.0
    factor_max: Factor = 1.0


class PlaylistTimingPut(BaseModel):
    model_config = _CLOSED

    jitter: PlaylistJitterPut = PlaylistJitterPut()

    def stored(self, before: StoredTiming | None = None) -> StoredTiming:
        """This as it is stored, in place of before."""
        if self.jitter.factor_min > self.jitter.factor_max:
            raise Invalid(
                JITTER_MIN_ABOVE_MAX,
                loc=("body", "timing", "jitter", "factor_min"),
            )
        timing = before or StoredTiming()
        jitter = replace_model(timing.jitter, **self.jitter.model_dump())
        return replace_model(timing, jitter=jitter)


class PlaylistCreate(BaseModel):
    """POST /playlists. LedFx makes the id."""

    model_config = _CLOSED

    name: Name
    image: OwnPicture = Field(None, description=OWN_PICTURE)
    every_scene: bool | None = Field(
        None,
        description="Play every scene there is when it starts. Without it, a "
        "playlist without items does so",
    )
    items: Annotated[list[PlaylistItemPut], Field(max_length=MAX_ITEMS)] | None = None
    default_duration_ms: DurationMs = Field(
        30_000,
        description="How long a scene plays that has no duration_ms of its own. "
        "Left out: 30000",
    )
    mode: PlaylistMode = Field("sequence", description="Left out: sequence")
    timing: PlaylistTimingPut = PlaylistTimingPut()

    def settings(self, scene_ids: Collection[str]) -> dict[str, object]:
        """What PlaylistManager.create stores. scene_ids: the scenes
        there are."""
        items = _items(self.every_scene, self.items, [], scene_ids)
        return {
            "name": self.name,
            "image": image_of(self.image),
            "items": items,
            "default_duration_ms": self.default_duration_ms,
            "mode": self.mode,
            "timing": self.timing.stored(),
        }


class PlaylistUpdate(BaseModel):
    """PATCH /playlists/{playlist_id} (as Partial[PlaylistUpdate]): any of
    these."""

    model_config = _CLOSED

    name: Name
    image: OwnPicture
    every_scene: bool
    items: Annotated[list[PlaylistItemPut], Field(max_length=MAX_ITEMS)]
    default_duration_ms: DurationMs
    mode: PlaylistMode
    timing: PlaylistTimingPut


class PlaylistUpdateView(BaseModel):
    """What a PATCH is applied to, and checked against for what it does not
    change: PlaylistUpdate without the request bounds."""

    model_config = _CLOSED

    name: str
    image: str | None
    every_scene: bool
    items: list[PlaylistItemView]
    default_duration_ms: int
    mode: PlaylistMode
    timing: PlaylistTiming

    @classmethod
    def of(cls, playlist: StoredPlaylist) -> Self:
        return cls.model_construct(
            name=playlist.name,
            image=picture_of(playlist.image),
            every_scene=not playlist.items,
            items=[PlaylistItemView.of(item) for item in playlist.items],
            default_duration_ms=playlist.default_duration_ms,
            mode=playlist.mode,
            timing=PlaylistTiming.of(playlist.timing),
        )


def changed_playlist(
    playlist: StoredPlaylist,
    patch: Patch[PlaylistUpdate],
    scene_ids: Collection[str],
) -> StoredPlaylist:
    """playlist with the changes of a PATCH. scene_ids: the scenes there are."""
    update = patch.apply(PlaylistUpdateView.of(playlist), view=PlaylistUpdateView)
    sent = {path[0] for path in patch.changed}
    changes: dict[str, object] = {
        key: getattr(update, key)
        for key in sent & {"name", "default_duration_ms", "mode"}
    }
    # An icon stays when null is sent back.
    if update.image != picture_of(playlist.image):
        changes["image"] = image_of(update.image)
    if "timing" in sent:
        # Not update.timing.stored(): beside an unchanged value that breaks a
        # bound, apply gives the view's timing.
        timing = PlaylistTimingPut.model_construct(jitter=update.timing.jitter)
        changes["timing"] = timing.stored(playlist.timing)
    if sent & {"every_scene", "items"}:
        changes["items"] = _items(
            update.every_scene if "every_scene" in sent else None,
            update.items if "items" in sent else None,
            playlist.items,
            scene_ids,
        )
    return replace_model(playlist, **changes)


def _items(
    every_scene: bool | None,
    items: Sequence[PlaylistItemPut | PlaylistItemView] | None,
    before: list[StoredItem],
    scene_ids: Collection[str],
) -> list[StoredItem]:
    """The list to store for what a request says of every_scene and items (None:
    nothing), when before is stored. Empty means every scene. Invalid when the
    two disagree, and for a new item whose scene doesn't exist."""
    if items:
        if every_scene:
            raise Invalid(
                Message(
                    "playlist_items_not_allowed",
                    "A playlist that plays every scene can't have items",
                ),
                loc=("body", "every_scene"),
            )
        known = {*scene_ids, *(item.scene_id for item in before)}
        for index, item in enumerate(items):
            if item.scene_id not in known:
                raise UnknownId(
                    "scene", item.scene_id, loc=("body", "items", index, "scene_id")
                )
        return [
            StoredItem(scene_id=item.scene_id, duration_ms=item.duration_ms)
            for item in items
        ]
    if every_scene:
        return []
    if items is not None:
        raise Invalid(
            Message(
                "playlist_without_scenes",
                "A playlist needs a scene. To play every scene, send every_scene: true",
            ),
            loc=("body", "items"),
        )
    if every_scene is False and not before:
        raise Invalid(
            Message(
                "playlist_items_missing",
                "Send the items to play instead of every scene",
            ),
            loc=("body", "every_scene"),
        )
    return before


class Playlist(BaseModel):
    """Scenes to play one after another."""

    model_config = _CLOSED

    id: str
    name: str
    image: str | None = Field(description=OWN_PICTURE)
    every_scene: bool = Field(
        description="Whether it plays every scene there is when it starts. It has "
        "no items then"
    )
    items: list[PlaylistItem]
    missing_scene_ids: list[str] = Field(
        description="The scenes in items that don't exist"
    )
    default_duration_ms: int = Field(
        description="How long a scene plays that has no duration_ms of its own"
    )
    mode: PlaylistMode = Field(
        description="shuffle: every scene once, then all again in a new order"
    )
    timing: PlaylistTiming

    @classmethod
    def of(
        cls, playlist_id: str, playlist: StoredPlaylist, missing_scene_ids: list[str]
    ) -> Self:
        return cls.model_construct(
            id=playlist_id,
            missing_scene_ids=missing_scene_ids,
            **dict(PlaylistUpdateView.of(playlist)),
        )
