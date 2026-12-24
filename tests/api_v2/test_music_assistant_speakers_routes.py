"""/api/v2/integrations/{integration_id}/speakers of a real Music Assistant integration
that is connected to a stand-in."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.integrations import IntegrationManager, Status
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_music_assistant import (
    TOKEN,
    FakeMusicAssistant,
    media,
    player,
)

URL = "/api/v2/integrations/int_mvs1c00000/speakers"


@pytest.fixture
async def server() -> AsyncIterator[FakeMusicAssistant]:
    async with FakeMusicAssistant(
        player("Lounge", "idle", media()),
        player("kitchen", "playing", media()),
        player("Bath", "idle", available=False),
        player("Of a program", "idle", hide_in_ui=True),
    ) as server:
        yield server


@pytest.fixture
async def v2_ledfx(server: FakeMusicAssistant) -> AsyncIterator[MagicMock]:
    settings = {"ip_address": "127.0.0.1", "port": server.port, "token": TOKEN}
    core = fake_ledfx(
        {
            "integrations": [
                {
                    "id": "int_mvs1c00000",
                    "type": "music_assistant",
                    "config": {"name": "Music", **settings},
                },
                {"id": "int_desk000000", "type": "qlc", "config": {"name": "Desk"}},
            ]
        }
    )
    core.loop = asyncio.get_running_loop()
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()


async def test_it_lists_the_speakers_by_name(v2_client: Client) -> None:
    integrations = core_of(v2_client).integrations
    await integrations.set_active("int_mvs1c00000", True)
    async with asyncio.timeout(5):
        while (response := await v2_client.get(URL)).status != 200:
            await asyncio.sleep(0.01)
    assert integrations.get("int_mvs1c00000").status == Status.CONNECTED
    assert await response.json() == [
        {"id": "bath", "name": "Bath", "online": False, "is_playing": False},
        {
            "id": "kitchen",
            "name": "kitchen",
            "online": True,
            "is_playing": True,
        },
        {"id": "lounge", "name": "Lounge", "online": True, "is_playing": False},
    ]


async def test_it_needs_a_connection(v2_client: Client) -> None:
    problem = await expect_problem(await v2_client.get(URL), 409, "conflict")
    assert problem["detail"] == ("The integration is not connected to Music Assistant.")


async def test_another_type_has_none(v2_client: Client) -> None:
    url = URL.replace("int_mvs1c00000", "int_desk000000")
    await expect_problem(await v2_client.get(url), 404, "not-found")
