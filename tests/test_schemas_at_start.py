"""A started LedFx has generated the settings schemas in a thread, so that the
first GET /api/schema doesn't generate them on the loop."""

import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp.test_utils import make_mocked_request
from pydantic import BaseModel

from ledfx.api.schema import SchemaEndpoint
from ledfx.configuration import schema
from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue


@pytest.fixture
def core(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LedFxCore]:
    """A LedFx that starts without its web server and without freezing."""
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr(
        "ledfx.core.HttpServer",
        MagicMock(return_value=MagicMock(start=AsyncMock(), stop=AsyncMock())),
    )
    ledfx = LedFxCore(str(tmp_path), offline_mode=True)
    try:
        yield ledfx
    finally:
        ledfx.loop.close()


def test_ledfx_generates_the_schemas_off_the_loop_before_it_freezes(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    happened: list[str] = []

    def generate(models: Iterable[type[BaseModel]]) -> None:
        on_the_loop = threading.current_thread() is threading.main_thread()
        happened.append("generated on the loop" if on_the_loop else "generated")

    monkeypatch.setattr("ledfx.core.generate_schemas", generate)
    monkeypatch.setattr(
        "ledfx.core.freeze_what_stays", lambda: happened.append("frozen")
    )

    core.loop.run_until_complete(core.async_start())
    core.loop.run_until_complete(core.async_stop(4))

    assert happened == ["generated", "frozen"]


def test_the_first_get_api_schema_generates_nothing(core: LedFxCore) -> None:
    schema._generated_schema.cache_clear()
    core.loop.run_until_complete(core.async_start())
    generated = schema._generated_schema.cache_info().misses

    response = core.loop.run_until_complete(
        SchemaEndpoint(core).get(make_mocked_request("GET", "/api/schema"))
    )
    core.loop.run_until_complete(core.async_stop(4))

    assert response.status == 200
    assert generated > 90
    assert schema._generated_schema.cache_info().misses == generated
