"""Ids as the v2 API accepts them: those that LedFx makes (ledfx.ids).

The constraints live here, not on the shared aliases, so stored configs and
v1 never see them.

VirtualIdParam and the like say which item a request acts on. Whether there is
one is for its manager to answer (a 404, say), so unlike a stored setting's
VirtualIdSetting, DeviceIdSetting or SceneIdSetting they take an id that names
nothing. Their JSON Schema still names the source of the choices.
"""

from typing import Annotated

from pydantic import StringConstraints

from ledfx.configuration.fields import (
    X_ENUM_SOURCE,
    DeviceId,
    JobId,
    JsonExtra,
    PlaylistId,
    SceneId,
    VirtualId,
)
from ledfx.ids import IdKind, id_pattern

_ID = StringConstraints(min_length=1, max_length=128)

VirtualIdParam = Annotated[
    VirtualId,
    JsonExtra({X_ENUM_SOURCE: "virtuals"}),
    StringConstraints(pattern=id_pattern(IdKind.VIRTUAL)),
]
# One of a stored list of virtuals. A client may send the list back as it read
# it, and v1 can store any id there. Whoever owns the list refuses an unknown
# virtual that was not in it.
ListedVirtualIdParam = Annotated[VirtualId, JsonExtra({X_ENUM_SOURCE: "virtuals"}), _ID]
DeviceIdParam = Annotated[
    DeviceId,
    JsonExtra({X_ENUM_SOURCE: "devices"}),
    StringConstraints(pattern=id_pattern(IdKind.DEVICE)),
]
HubIdParam = Annotated[str, StringConstraints(pattern=id_pattern(IdKind.HUB))]
# Where a virtual's segment takes its pixels from: a device, or "gap". It may
# also be the old id of a device that was gone before the ids changed, on a
# segment that stays as it is. The VirtualManager refuses any other.
SegmentDeviceIdParam = Annotated[DeviceId, JsonExtra({X_ENUM_SOURCE: "devices"}), _ID]
SceneIdParam = Annotated[
    SceneId,
    JsonExtra({X_ENUM_SOURCE: "scenes"}),
    StringConstraints(pattern=id_pattern(IdKind.SCENE)),
]
PlaylistIdParam = Annotated[
    PlaylistId,
    JsonExtra({X_ENUM_SOURCE: "playlists"}),
    StringConstraints(pattern=id_pattern(IdKind.PLAYLIST)),
]
# A built-in preset's id is a word, such as "reset".
PresetIdParam = Annotated[str, _ID]
# Made from the name, such as "aiohttp".
LicenseIdParam = Annotated[str, _ID]
PadSetIdParam = Annotated[str, StringConstraints(pattern=id_pattern(IdKind.VENUE))]
ColorIdParam = Annotated[str, JsonExtra({X_ENUM_SOURCE: "colors"}), _ID]
GradientIdParam = Annotated[str, JsonExtra({X_ENUM_SOURCE: "gradients"}), _ID]
IntegrationIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.INTEGRATION))
]
SongMomentIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.SONG_MOMENT))
]
ListenerIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.QLC_LISTENER))
]
SavedEffectIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.SAVED_EFFECT))
]
DraftIdParam = Annotated[str, StringConstraints(pattern=id_pattern(IdKind.DRAFT))]
FlashIdParam = Annotated[str, StringConstraints(pattern=id_pattern(IdKind.FLASH))]
MappingIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.DMX_MAPPING))
]
ControlMappingIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.CONTROL_MAPPING))
]
JobIdParam = Annotated[
    JobId,
    StringConstraints(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
]
