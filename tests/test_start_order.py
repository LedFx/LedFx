"""What has to be over before the lights run, when LedFx starts."""

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiohttp import web

from ledfx.core import LedFxCore
from ledfx.http_manager import mount_v2
from ledfx.log_queue import LogQueue
from tests.test_missing_own_virtuals import write_config

STRIP: dict[str, object] = {
    "id": "strip",
    "type": "dummy",
    "config": {"name": "Strip", "pixel_count": 10},
}
SHELF: dict[str, object] = {
    "id": "shelf",
    "config": {"name": "Shelf"},
    "segments": [["strip", 0, 9, False]],
    "effect": {"type": "rainbow", "config": {}},
}


async def test_api_v2_is_built_before_a_light_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lights and the building would share Python's interpreter lock. With many
    lights, it took ten times as long."""
    loop = asyncio.get_running_loop()
    monkeypatch.setattr("ledfx.core.LedFxLoop", lambda: loop)
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    write_config(tmp_path, {"devices": [STRIP], "virtuals": [SHELF]})
    core = LedFxCore(str(tmp_path), host="127.0.0.1", port=0, offline_mode=True)

    def lights_that_run() -> list[str]:
        return [virtual.name for virtual in core.virtuals.values() if virtual.active]

    ran_when_built: list[list[str]] = []

    def mount(app: web.Application, ledfx: LedFxCore) -> None:
        mount_v2(app, ledfx)
        ran_when_built.append(lights_that_run())

    monkeypatch.setattr("ledfx.http_manager.mount_v2", mount)
    try:
        await core.async_start()
        assert ran_when_built == [[]]
        assert "Shelf" in lights_that_run()
    finally:
        await core.async_stop(0)
