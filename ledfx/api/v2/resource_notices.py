"""Which resources an event says changed: the one table from the events that
LedFx fires, which v1 sends as they are, to v2's change notices."""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from operator import attrgetter

from ledfx.api.v2.models.live import ResourceNotice
from ledfx.events import Event, Resource, ResourceChange, ResourceChangedEvent


@dataclass(frozen=True)
class _About:
    """What one kind of event says about one resource."""

    resource: Resource
    # Reads the id from the event; without it, all of them may have changed,
    # or there is only one.
    id_of: Callable[[Event], str] | None = None
    change: ResourceChange = "changed"

    def notice(self, event: Event) -> ResourceNotice:
        return ResourceNotice(
            resource=self.resource,
            id=None if self.id_of is None else self.id_of(event),
            change=self.change,
        )


_VIRTUAL = _About(Resource.VIRTUAL, attrgetter("virtual_id"))
_DEVICE = _About(Resource.DEVICE, attrgetter("device_id"))
_SCENE = _About(Resource.SCENE, attrgetter("scene_id"))
_CLIENT = _About(Resource.CLIENT, attrgetter("client_id"))
_CONFIG = _About(Resource.CONFIG)
_SYSTEM = _About(Resource.SYSTEM)
_AUDIO_DEVICE = _About(Resource.AUDIO_DEVICE)
_NOW_PLAYING = _About(Resource.NOW_PLAYING)
_PLAYLIST_PLAYER = _About(Resource.PLAYLIST_PLAYER)

_NOTICES: Mapping[str, tuple[_About, ...]] = {
    Event.VIRTUAL_CONFIG_UPDATE: (_VIRTUAL,),
    Event.VIRTUAL_PAUSE: (_VIRTUAL,),
    Event.EFFECT_SET: (_VIRTUAL,),
    Event.EFFECT_UPDATED: (_VIRTUAL,),
    Event.EFFECT_CLEARED: (_VIRTUAL,),
    Event.VIRTUAL_REMOVED: (
        _About(Resource.VIRTUAL, attrgetter("virtual_id"), "removed"),
    ),
    Event.DEVICES_UPDATED: (_DEVICE,),
    Event.DEVICE_GEOMETRY_CHANGED: (_DEVICE,),
    Event.SCENE_ACTIVATED: (_SCENE,),
    Event.SCENE_DELETED: (_About(Resource.SCENE, attrgetter("scene_id"), "removed"),),
    Event.SCENE_NAMES_CHANGED: (_About(Resource.SCENE),),
    Event.PLAYLIST_STARTED: (_PLAYLIST_PLAYER,),
    Event.PLAYLIST_ADVANCED: (_PLAYLIST_PLAYER,),
    Event.PLAYLIST_STOPPED: (_PLAYLIST_PLAYER,),
    Event.PLAYLIST_PAUSED: (_PLAYLIST_PLAYER,),
    Event.PLAYLIST_RESUMED: (_PLAYLIST_PLAYER,),
    Event.BASE_CONFIG_UPDATE: (_CONFIG, _SYSTEM),  # restart_required
    Event.AUDIO_INPUT_DEVICE_CHANGED: (_CONFIG, _AUDIO_DEVICE),
    Event.AUDIO_DEVICE_LIST_CHANGED: (_AUDIO_DEVICE,),
    Event.AUDIO_SOURCE_ERROR: (_AUDIO_DEVICE,),
    Event.GLOBAL_PAUSE: (_SYSTEM,),
    Event.SILENCE_SCENE_ENTERED: (_SYSTEM,),
    Event.SILENCE_SCENE_EXITED: (_SYSTEM,),
    Event.NOW_PLAYING_TRACK_CHANGED: (_NOW_PLAYING,),
    Event.NOW_PLAYING_METADATA_CHANGED: (_NOW_PLAYING,),
    Event.NOW_PLAYING_ARTWORK_CHANGED: (_NOW_PLAYING,),
    Event.NOW_PLAYING_GRADIENT_CHANGED: (_NOW_PLAYING,),
    Event.NOW_PLAYING_CLEARED: (_NOW_PLAYING,),
    Event.CLIENT_CONNECTED: (_CLIENT,),
    Event.CLIENT_DISCONNECTED: (
        _About(Resource.CLIENT, attrgetter("client_id"), "removed"),
    ),
    Event.CLIENTS_UPDATED: (_About(Resource.CLIENT),),
}

# These say something else: frames, measurements, messages between clients.
NOT_A_CHANGE = frozenset(
    {
        Event.LEDFX_SHUTDOWN,
        # It has the device's name, not its id: DEVICE_GEOMETRY_CHANGED comes
        # right after it, with the id.
        Event.DEVICE_CREATED,
        # The palette sends a ResourceChangedEvent with the id beside it.
        Event.COLORS_UPDATED,
        Event.DEVICE_UPDATE,
        Event.VIRTUAL_UPDATE,
        Event.VISUALISATION_UPDATE,
        Event.FRONTEND_VISUALISER_DATA,
        Event.GRAPH_UPDATE,
        Event.EFFECT_CYCLE_COMPLETE,
        Event.PRESET_ACTIVATED,  # nothing fires it
        Event.VIRTUAL_DIAG,
        Event.GENERAL_DIAG,
        Event.CLIENT_SYNC,
        Event.CLIENT_BROADCAST,
        Event.SONG_DETECTED,
        Event.DMX_HEARD,  # subscribe_dmx sends it
        Event.OSC_HEARD,  # subscribe_osc sends it
    }
)


def notices_of(event: Event) -> list[ResourceNotice]:
    """The resources that event says changed."""
    if isinstance(event, ResourceChangedEvent):
        return [
            ResourceNotice(resource=event.resource, id=event.id, change=event.change)
        ]
    return [about.notice(event) for about in _NOTICES.get(event.event_type, ())]


def event_types_about(resources: Collection[Resource]) -> list[str]:
    """The types of the events that can say one of resources changed."""
    return [
        Event.RESOURCE_CHANGED,
        *(
            event_type
            for event_type, abouts in _NOTICES.items()
            if any(about.resource in resources for about in abouts)
        ),
    ]
