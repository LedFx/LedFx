"""The AsyncAPI document of the websocket: built, served, dumped, committed."""

import hashlib
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient
from jsonschema import Draft7Validator

from ledfx.api.v2.core.asyncapi import build_asyncapi
from ledfx.api.v2.core.binding import BuildError
from ledfx.api.v2.core.live import LiveMessages, LiveRouter, discover_live_routers
from ledfx.api.v2.core.registry import build_standalone_asyncapi
from ledfx.api.v2.models.live import ClientMessage, Ok, ServerMessage
from ledfx.configuration.jsonshape import as_dict, as_list
from tests.api_v2 import live_message_tables
from tests.api_v2.docs_sections import DOC

Client = TestClient[web.Request, web.Application]
Document = dict[str, object]

COMMITTED = Path(__file__).resolve().parents[2] / "openapi" / "ledfx-v2-asyncapi.json"
# github.com/asyncapi/spec-json-schemas v6.11.1, schemas/3.1.0.json, without its
# whitespace. Its licence is beside it.
OFFICIAL = Path(__file__).with_name("asyncapi") / "asyncapi-3.1.0.json"

DRAFT_7 = frozenset(
    [
        "$ref",
        "$comment",
        "type",
        "enum",
        "const",
        "title",
        "description",
        "default",
        "examples",
        "readOnly",
        "writeOnly",
        "format",
        "contentMediaType",
        "contentEncoding",
        "multipleOf",
        "maximum",
        "exclusiveMaximum",
        "minimum",
        "exclusiveMinimum",
        "maxLength",
        "minLength",
        "pattern",
        "items",
        "additionalItems",
        "maxItems",
        "minItems",
        "uniqueItems",
        "contains",
        "maxProperties",
        "minProperties",
        "required",
        "properties",
        "patternProperties",
        "additionalProperties",
        "dependencies",
        "propertyNames",
        "if",
        "then",
        "else",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
    ]
)
SAYS_NOTHING_NEW = frozenset({"title", "description", "default", "examples"})


@pytest.fixture(scope="module")
def document() -> Document:
    return build_asyncapi(LiveMessages(discover_live_routers()), version="9.9.9")


def _official_errors(document: Document) -> list[str]:
    schema = json.loads(OFFICIAL.read_text(encoding="utf-8"))
    return [error.message for error in Draft7Validator(schema).iter_errors(document)]


def test_it_is_asyncapi_3_1(document: Document) -> None:
    assert document["asyncapi"] == "3.1.0"
    assert as_dict(document["info"])["version"] == "9.9.9"
    assert _official_errors(document) == []


def test_the_official_schema_refuses_a_broken_document(document: Document) -> None:
    broken = json.loads(json.dumps(document))
    broken["operations"]["close"]["action"] = "sned"
    assert _official_errors(broken)


def test_an_operation_says_what_is_sent_answered_and_sent_later(
    document: Document,
) -> None:
    def refs(*names: str) -> list[dict[str, str]]:
        return [{"$ref": f"#/channels/websocket/messages/{name}"} for name in names]

    channel = {"$ref": "#/channels/websocket"}
    operations = as_dict(document["operations"])

    assert operations["subscribe_changes"] == {
        "action": "receive",
        "channel": channel,
        "summary": "Hear which resources change.",
        "tags": [{"name": "changes"}],
        "messages": refs("SubscribeChanges"),
        "reply": {"channel": channel, "messages": refs("Ok", "Refused")},
    }
    assert operations["subscribe_changes.sends"] == {
        "action": "send",
        "channel": channel,
        "summary": "What subscribe_changes opens.",
        "tags": [{"name": "changes"}],
        "messages": refs("Changes"),
    }
    assert "close.sends" not in operations
    assert as_dict(operations["hello"])["action"] == "send"


def test_every_message_of_the_table_is_in_it(document: Document) -> None:
    handled = {
        handler.message_type
        for handler in LiveMessages(discover_live_routers()).handlers
    }
    messages = as_dict(as_dict(document["components"])["messages"])
    names = [as_dict(message)["name"] for message in messages.values()]
    assert set(names) == handled | {
        "hello",
        "ok",
        "error",
        "changes",
        "PreviewFrame",
        "virtual_diagnostics",
        "audio_level",
        "song_part",
        "sound_signals",
        "spectrum_bands",
        "SpectrumFrame",
        "dmx",
        "log",
        "client_messages",
        "SoundBlock",
        "Picture",
    }
    assert len(names) == len(set(names))
    websocket = as_dict(as_dict(document["channels"])["websocket"])
    assert websocket["address"] == "/api/v2/websocket"
    assert set(as_dict(websocket["messages"])) == set(messages)


def test_a_binary_message_says_its_layout(document: Document) -> None:
    messages = as_dict(as_dict(document["components"])["messages"])
    frame = as_dict(messages["PreviewFrame"])
    assert frame["contentType"] == "application/octet-stream"
    assert frame["x-ledfx-binary-kind"] == 1
    assert "8-11: the id" in str(frame["description"])
    assert frame["x-ledfx-binary-header"] == {
        "byte_order": "little",
        "length": 12,
        "fields": [
            {"name": "kind", "offset": 0, "type": "uint8"},
            {"name": "rows", "offset": 2, "type": "uint16"},
            {"name": "columns", "offset": 4, "type": "uint16"},
            {"name": "id", "offset": 8, "type": "uint32"},
        ],
    }
    assert frame["x-ledfx-binary-data"] == {"type": "uint8", "values_per_cell": 3}


