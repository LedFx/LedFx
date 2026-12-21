"""v1 goldens for the schemas.

Recorded before the export moved out of the v1 handler; every later change
must keep these bytes, except where a commit re-records a golden on purpose
and says so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

Each schema is kept as the sha256 of its text: what the schemas say is pinned,
readably, by tests/configuration/snapshots (schemas_dump.json for LedFx's own
sections, plugin_models.json for the plugins).
"""

import hashlib
import json

from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.schemas import SchemasEndpoint
from ledfx.api.schemas_kind import SchemasKindEndpoint
from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.jsonshape import as_dict
from tests.configuration.test_plugin_model_snapshot import PLATFORM_OPTIONAL
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.v1_golden.harness import Step, build_app, check, golden_names, replay

load_plugin_registries()

ENDPOINTS = (SchemasEndpoint, SchemasKindEndpoint)
SCHEMAS = "/api/schemas"
PLUGIN_KINDS = ("devices", "integrations", "effects")
OPTIONAL_TYPES = {key.rsplit(":", 1)[-1] for key in PLATFORM_OPTIONAL}

REFUSED: list[Step] = [
    ("GET", f"{SCHEMAS}/nope", None),
    ("GET", f"{SCHEMAS}/effect", None),
    ("GET", f"{SCHEMAS}/effects/rainbow", None),
    ("POST", SCHEMAS, {}),
    ("PUT", f"{SCHEMAS}/effects", {}),
]


def _digest(schema: object) -> str:
    """The sha256 of the schema as v1 writes it, without the frame rates: they
    depend on the machine's clock, and only they have examples."""
    for setting in as_dict(as_dict(schema).get("properties")).values():
        rate = as_dict(setting)
        if "examples" in rate:
            rate["examples"] = rate["default"] = "<fps>"
    return hashlib.sha256(json.dumps(schema).encode()).hexdigest()


def _entry(entry: object) -> dict[str, object]:
    """A v1 entry with its schema as a digest, in the same key order."""
    return {
        key: _digest(value) if key == "schema" else value
        for key, value in as_dict(entry).items()
    }


async def test_schemas_match_the_golden() -> None:
    app = build_app(fake_ledfx(), ENDPOINTS)
    async with TestClient(TestServer(app)) as client:
        response = await client.get(SCHEMAS)
        text = await response.text()
        content_type = response.headers["Content-Type"]
        body = as_dict(json.loads(text))
        # Reading the answer lost nothing, so the golden says it all.
        assert text == json.dumps(body)

        for kind, value in body.items():
            one = await client.get(f"{SCHEMAS}/{kind}")
            assert one.status == 200
            assert one.headers["Content-Type"] == content_type
            assert await one.text() == json.dumps({kind: value})

    kinds: list[object] = []
    for kind, value in body.items():
        if kind in PLUGIN_KINDS:
            entries: object = [
                {type_id: _entry(entry)}
                for type_id, entry in as_dict(value).items()
                if type_id not in OPTIONAL_TYPES
            ]
        else:
            entries = _entry(value)
        kinds.append({kind: entries})
    record = {"status": response.status, "content_type": content_type, "body": kinds}
    check("schemas", "schemas", [record])


async def test_refusals_match_the_golden() -> None:
    app = build_app(fake_ledfx(), ENDPOINTS)
    check("schemas", "refused", await replay(app, REFUSED))


def test_every_golden_has_a_test() -> None:
    assert golden_names("schemas") == {"schemas", "refused"}
