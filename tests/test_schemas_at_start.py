"""A started LedFx has generated the settings schemas in a thread, so that the
first GET /api/schema doesn't generate them on the loop."""

import logging
import threading
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp.test_utils import make_mocked_request
from pydantic import BaseModel, Field, TypeAdapter, create_model

from ledfx.api.schema import SchemaEndpoint
from ledfx.configuration import schema
from ledfx.configuration.models import WledPreferences
from ledfx.configuration.plugin import PluginConfig
from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue
from tests.test_utilities.logged import logged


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
        time.sleep(0.2)  # so that LedFx can't freeze before it's done
        happened.append("generated on the loop" if on_the_loop else "generated")

    monkeypatch.setattr("ledfx.core.generate_schemas", generate)
    monkeypatch.setattr(
        "ledfx.core.freeze_what_came_since", lambda: happened.append("frozen")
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


def test_one_schema_that_fails_leaves_the_start_and_the_others(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    real_adapter = schema.TypeAdapter

    def adapter(model: type[BaseModel]) -> TypeAdapter[BaseModel]:
        if model is WledPreferences:
            raise ValueError("no schema")
        return real_adapter(model)

    schema._generated_schema.cache_clear()
    monkeypatch.setattr(schema, "TypeAdapter", adapter)

    with caplog.at_level(logging.ERROR, logger="ledfx.configuration.schema"):
        core.loop.run_until_complete(core.async_start())
    core.loop.run_until_complete(core.async_stop(4))

    [failure] = logged(caplog, "ledfx.configuration.schema", logging.ERROR)
    assert "WledPreferences" in failure.getMessage()
    assert schema._generated_schema.cache_info().currsize > 90


def test_a_model_built_on_first_use_stays_unbuilt() -> None:
    model = create_model("Deferred", __base__=PluginConfig, size=(int, Field(1)))
    assert not model.__pydantic_complete__

    generated = schema._generated_schema(model)

    assert not model.__pydantic_complete__, "built on the thread, as the loop may"
    assert generated == model.model_json_schema()