def test_a_stream_of_the_client_says_what_goes_into_it(document: Document) -> None:
    operation = as_dict(as_dict(document["operations"])["open_sound_stream.takes"])
    assert operation["action"] == "receive"
    assert operation["messages"] == [
        {"$ref": "#/channels/websocket/messages/SoundBlock"}
    ]
    messages = as_dict(as_dict(document["components"])["messages"])
    block = as_dict(messages["SoundBlock"])
    assert block["x-ledfx-binary-kind"] == 3
    assert block["x-ledfx-binary-data"] == {"type": "int16", "values_per_cell": 1}


def test_every_message_has_a_summary_that_is_a_sentence(document: Document) -> None:
    messages = as_dict(as_dict(document["components"])["messages"])
    for name, message in messages.items():
        assert str(as_dict(message)["summary"]).endswith("."), name


def _schemas(node: object) -> Iterator[dict[str, object]]:
    """Every schema at and below node."""
    if not isinstance(node, dict):
        return
    schema = as_dict(node)
    yield schema
    for key in ("properties", "patternProperties"):
        for child in as_dict(schema.get(key)).values():
            yield from _schemas(child)
    for key in ("allOf", "anyOf", "oneOf"):
        for child in as_list(schema.get(key)):
            yield from _schemas(child)
    for key in ("items", "additionalProperties", "propertyNames", "contains", "not"):
        yield from _schemas(schema.get(key))


def test_its_schemas_are_draft_7(document: Document) -> None:
    """AsyncAPI's own schema format. A newer keyword would be ignored."""
    components = as_dict(as_dict(document["components"])["schemas"])
    for name, component in components.items():
        for schema in _schemas(component):
            ours = {key for key in schema if key.startswith("x-ledfx-")}
            assert set(schema) - ours <= DRAFT_7, name
            if "$ref" in schema:  # draft 7 ignores what stands beside it
                assert set(schema) - {"$ref"} <= SAYS_NOTHING_NEW, name


def test_what_a_client_sends_is_closed_and_bounded(document: Document) -> None:
    components = as_dict(as_dict(document["components"])["schemas"])
    for handler in LiveMessages(discover_live_routers()).handlers:
        for schema in _schemas(components[handler.model.__name__]):
            if schema.get("type") == "object":
                # One is for the clients to fill, and bounded as a whole.
                closed = schema["additionalProperties"] is False
                assert closed or "x-ledfx-max-json-bytes" in schema
            if schema.get("type") == "array":
                assert "maxItems" in schema
            if schema.get("type") == "integer":
                assert {"minimum", "maximum"} <= set(schema)
            if schema.get("type") == "string" and not {"const", "enum"} & set(schema):
                assert {"maxLength", "pattern"} & set(schema)


def test_what_ledfx_sends_is_open(document: Document) -> None:
    components = as_dict(as_dict(document["components"])["schemas"])
    for name in ("Hello", "Ok", "Refused", "Changes", "ResourceNotice", "Problem"):
        assert "additionalProperties" not in as_dict(components[name])


def test_two_messages_with_one_name_stop_the_build() -> None:
    def server_message() -> type[ServerMessage]:
        class Twin(ServerMessage):
            """One of two."""

            type: Literal["twin"] = "twin"

        return Twin

    class Ask(ClientMessage):
        """Ask for twins."""

        type: Literal["ask"]

    live = LiveRouter(tag="twins")

    @live.on(sends=[server_message(), server_message()])
    def ask(message: Ask) -> Ok:
        return Ok(id=message.id)

    with pytest.raises(BuildError, match="'Twin' is used by"):
        build_asyncapi(LiveMessages([live]), version="1")


async def test_it_is_served_with_an_etag(v2_client: Client) -> None:
    response = await v2_client.get("/api/v2/asyncapi.json")
    assert response.status == 200
    assert response.content_type == "application/json"
    body = await response.read()
    assert json.loads(body) == build_standalone_asyncapi()
    etag = response.headers["ETag"]
    assert etag == f'W/"{hashlib.sha256(body).hexdigest()}"'

    cached = await v2_client.get(
        "/api/v2/asyncapi.json", headers={"If-None-Match": etag}
    )
    assert cached.status == 304
    assert cached.headers["ETag"] == etag


@pytest.mark.timeout(120)
def test_the_committed_document_is_what_the_dump_writes(tmp_path: Path) -> None:
    """In every environment: no optional plugin has a part in it."""
    out = tmp_path / "asyncapi.json"
    subprocess.run(
        [sys.executable, "-m", "ledfx", "--dump-asyncapi", str(out)],
        check=True,
        timeout=120,
    )
    assert COMMITTED.read_text("utf-8") == out.read_text("utf-8"), (
        "openapi/ledfx-v2-asyncapi.json is stale: run "
        "`uv run ledfx --dump-asyncapi openapi/ledfx-v2-asyncapi.json`"
    )


def test_the_docs_list_the_same_messages() -> None:
    doc = DOC.read_text(encoding="utf-8")
    assert doc == live_message_tables.with_tables(doc), (
        "docs/api_v2.md is out of date: run "
        "`uv run python -m tests.api_v2.live_message_tables`"
    )
