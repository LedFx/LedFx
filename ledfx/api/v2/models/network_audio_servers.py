"""What the v2 models of the Sendspin and the Snapcast servers share."""

from typing import Annotated

from pydantic import AfterValidator, Field

from ledfx.api.v2.models.names import Name
from ledfx.audio_inputs import input_id
from ledfx.effects.audio import NetworkSourceKind, network_device_name
from ledfx.snapcast.config import checked_client_name

InputId = Annotated[
    str,
    Field(
        description="The audio input that the server is, as GET /audio/devices has it "
        "and audio_device_id in PATCH /config takes it"
    ),
]


def input_id_of(kind: NetworkSourceKind, server_id: str) -> str:
    return input_id(network_device_name(kind, server_id))


ServerIdParam = Annotated[str, Field(min_length=1, max_length=128)]
ServerName = Annotated[
    Name,
    Field(
        title="Name",
        description="What you call the server. It can't be changed later.",
    ),
]
ClientName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        title="LedFx's name there",
        description="What the server calls this LedFx",
    ),
    AfterValidator(checked_client_name),
]
