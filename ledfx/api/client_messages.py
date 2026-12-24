"""The clients that said who they are, and the messages between them: the rules that
both websockets share. The list itself is WebsocketConnection.client_metadata."""

import json
import logging
from collections.abc import Mapping
from typing import Literal, TypedDict, TypeVar

from ledfx.api.jsonutil import default
from ledfx.fsutil import HALF_AN_EMOJI_AS_JSON

_LOGGER = logging.getLogger(__name__)

ClientType = Literal[
    "controller", "visualiser", "mobile", "display", "api", "not-set", "unknown"
]
BroadcastType = Literal["visualiser_control", "scene_sync", "color_palette", "custom"]
TargetMode = Literal["all", "type", "names", "uuids"]
MAX_PAYLOAD_SIZE = 2048
MAX_NAME_LENGTH = 64


class ClientMetadata(TypedDict):
    """What LedFx knows about a connected websocket client."""

    ip: str | None
    name: str | None
    type: ClientType
    device_id: str | None
    connected_at: float | None


class TargetConfig(TypedDict, total=False):
    """Who gets a message. Each mode but all needs the field that goes with it."""

    mode: TargetMode
    value: str | None  # for the mode type
    names: list[str] | None
    uuids: list[str] | None


def default_name(client_id: str) -> str:
    """The name of a client that gave none."""
    return f"Client-{client_id[:8]}"


NameT = TypeVar("NameT")


def cut_name(name: NameT, most: int = MAX_NAME_LENGTH) -> NameT | str:
    """The first characters of name, most of them at most. v1 takes any JSON for a
    name: what isn't text stays as it is, unless its text is longer."""
    text = str(name)
    return text[:most] if len(text) > most else name


def name_taken(
    name: str, clients: Mapping[str, ClientMetadata], client_id: str
) -> bool:
    """Whether another client than client_id already uses name."""
    return any(
        other_id != client_id and metadata["name"] == name
        for other_id, metadata in clients.items()
    )


def payload_size(payload: Mapping[str, object]) -> int:
    """How many bytes payload takes as JSON. MAX_PAYLOAD_SIZE is the most."""
    text = json.dumps(payload, ensure_ascii=False, default=default)
    return len(text.encode(errors=HALF_AN_EMOJI_AS_JSON))


def filter_targets(
    target: TargetConfig, clients: Mapping[str, ClientMetadata], sender_uuid: str
) -> list[str]:
    """The ids of the clients that a message is for. Nobody, if target lacks what
    its mode needs. The mode all leaves the sender out; the others don't."""
    match target.get("mode"):
        case "all":
            return [client_id for client_id in clients if client_id != sender_uuid]
        case "type":
            value = target.get("value")
            if not value:
                _LOGGER.warning("Target mode 'type' requires 'value' field")
                return []
            return [
                client_id
                for client_id, metadata in clients.items()
                if metadata.get("type") == value
            ]
        case "names":
            names = target.get("names")
            if not names or not isinstance(names, list):
                _LOGGER.warning("Target mode 'names' requires 'names' list")
                return []
            return [
                client_id
                for client_id, metadata in clients.items()
                if metadata.get("name") in names
            ]
        case "uuids":
            uuids = target.get("uuids")
            if not uuids or not isinstance(uuids, list):
                _LOGGER.warning("Target mode 'uuids' requires 'uuids' list")
                return []
            return [client_id for client_id in uuids if client_id in clients]
        case mode:
            _LOGGER.warning("Invalid target mode: %s", mode)
            return []
