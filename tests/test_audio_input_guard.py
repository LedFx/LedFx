"""No test may use an audio device of this machine: LedFx hears fake inputs."""

import ast
import importlib
import inspect
import os
import sys
import threading
import time
from collections.abc import Callable
from importlib.machinery import PathFinder
from pathlib import Path

import numpy as np
import pytest
import requests
from numpy.typing import NDArray

from ledfx import audio_devices
from ledfx.effects import audio
from tests.test_definitions.audio_configs import get_ledfx_audio_configs
from tests.test_utilities import fake_sounddevice
from tests.test_utilities.audio_input_guard import (
    NO_PIPEWIRE,
    WITHOUT_THE_FAKE,
    StartsPortAudio,
    add_no_loopback,
)
from tests.test_utilities.consts import SERVER_PATH
from tests.test_utilities.refusals import Refusals
from tests.test_utilities.running_ledfx import RunningLedFx, start_ledfx

# LedFx prefers the loopback of the default output to the default input.
DEFAULT_INPUT = "LedFx tests: Speakers [Loopback]"
FAKE_INPUTS = {
    1: "LedFx tests: Microphone",
    2: "LedFx tests: Line in",
    3: "LedFx tests: Headset",
    4: DEFAULT_INPUT,
}


def test_the_real_sounddevice_is_refused(
    refusals: Refusals, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(sys.modules, "sounddevice")
    with pytest.raises(StartsPortAudio):
        importlib.import_module("sounddevice")
    (refusal,) = refusals.take()
    assert refusal.startswith("starting PortAudio")
    assert Path(__file__).name in refusal  # it says who asked


def test_ledfx_adds_no_input_to_a_mac() -> None:
    assert audio.add_loopback is add_no_loopback


def test_ledfx_lists_the_fake_inputs_and_no_other() -> None:
    assert audio_devices.input_devices() == FAKE_INPUTS
    assert audio_devices.default_device_index() == 4


def test_the_live_ledfx_lists_the_fake_inputs_and_no_other() -> None:
    reply = requests.get(f"http://{SERVER_PATH}/api/audio/devices", timeout=10)
    assert reply.json()["devices"] == {
        str(index): name for index, name in FAKE_INPUTS.items()
    }


def test_the_api_tests_select_each_fake_input() -> None:
    """They make their cases from the live LedFx's devices, so a missing device
    is a missing case, which nothing reports."""
    cases = get_ledfx_audio_configs()
    for index in FAKE_INPUTS:
        assert f"audio_audio_device_{index}_set" in cases


def test_the_fake_input_gives_blocks_of_silence_until_it_stops() -> None:
    blocks: list[NDArray[np.float32]] = []
    second_block = threading.Event()

    def hear(
        block: NDArray[np.float32],
        frames: int,
        time_info: None,
        status: fake_sounddevice.CallbackFlags,
    ) -> None:
        assert frames == len(block)
        assert not status
        blocks.append(block)
        if len(blocks) == 2:
            second_block.set()

    stream = fake_sounddevice.InputStream(
        samplerate=48000,
        blocksize=800,
        device=0,
        channels=1,
        dtype=np.float32,
        latency="low",
        callback=hear,
    )
    stream.start()
    assert second_block.wait(timeout=5)
    stream.stop()
    heard = len(blocks)
    time.sleep(0.1)

    assert len(blocks) == heard
    assert blocks[0].shape == (800, 1)
    assert not blocks[0].any()


def _real_sounddevice() -> ast.Module:
    """The real module's code, read and not run: running it starts PortAudio."""
    spec = PathFinder.find_spec("sounddevice")
    assert spec is not None
    assert spec.origin is not None
    return ast.parse(Path(spec.origin).read_text(encoding="utf-8"))


def _definitions(body: list[ast.stmt]) -> dict[str, ast.FunctionDef | ast.ClassDef]:
    return {
        node.name: node
        for node in body
        if isinstance(node, ast.FunctionDef | ast.ClassDef)
    }


def test_the_fake_has_only_what_the_real_sounddevice_has() -> None:
    """A name or a setting that sounddevice drops must fail here, as no test
    calls the real one."""
    real = _definitions(_real_sounddevice().body)
    for name in (
        "PortAudioError",
        "CallbackFlags",
        "default",
        "query_hostapis",
        "query_devices",
        "_initialize",
        "_terminate",
    ):
        assert name in real

    flags = real["CallbackFlags"]
    assert isinstance(flags, ast.ClassDef)
    assert "input_overflow" in _definitions(flags.body)

    stream = real["InputStream"]
    assert isinstance(stream, ast.ClassDef)
    init = _definitions(stream.body)["__init__"]
    assert isinstance(init, ast.FunctionDef)
    settings = {argument.arg for argument in init.args.args}
    assert inspect.signature(fake_sounddevice.InputStream).parameters.keys() <= settings


def show_an_audio_effect(ledfx: RunningLedFx) -> None:
    api = f"http://127.0.0.1:{ledfx.port}/api"
    device = {"type": "dummy", "config": {"name": "dummy", "pixel_count": 8}}
    requests.post(f"{api}/devices", json=device, timeout=10).raise_for_status()
    [virtual_id] = requests.get(f"{api}/virtuals", timeout=10).json()["virtuals"]
    shown = requests.post(
        f"{api}/virtuals/{virtual_id}/effects", json={"type": "energy"}, timeout=10
    )
    assert shown.json()["status"] == "success", shown.text


def opened_input(ledfx: RunningLedFx) -> str | None:
    url = f"http://127.0.0.1:{ledfx.port}/api/v2/audio/devices"
    audio_inputs = requests.get(url, timeout=10).json()
    names = {
        each["id"]: f"{each['host_api']}: {each['name']}"
        for each in audio_inputs["items"]
    }
    return names.get(audio_inputs["active_id"])


def wait_until(ledfx: RunningLedFx, it_happened: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 15
    while not it_happened():
        assert time.monotonic() < deadline, ledfx.log()[-3000:]
        time.sleep(0.1)


@pytest.mark.timeout(120)
def test_an_audio_effect_in_the_live_ledfx_hears_the_fake_input(
    tmp_path: Path,
) -> None:
    ledfx = start_ledfx(tmp_path)
    try:
        show_an_audio_effect(ledfx)
        wait_until(ledfx, lambda: opened_input(ledfx) == DEFAULT_INPUT)
    finally:
        ledfx.kill()


@pytest.mark.skipif(sys.platform != "linux", reason="PipeWire is Linux's")
@pytest.mark.timeout(120)
def test_the_live_ledfx_looks_for_pipewire_and_finds_none(tmp_path: Path) -> None:
    ledfx = start_ledfx(tmp_path, log_level="-vv")
    socket = os.path.join(NO_PIPEWIRE, "pipewire-0")
    try:
        wait_until(ledfx, lambda: socket in ledfx.log())
    finally:
        ledfx.kill()


@pytest.mark.timeout(120)
def test_the_live_ledfx_is_refused_too(
    refusals: Refusals, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WITHOUT_THE_FAKE, "1")
    with refusals.expected("starting PortAudio"):
        ledfx = start_ledfx(tmp_path)
        try:
            show_an_audio_effect(ledfx)  # tries again to start it
        finally:
            ledfx.kill()
