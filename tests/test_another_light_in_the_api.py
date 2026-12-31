"""A LedFx whose Blender shows another light answers everybody as any other does."""

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import NamedTuple
from unittest.mock import MagicMock

import pytest
from aiohttp import ClientSession, web

from ledfx.api.v2.core.app import V2_PREFIX
from ledfx.configuration.jsonshape import as_dict
from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue
from tests.api_v2.live_client import greeted
from tests.api_v2.test_v1_coverage import operations_served

V2 = V2_PREFIX
# v1's that look for something outside of LedFx, and its websocket.
NOT_ASKED = re.compile(
    r"/api/(find_|sendspin/discover|ping/|websocket|audio/devices|comports)"
)


class Client(NamedTuple):
    session: ClientSession
    app: web.Application


@pytest.fixture
async def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Client]:
    """All of LedFx's API, over a core that runs in the loop of the test."""
    loop = asyncio.get_running_loop()
    monkeypatch.setattr("ledfx.core.LedFxLoop", lambda: loop)
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    core = LedFxCore(str(tmp_path), host="127.0.0.1", port=0, offline_mode=True)
    await core.async_start()
    assert core.http.runner is not None
    port = core.http.runner.addresses[0][1]
    async with ClientSession(f"http://127.0.0.1:{port}") as session:
        yield Client(session, core.http.app)
    await core.async_stop(0)


async def sent(client: Client, method: str, path: str, body: object = None) -> object:
    """What LedFx answers to a request to v2 that works."""
    async with client.session.request(method, V2 + path, json=body) as answer:
        assert answer.ok, await answer.text()
        return await answer.json()


async def with_a_blender(client: Client) -> dict[str, str]:
    """Start a Blender that shows another light, also in a scene and a preset. The ids
    for the paths that name something."""
    lights: list[str] = []
    devices: list[str] = []
    for name in ("Wall", "Shelf"):
        new = {"type": "dummy", "config": {"name": name, "pixel_count": 30}}
        device = as_dict(await sent(client, "POST", "/devices", new))
        devices.append(str(device["id"]))
        lights.append(str(device["own_virtual_id"]))
    wall, shelf = lights
    await sent(client, "PUT", f"/virtuals/{shelf}/effect", {"type": "rainbow"})
    mask = {"type": "another_light", "config": {"virtual_id": shelf}}
    blender = {"type": "blender", "parts": {"mask": mask}}
    await sent(client, "PUT", f"/virtuals/{wall}/effect", blender)
    scene = as_dict(await sent(client, "POST", "/scenes", {"name": "Evening"}))
    save = f"/virtuals/{wall}/save-preset"
    preset = as_dict(await sent(client, "POST", save, {"name": "Mine"}))
    return {
        "virtual_id": wall,
        "device_id": devices[0],
        "scene_id": str(scene["id"]),
        "effect_id": "blender",
        "preset_id": str(preset["id"]),
        "part": "mask",
        "kind": "effects",
    }


async def test_a_page_hears_of_every_change(client: Client) -> None:
    ids = await with_a_blender(client)
    live = await greeted(await client.session.ws_connect(f"{V2}/websocket"))
    assert await live.ask("subscribe_changes", 1) == {
        "type": "ok",
        "id": 1,
        "fps": None,
    }
    speed = {"config": {"mask_cutoff": 0.5}}
    await sent(client, "PATCH", f"/virtuals/{ids['virtual_id']}/effect", speed)
    heard = (await live.receive())["changes"]
    assert isinstance(heard, list)
    changed = {"resource": "virtual", "id": ids["virtual_id"], "change": "changed"}
    assert changed in heard
    await live.socket.close()


async def test_every_get_answers(client: Client) -> None:
    ids = await with_a_blender(client)
    gets = [o.removeprefix("GET ") for o in operations_served(client.app)]
    paths = [
        path for path in gets if path.startswith("/") and not NOT_ASKED.match(path)
    ]
    openapi = as_dict(await sent(client, "GET", "/openapi.json"))
    paths += [
        path
        for path, methods in as_dict(openapi["paths"]).items()
        if "get" in as_dict(methods)
    ]
    failed: dict[str, str] = {}
    asked = 0
    for path in paths:
        if path.endswith("/websocket"):
            continue
        names = set(re.findall(r"\{(\w+)\}", path))
        if not names <= ids.keys():
            continue  # it is of something that isn't there
        asked += 1
        async with client.session.get(path.format(**ids)) as answer:
            # 503 is for what this computer doesn't have, such as Sendspin.
            if answer.status == 500:
                failed[path] = await answer.text()
    assert failed == {}
    assert asked > 70


async def matching_preset(client: Client, virtual_id: str) -> object:
    """That of its mask."""
    shown = as_dict(await sent(client, "GET", f"/virtuals/{virtual_id}"))
    return as_dict(shown["matching_part_preset_ids"])["mask"]


async def test_it_has_no_presets(client: Client) -> None:
    wall = (await with_a_blender(client))["virtual_id"]
    assert await sent(client, "GET", f"/virtuals/{wall}/presets?part=mask") == []
    assert await matching_preset(client, wall) is None
    # Its defaults, which are the preset "reset" of any other effect.
    part = f"/virtuals/{wall}/effect/parts/mask"
    await sent(client, "PUT", part, {"type": "another_light"})
    assert await matching_preset(client, wall) is None
    new = {"name": "Mine", "part": "mask"}
    async with client.session.post(
        f"{V2}/virtuals/{wall}/save-preset", json=new
    ) as refused:
        assert refused.status == 409
        message = (await refused.json())["message"]
        assert message["key"] == "effect_has_no_presets"
