"""v2 models of what plays now, and of what LedFx does with it."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Literal, Self, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ledfx.api.v2.models.ids import ListedVirtualIdParam
from ledfx.configuration.fields import (
    X_ENUM_SOURCE,
    InForms,
    JsonExtra,
    VirtualId,
)
from ledfx.configuration.models import (
    NowPlayingAlbumArt,
    NowPlayingConfig,
    NowPlayingGradient,
    NowPlayingTrackText,
)
from ledfx.nowplaying.models import (
    ArtworkReference,
    NowPlayingState,
    PlayerAction,
    TrackMetadata,
)
from ledfx.nowplaying.service import NowPlayingService

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_CLOSED = ConfigDict(extra="forbid", frozen=True)

GradientVariant = Literal["led_safe", "led_punchy", "led_max"]
Seconds = Annotated[int, Field(ge=0, le=60)]
TargetIds = Annotated[list[ListedVirtualIdParam], Field(max_length=1024)]
SomeTargetIds = Annotated[TargetIds, Field(min_length=1)]
# As long as v1 can have stored: a client may send it back as it read it.
StoredPresetId = Annotated[str, Field(min_length=1, max_length=256)]


# ---- the settings, as they are stored ----


class NowPlayingGradientSettings(BaseModel):
    """Color the running effects with a gradient made from the cover."""

    model_config = _CLOSED

    enabled: bool
    variant: GradientVariant
    virtual_ids: list[VirtualId] | None = Field(
        description="The virtuals to color; null for every virtual"
    )


class NowPlayingTrackTextSettings(BaseModel):
    """Show the artist, album and title when another track starts."""

    model_config = _CLOSED

    enabled: bool
    duration_s: int = Field(description="0 leaves the text on")
    virtual_ids: list[VirtualId] = Field(
        description="The virtuals to show it on; an empty list means none"
    )
    preset_id: str | None = Field(
        description="The preset of the texter2d effect to show it with; null for the "
        "effect's own defaults"
    )


class NowPlayingAlbumArtSettings(BaseModel):
    """Show the cover when it changes."""

    model_config = _CLOSED

    enabled: bool
    duration_s: int = Field(description="0 leaves the cover on")
    virtual_ids: list[VirtualId] = Field(
        description="The virtuals to show it on; an empty list means none"
    )


class NowPlayingSettings(BaseModel):
    """What LedFx does with the track and its cover."""

    model_config = _CLOSED

    gradient: NowPlayingGradientSettings
    track_text: NowPlayingTrackTextSettings
    album_art: NowPlayingAlbumArtSettings

    @classmethod
    def of(cls, stored: NowPlayingConfig) -> Self:
        """The stored settings. They have an empty list for every virtual, and an
        empty string for no preset."""
        gradient, track_text, album_art = (
            stored.gradient,
            stored.track_text,
            stored.album_art,
        )
        return cls(
            gradient=NowPlayingGradientSettings(
                enabled=gradient.enabled,
                variant=gradient.variant,
                virtual_ids=gradient.virtual_ids or None,
            ),
            track_text=NowPlayingTrackTextSettings(
                enabled=track_text.enabled,
                duration_s=track_text.duration,
                virtual_ids=track_text.virtual_ids,
                preset_id=track_text.preset or None,
            ),
            album_art=NowPlayingAlbumArtSettings(
                enabled=album_art.enabled,
                duration_s=album_art.duration,
                virtual_ids=album_art.virtual_ids,
            ),
        )


# ---- the same, with the bounds of a request ----


class NowPlayingGradientUpdate(NowPlayingGradientSettings):
    enabled: Annotated[
        bool,
        InForms(
            title="Color the lights like the cover",
            help="Effects with a gradient take one made of the cover's colors.",
            leads=True,
        ),
    ]
    variant: Annotated[
        GradientVariant,
        InForms(
            title="Colors",
            help="How much the cover's colors are changed to suit LEDs.",
            labels={
                "led_safe": "As on the cover",
                "led_punchy": "Stronger",
                "led_max": "Strongest",
            },
            choice_help={"led_max": "Also the brightest."},
        ),
    ]
    virtual_ids: Annotated[
        SomeTargetIds | None,
        InForms(title="Lights", help="Choose none to color every light."),
    ]


class NowPlayingTrackTextUpdate(NowPlayingTrackTextSettings):
    enabled: Annotated[
        bool,
        InForms(
            title="Show the name of a new track",
            help="Artist, album and title run over the lights when a track starts.",
            leads=True,
        ),
    ]
    duration_s: Annotated[
        Seconds,
        InForms(
            title="Time (seconds)",
            help="How long the text stays. 0: until another effect starts.",
        ),
    ]
    virtual_ids: Annotated[
        TargetIds,
        InForms(
            title="Lights",
            help="Where the text shows. It is made for rows, as a matrix has.",
        ),
    ]
    preset_id: Annotated[
        StoredPresetId | None,
        JsonExtra({X_ENUM_SOURCE: "presets"}),
        InForms(
            title="Preset",
            help="How the text looks: a preset of the Texter effect. Without one, it "
            "has that effect's default settings.",
        ),
    ]


class NowPlayingAlbumArtUpdate(NowPlayingAlbumArtSettings):
    enabled: Annotated[
        bool,
        InForms(
            title="Show the cover",
            help="It shows on the lights each time it changes.",
            leads=True,
        ),
    ]
    duration_s: Annotated[
        Seconds,
        InForms(
            title="Time (seconds)",
            help="How long the cover stays. 0: until another effect starts.",
        ),
    ]
    virtual_ids: Annotated[
        TargetIds,
        InForms(
            title="Lights",
            help="Where the cover shows. It is made for rows, as a matrix has.",
        ),
    ]


class NowPlayingSettingsUpdate(BaseModel):
    """Any of these settings."""

    model_config = _CLOSED

    gradient: NowPlayingGradientUpdate
    track_text: NowPlayingTrackTextUpdate
    album_art: NowPlayingAlbumArtUpdate


def to_store(
    settings: NowPlayingSettings | NowPlayingSettingsUpdate,
) -> NowPlayingConfig:
    """The settings as LedFx stores them, and v1 shows them."""
    return NowPlayingConfig(
        gradient=NowPlayingGradient(
            enabled=settings.gradient.enabled,
            variant=settings.gradient.variant,
            virtual_ids=settings.gradient.virtual_ids or [],
        ),
        track_text=NowPlayingTrackText(
            enabled=settings.track_text.enabled,
            duration=settings.track_text.duration_s,
            virtual_ids=settings.track_text.virtual_ids,
            preset=settings.track_text.preset_id or "",
        ),
        album_art=NowPlayingAlbumArt(
            enabled=settings.album_art.enabled,
            duration=settings.album_art.duration_s,
            virtual_ids=settings.album_art.virtual_ids,
        ),
    )


def _settings_of(service: NowPlayingService) -> NowPlayingSettings:
    return NowPlayingSettings.of(NowPlayingConfig.model_validate(service.config))


LocalPlayers = Annotated[
    bool,
    Field(
        description="Whether LedFx asks the media players on this computer what they "
        "play (Windows and Linux). It then sends artist and title to MusicBrainz to "
        "find a cover, on every computer also for songs that Soloist plays. A Sendspin "
        "server and Soloist set the track also when this is off"
    ),
]


class NowPlayingUpdateView(BaseModel):
    """NowPlayingUpdate without the bounds: what a PATCH is applied to, and
    checked against for the settings it does not change."""

    model_config = _CLOSED

    local_players: bool
    config: NowPlayingSettings

    @classmethod
    def of(cls, ledfx: "LedFxCore") -> Self:
        return cls(
            local_players=ledfx.settings.stored.now_playing_enabled,
            config=_settings_of(ledfx.now_playing),
        )


class NowPlayingUpdate(BaseModel):
    """PATCH /now-playing: any of these."""

    model_config = _CLOSED

    local_players: LocalPlayers
    config: NowPlayingSettingsUpdate


# ---- what plays ----


def _in_ms(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * 1000)


class Track(BaseModel):
    """The track that plays, as its source names it."""

    model_config = _CLOSED

    title: str | None
    artist: str | None
    album: str | None
    track_id: str | None
    song_id: str | None = Field(
        description="Spotify's id of the song, as a song trigger of the Spotify "
        "integration has it; null when the source doesn't tell it"
    )
    url: str | None = Field(
        description="A page of the song, for people to open; null when there is none",
        examples=["https://open.spotify.com/track/2JRo0gjbX4GrCqBYdRohoo"],
    )
    position_ms: int | None = Field(
        description="Where the track is at the time of this answer. While is_playing "
        "is true, count on from here: a change notice comes after a pause, a resume "
        "or a seek, but not as it plays on. null when the source doesn't tell it"
    )
    duration_ms: int | None = Field(
        description="How long the track is; null when the source doesn't tell it, as "
        "for a live stream"
    )
    is_playing: bool | None = Field(
        description="false while it is paused or stopped; null when the source "
        "doesn't tell it"
    )

    @classmethod
    def of(cls, metadata: TrackMetadata) -> Self:
        return cls(
            title=metadata.title,
            artist=metadata.artist,
            album=metadata.album,
            track_id=metadata.track_id,
            song_id=metadata.song_id,
            url=metadata.url,
            position_ms=_in_ms(metadata.position_now()),
            duration_ms=_in_ms(metadata.duration),
            is_playing=metadata.playing,
        )


class ArtworkGradients(BaseModel):
    """The gradients made from a cover, one for each variant."""

    model_config = _CLOSED

    led_safe: str | None = None
    led_punchy: str | None = None
    led_max: str | None = None


class Artwork(BaseModel):
    """The cover of the track."""

    model_config = _CLOSED

    src: str | None = Field(
        description="LedFx's copy of the picture: its path in the user's assets, "
        "which an effect's image_source takes",
        examples=["now_playing/now_playing.png"],
    )
    content_type: str | None
    width: int | None
    height: int | None
    hash: str | None = Field(description="Changes when the picture does")
    gradients: ArtworkGradients | None

    @classmethod
    def of(cls, artwork: ArtworkReference) -> Self:
        gradients = None
        if artwork.gradients:
            gradients = ArtworkGradients(
                **{
                    variant: made["gradient"]
                    for variant, made in artwork.gradients.items()
                    if variant in ArtworkGradients.model_fields and "gradient" in made
                }
            )
        return cls(
            src=artwork.asset_path,
            content_type=artwork.content_type,
            width=artwork.width,
            height=artwork.height,
            hash=artwork.hash,
            gradients=gradients,
        )


def _actions_of(track: TrackMetadata | None) -> list[PlayerAction]:
    """Always in the same order."""
    if track is None:
        return []
    return [action for action in get_args(PlayerAction) if action in track.controls]


class NowPlaying(BaseModel):
    """What plays now, and what LedFx does with it."""

    model_config = _CLOSED

    source: str | None = Field(
        description="Who says so: sendspin, spotify, music_assistant, mpris or smtc; null "
        "when nothing plays"
    )
    actions: list[PlayerAction] = Field(
        description="What the player can do now: each is a POST, such as "
        "/now-playing/pause. Empty for a player that LedFx can't control"
    )
    track: Track | None
    artwork: Artwork | None
    gradient: str | None = Field(
        description="The cover's gradient of the variant in use"
    )
    updated_at: AwareDatetime | None = Field(
        description="When the source last sent something"
    )
    local_players: LocalPlayers
    config: NowPlayingSettings

    @classmethod
    def of(cls, ledfx: "LedFxCore") -> Self:
        state: NowPlayingState = ledfx.now_playing.get_current()
        return cls(
            source=state.active_source_id,
            actions=_actions_of(state.metadata),
            track=Track.of(state.metadata) if state.metadata else None,
            artwork=Artwork.of(state.artwork) if state.artwork else None,
            gradient=state.current_gradient,
            updated_at=None
            if state.updated_at is None
            else datetime.fromtimestamp(state.updated_at, UTC),
            local_players=ledfx.settings.stored.now_playing_enabled,
            config=_settings_of(ledfx.now_playing),
        )
