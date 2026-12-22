"""POST /api/v2/audio/devices/refresh: look for the sound inputs again."""

import asyncio
import threading
from collections.abc import Iterator
from typing import cast
from unittest.mock import MagicMock

import pytest

from ledfx import audio_service
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioInputSource
from tests.api_v2.virtuals_client import Client
from tests.test_audio_config_change_stream import an_effect_callback
from tests.test_portaudio_restart import FakePortAudio, open_devices, portaudio
from tests.test_utilities.fake_ledfx import fake_ledfx

__all__ = ["portaudio"]  # a fixture

DEVICES = "/api/v2/audio/devices"
MIC = AudioConfig(audio_device=0, audio_device_name="ALSA: mic")

Json = dict[str, object]


@pytest.fixture
async def v2_ledfx(portaudio: FakePortAudio) -> MagicMock:
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config.audio = MIC
    return core


@pytest.fixture(autouse=True)
def closed(portaudio: FakePortAudio) -> Iterator[None]:
    yield
    portaudio.during_a_restart = None
    AudioInputSource.deactivate()


async def refresh(client: Client) -> Json:
    response = await client.post(f"{DEVICES}/refresh")
    assert response.status == 202, await response.text()
    return cast(Json, await response.json())


async def ended(client: Client, job: Json) -> Json:
    async with asyncio.timeout(5):
        while job["status"] == "running":
            await asyncio.sleep(0.01)
            response = await client.get(f"/api/v2/jobs/{job['id']}")
            job = cast(Json, await response.json())
    return job


async def names(client: Client) -> list[str]:
    status = await (await client.get(DEVICES)).json()
    return [each["name"] for each in status["inputs"]]


async def test_an_input_that_came_is_in_the_list(
    v2_client: Client, portaudio: FakePortAudio
) -> None:
    portaudio.plugged_in = ["mic", "line"]
    assert await names(v2_client) == ["mic"]
    job = await refresh(v2_client)
    assert (job["kind"], job["can_cancel"], job["result"]) == (
        "refresh-audio-devices",
        False,
        None,
    )
    assert (await ended(v2_client, job))["status"] == "succeeded"
    assert await names(v2_client) == ["mic", "line"]


async def test_the_chosen_input_is_open_again_when_the_job_ends(
    v2_client: Client, v2_ledfx: MagicMock, portaudio: FakePortAudio
) -> None:
    """Also when the system has given it another number."""
    v2_ledfx.audio_service.subscribe(an_effect_callback)
    async with asyncio.timeout(5):
        while not open_devices(portaudio):
            await asyncio.sleep(0.01)
    chosen_id = (await (await v2_client.get(DEVICES)).json())["chosen_id"]
    portaudio.plugged_in = ["line", "mic"]
    await ended(v2_client, await refresh(v2_client))
    status = await (await v2_client.get(DEVICES)).json()
    assert open_devices(portaudio) == ["mic"]
    assert status["chosen_id"] == status["active_id"] == chosen_id


async def test_another_request_gets_the_same_job_while_ledfx_looks(
    v2_client: Client, portaudio: FakePortAudio
) -> None:
    let_go = threading.Event()
    portaudio.during_a_restart = lambda: let_go.wait(timeout=10)
    first = await refresh(v2_client)
    try:
        assert (await refresh(v2_client))["id"] == first["id"]
    finally:
        let_go.set()
    assert (await ended(v2_client, first))["status"] == "succeeded"
    assert (await refresh(v2_client))["id"] != first["id"]


async def test_a_sound_system_that_hangs_ends_the_job(
    v2_client: Client, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio_service, "LOOK_LIMIT_SECONDS", 0.05)
    let_go = threading.Event()
    portaudio.during_a_restart = lambda: let_go.wait(timeout=10)
    try:
        job = await ended(v2_client, await refresh(v2_client))
    finally:
        let_go.set()
    assert job["status"] == "failed"
    assert cast(Json, job["problem"])["detail"] == (
        "The list of sound inputs is not available:"
        " this computer's sound system doesn't answer"
    )


async def test_requests_while_the_sound_system_hangs_wait_for_the_same_look(
    v2_client: Client, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio_service, "LOOK_LIMIT_SECONDS", 0.05)
    let_go = threading.Event()
    restarts: list[None] = []

    def hang() -> None:
        restarts.append(None)
        let_go.wait(timeout=10)

    portaudio.during_a_restart = hang
    try:
        for _ in range(3):
            job = await ended(v2_client, await refresh(v2_client))
            assert job["status"] == "failed"
        monkeypatch.setattr(audio_service, "LOOK_LIMIT_SECONDS", 5.0)
        last = await refresh(v2_client)
    finally:
        let_go.set()
    assert (await ended(v2_client, last))["status"] == "succeeded"
    assert len(restarts) == 1
    await ended(v2_client, await refresh(v2_client))
    assert len(restarts) == 2


@pytest.mark.parametrize("listening", [False, True])
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
async def test_a_look_that_goes_wrong_fails_at_once(
    v2_client: Client,
    v2_ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    listening: bool,
) -> None:
    if listening:
        v2_ledfx.audio_service.start_source()
    broken = MagicMock(side_effect=OSError("broken"))
    monkeypatch.setattr(AudioInputSource, "refresh_device_list", broken)
    job = await ended(v2_client, await refresh(v2_client))
    assert job["status"] == "failed"
    assert cast(Json, job["problem"])["detail"] == (
        "The list of sound inputs is not available: broken"
    )


async def test_the_job_also_waits_for_a_source_that_starts_meanwhile(
    v2_client: Client, v2_ledfx: MagicMock, portaudio: FakePortAudio
) -> None:
    """An effect starts while LedFx looks, and its stream opens before the end."""
    looking, let_go = threading.Event(), threading.Event()

    def hold() -> None:
        looking.set()
        let_go.wait(timeout=10)

    portaudio.during_a_restart = hold
    portaudio.plugged_in = ["usb", "mic"]
    job = await refresh(v2_client)
    try:
        assert await asyncio.to_thread(looking.wait, 5)
        v2_ledfx.audio_service.start_source()
    finally:
        let_go.set()
    assert (await ended(v2_client, job))["status"] == "succeeded"
    assert v2_ledfx.config.audio.audio_device == 1


async def test_a_sound_server_that_came_after_ledfx_is_found(
    v2_client: Client, portaudio: FakePortAudio
) -> None:
    portaudio.failing_starts = 1
    await ended(v2_client, await refresh(v2_client))
    portaudio.plugged_in = ["mic", "line"]
    await ended(v2_client, await refresh(v2_client))
    assert await names(v2_client) == ["mic", "line"]
