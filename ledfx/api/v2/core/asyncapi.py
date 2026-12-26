"""Build the AsyncAPI 3.1 document for the v2 websocket from its table of
messages."""

from collections.abc import Sequence

from pydantic import TypeAdapter

from ledfx.api.v2.core.app import V2_PREFIX
from ledfx.api.v2.core.component_schemas import (
    COMPONENT_REF,
    SchemaInput,
    component_schemas,
    summary_and_description,
)
from ledfx.api.v2.core.live import LiveMessages, message_type
from ledfx.api.v2.models.live import (
    BinaryMessage,
    ClientMessage,
    Hello,
    Refused,
    ServerMessage,
    binary_header_layout,
)
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.schema import strip_backend_keys

ASYNCAPI_VERSION = "3.1.0"
_CHANNEL = {"$ref": "#/channels/websocket"}

Message = type[ClientMessage] | type[ServerMessage] | BinaryMessage


def build_asyncapi(messages: LiveMessages, *, version: str) -> dict[str, object]:
    """The AsyncAPI document for messages. It is written from LedFx's side:
    LedFx receives what a client sends."""
    operations: dict[str, object] = {
        "hello": {
            "action": "send",
            "channel": _CHANNEL,
            "summary": "The first message of a connection.",
            "messages": _refs([Hello]),
        }
    }
    taken: list[type[ClientMessage]] = []
    streamed: list[BinaryMessage] = []
    sent: list[type[ServerMessage] | BinaryMessage] = [Hello, Refused]
    for handler in messages.handlers:
        name, tags = handler.message_type, [{"name": handler.spec.tag}]
        answers: list[type[ServerMessage]] = []
        if handler.answer is not None:
            answers.append(handler.answer)
        operations[name] = {
            "action": "receive",
            "channel": _CHANNEL,
            "summary": summary_and_description(handler.model)["summary"],
            "tags": tags,
            "messages": _refs([handler.model]),
            "reply": {"channel": _CHANNEL, "messages": _refs([*answers, Refused])},
        }
        if handler.spec.sends:
            operations[f"{name}.sends"] = {
                "action": "send",
                "channel": _CHANNEL,
                "summary": f"What {name} opens.",
                "tags": tags,
                "messages": _refs(handler.spec.sends),
            }
        if handler.spec.takes:
            operations[f"{name}.takes"] = {
                "action": "receive",
                "channel": _CHANNEL,
                "summary": f"What the client sends into the stream of {name}.",
                "tags": tags,
                "messages": _refs(handler.spec.takes),
            }
        taken.append(handler.model)
        streamed.extend(handler.spec.takes)
        sent.extend(answers)
        sent.extend(handler.spec.sends)
    sent = list(dict.fromkeys(sent))

    inputs: list[SchemaInput] = [
        *((m.__name__, "validation", TypeAdapter[object](m)) for m in taken),
        *(
            (m.__name__, "serialization", TypeAdapter[object](m))
            for m in sent
            if not isinstance(m, BinaryMessage)
        ),
    ]
    _, components = component_schemas(inputs)
    every_message: list[Message] = [*taken, *dict.fromkeys(streamed), *sent]
    document: dict[str, object] = {
        "asyncapi": ASYNCAPI_VERSION,
        "info": {
            "title": "LedFx live API",
            "version": version,
            "description": "What changes in LedFx while it happens, over one"
            " websocket. Clients must ignore message types, resources and fields"
            " they do not know, and expect values that are not in an enum of a"
            " message from LedFx here: new ones are additive. LedFx answers a message it"
            " does not know with an error. The first byte of a binary message is"
            " its kind. The layout of a kind never changes: another layout gets a"
            " kind of its own, which comes only to a client that asks for it when"
            " it subscribes. Bytes that no field of the header has are reserved:"
            " LedFx sends 0, and clients must ignore what they hold. A client that"
            " sends binary messages puts 0 there too.",
        },
        "defaultContentType": "application/json",
        "channels": {
            "websocket": {
                "address": f"{V2_PREFIX}/websocket",
                "messages": {
                    _key(message): {"$ref": f"#/components/messages/{_key(message)}"}
                    for message in every_message
                },
            }
        },
        "operations": operations,
        "components": {
            "messages": {
                _key(message): _described(message) for message in every_message
            },
            "schemas": components,
        },
    }
    return as_dict(strip_backend_keys(document))


def _key(message: Message) -> str:
    """The name of a message in the document's maps."""
    if isinstance(message, BinaryMessage):
        return message.name
    return message.__name__


def _described(message: Message) -> dict[str, object]:
    if isinstance(message, BinaryMessage):
        return {
            "name": message.name,
            "contentType": "application/octet-stream",
            "summary": message.summary,
            "description": message.description,
            "payload": {"type": "string", "format": "binary"},
            "x-ledfx-binary-kind": message.kind,
            "x-ledfx-binary-header": binary_header_layout(),
            "x-ledfx-binary-data": {
                "type": message.data_type,
                "values_per_cell": message.values_per_cell,
            },
        }
    return {
        "name": message_type(message),
        **summary_and_description(message),
        "payload": {"$ref": COMPONENT_REF.format(model=message.__name__)},
    }


def _refs(messages: Sequence[Message]) -> list[dict[str, str]]:
    return [
        {"$ref": f"#/channels/websocket/messages/{_key(message)}"}
        for message in messages
    ]
