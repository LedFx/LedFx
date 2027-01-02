"""v2 models of what deleting something would delete and change: the answers of
GET …/removal."""

from collections.abc import Mapping
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.now_playing_references import NowPlayingPart
from ledfx.scenes import SceneRemoval as PlannedSceneRemoval
from ledfx.virtuals import Removal as PlannedRemoval
from ledfx.virtuals import VirtualReferences

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class IntegrationEntries(BaseModel):
    """What one integration keeps for a scene or a virtual."""

    model_config = _CLOSED

    integration_id: str
    entry_ids: list[str] = Field(
        description="The ids of its listeners (QLC+) or mappings (DMX input)"
    )

    @classmethod
    def each_of(cls, entries: Mapping[str, list[str]]) -> list[Self]:
        """entries: the ids by the integration's id."""
        return [
            cls(integration_id=integration_id, entry_ids=entry_ids)
            for integration_id, entry_ids in entries.items()
        ]


class Removal(BaseModel):
    """What goes and what changes when a device, a virtual, or a bridge or server with
    its devices is deleted."""

    model_config = _CLOSED

    device_ids: list[str] = Field(
        description="The devices that are deleted. A device takes each other device "
        "with it whose own virtual would be left without pixels, and a device's own "
        "virtual takes the device"
    )
    virtual_ids: list[str] = Field(description="The virtuals that are deleted")
    shortened_virtual_ids: list[str] = Field(
        description="The virtuals that stay, without their pixels on those devices"
    )
    changed_virtual_ids: list[str] = Field(
        description="The virtuals that stay, whose effect has a setting that names a "
        "deleted one: it goes back to its default"
    )
    scene_ids: list[str] = Field(
        description="The scenes that change: they set a deleted virtual, or start an "
        "effect with a setting that names one"
    )
    pad_set_ids: list[str] = Field(
        description="The sets of color pads that lose a virtual"
    )
    now_playing: list[NowPlayingPart] = Field(
        description="The parts of now playing that lose a virtual to show on. A "
        "gradient left with none is switched off"
    )
    dmx_mappings: list[IntegrationEntries] = Field(
        description="The DMX mappings on a deleted virtual. They stay, and do nothing "
        "until they get another one"
    )
    integration_ids: list[str] = Field(
        description="The integrations that stay, and use a deleted device: Sound for WLED "
        "no longer sends to it. One that sends to all WLEDs is not among them: it goes on"
    )
    control_mapping_ids: list[str] = Field(
        description="What buttons and faders do with a deleted virtual. These mappings "
        "stay, and do nothing until they get another one"
    )

    @classmethod
    def of(cls, removal: PlannedRemoval, references: VirtualReferences) -> Self:
        return cls(
            device_ids=list(removal.device_ids),
            virtual_ids=[virtual.id for virtual in removal.virtuals_to_remove],
            shortened_virtual_ids=removal.shrinking_virtual_ids(),
            changed_virtual_ids=references.virtual_ids,
            scene_ids=references.scene_ids,
            pad_set_ids=references.venue_ids,
            now_playing=references.now_playing,
            dmx_mappings=IntegrationEntries.each_of(references.dmx_mappings),
            integration_ids=references.integration_ids,
            control_mapping_ids=references.control_mapping_ids,
        )


class SceneRemoval(BaseModel):
    """What goes and what changes when a scene is deleted."""

    model_config = _CLOSED

    playlist_ids: list[str] = Field(
        description="The playlists that are deleted: they have no other scene"
    )
    shortened_playlist_ids: list[str] = Field(
        description="The playlists that stay, without the scene"
    )
    song_moment_ids: list[str] = Field(
        description="The moments of songs at which it starts, which are deleted"
    )
    integrations: list[IntegrationEntries] = Field(
        description="The listeners that are deleted"
    )
    control_mapping_ids: list[str] = Field(
        description="The mappings of the buttons that start it. They stay, and do "
        "nothing until they get another scene"
    )
    startup_scene: bool = Field(
        description="Whether LedFx starts with this scene. It then starts with none"
    )
    startup_playlist: bool = Field(
        description="Whether LedFx starts with one of the deleted playlists. It then "
        "starts with none"
    )
    silence_scene: bool = Field(
        description="Whether this is the silence scene, which is then switched off"
    )

    @classmethod
    def of(cls, removal: PlannedSceneRemoval) -> Self:
        return cls(
            playlist_ids=removal.playlist_ids,
            shortened_playlist_ids=removal.shortened_playlist_ids,
            song_moment_ids=removal.song_moment_ids,
            integrations=IntegrationEntries.each_of(removal.integration_entries),
            control_mapping_ids=removal.control_mapping_ids,
            startup_scene=removal.is_startup_scene,
            startup_playlist=removal.takes_startup_playlist,
            silence_scene=removal.is_silence_scene,
        )
