"""The setting that caps the rate of v2's previews."""

import pytest
from aiohttp.test_utils import TestClient, TestServer
from pydantic import ValidationError

from ledfx.api.config import ConfigEndpoint
from ledfx.api.schema import SchemaEndpoint
from ledfx.configuration.models import RESTART_FIELDS, LedFxConfig
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.configuration.schema import export_schema
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.v1_golden.harness import build_app


def test_it_caps_nothing_until_it_is_set() -> None:
    assert LedFxConfig().preview_max_fps == 120


@pytest.mark.parametrize("fps", [0, 121])
def test_it_is_a_rate_a_preview_can_have(fps: int) -> None:
    with pytest.raises(ValidationError):
        LedFxConfig(preview_max_fps=fps)


def test_it_can_be_set_and_needs_no_restart() -> None:
    assert "preview_max_fps" in PERMITTED_KEYS["core"]
    assert "preview_max_fps" not in RESTART_FIELDS


async def test_v1_does_not_show_it() -> None:
    app = build_app(fake_ledfx(), [ConfigEndpoint, SchemaEndpoint])
    async with TestClient(TestServer(app)) as client:
        config = await (await client.get("/api/config")).text()
        form = await (await client.get("/api/schema", json="core")).text()
    for shown in (config, form, str(export_schema(LedFxConfig))):
        assert "visualisation_fps" in shown
        assert "preview_max_fps" not in shown


async def test_v1_refuses_it_like_any_setting_it_does_not_know() -> None:
    ledfx = fake_ledfx()
    app = build_app(ledfx, [ConfigEndpoint])
    async with TestClient(TestServer(app)) as client:
        for name in ("preview_max_fps", "no_such_setting"):
            answer = await client.put("/api/config", json={name: 30})
            refused = await answer.json()
            assert (answer.status, refused["status"]) == (200, "failed")
            assert refused["payload"]["type"] == "error"
            assert name in refused["payload"]["reason"]
    assert ledfx.config.preview_max_fps == 120
