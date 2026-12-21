"""Ids as the v2 API accepts them: opaque strings of 1 to 128 characters.

The constraints live here, not on the shared aliases, so stored configs and
v1 never see them. Ids have no pattern: ``dj bird``,
``Rainbow-lr`` and ``Küche`` are all valid.

VirtualIdParam and the like say which item a request acts on. Whether there is
one is for its manager to answer (a 404, say), so unlike a stored setting's
VirtualId, DeviceId or SceneId they take an id that names nothing. Their JSON
Schema still names the source of the choices.
"""

from typing import Annotated

from pydantic import StringConstraints

from ledfx.configuration.fields import (
    X_ENUM_SOURCE,
    DeviceIdStr,
    JobId,
    JsonExtra,
    PlaylistIdStr,
    SceneIdStr,
    VirtualIdStr,
)
from ledfx.ids import IdKind, id_pattern

_ID = StringConstraints(min_length=1, max_length=128)

VirtualIdParam = Annotated[VirtualIdStr, JsonExtra({X_ENUM_SOURCE: "virtuals"}), _ID]
DeviceIdParam = Annotated[DeviceIdStr, JsonExtra({X_ENUM_SOURCE: "devices"}), _ID]
SceneIdParam = Annotated[SceneIdStr, JsonExtra({X_ENUM_SOURCE: "scenes"}), _ID]
PlaylistIdParam = Annotated[PlaylistIdStr, JsonExtra({X_ENUM_SOURCE: "playlists"}), _ID]
PresetIdParam = Annotated[str, _ID]
VenueIdParam = Annotated[str, _ID]
ColorIdParam = Annotated[str, JsonExtra({X_ENUM_SOURCE: "colors"}), _ID]
GradientIdParam = Annotated[str, JsonExtra({X_ENUM_SOURCE: "gradients"}), _ID]
IntegrationIdParam = Annotated[str, _ID]
# <song id>-<position>, with room for the longest song id v2 takes.
TriggerIdParam = Annotated[str, StringConstraints(min_length=1, max_length=300)]
ListenerIdParam = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
MappingIdParam = Annotated[
    str, StringConstraints(pattern=id_pattern(IdKind.DMX_MAPPING))
]
JobIdParam = Annotated[
    JobId,
    StringConstraints(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
]
