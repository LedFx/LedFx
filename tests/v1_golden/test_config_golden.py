"""v1 goldens for /api/config: read, update, import and reset.

Recorded before the endpoint's logic moved into the Settings manager; every
later change must keep these bytes, except where a commit re-records a golden
on purpose and says so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

The store is a real one, on disk. Each golden ends with the exit codes LedFx
was stopped with (4 restarts it).
"""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration import migrations
from ledfx.effects.audio import AudioInputSource
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

CONFIG = "/api/config"
INPUT_DEVICES = {0: "ALSA: mic", 5: "ALSA: monitor"}


def stored(*keys: str) -> list[Step]:
    """One GET per key: an answer with several has them in no fixed order."""
    return [("GET", CONFIG, [key]) for key in keys]


SCENARIOS: dict[str, list[Step]] = {
    "read": [
        ("GET", CONFIG, "port"),
        *stored("port", "audio", "melbanks", "silence_scene", "wled_preferences"),
        *stored("hosts", "configuration_version", "devices", "scenes"),
        ("GET", CONFIG, ["port", 5]),
        ("GET", CONFIG, Raw("{not json")),
    ],
    # Only a setting that needs it restarts LedFx, and only when it changed.
    "update": [
        ("PUT", CONFIG, {}),
        ("PUT", CONFIG, {"global_brightness": 0.5, "scan_on_startup": True}),
        ("PUT", CONFIG, {"port": 8888}),
        ("PUT", CONFIG, {"port": 9999, "global_brightness": "0.25"}),
        *stored("global_brightness", "scan_on_startup", "port"),
        ("PUT", CONFIG, {"user_presets": {"bars": {"x": {"name": "X", "config": {}}}}}),
        *stored("user_presets"),
        (
            "PUT",
            CONFIG,
            {"melbank_collection": [{"id": i, "config": {}} for i in ("m", "n", "o")]},
        ),
        *stored("melbank_collection"),
    ],
    "update_sections": [
        ("PUT", CONFIG, {"audio": {"min_volume": 0.4, "delay_ms": 20}}),
        *stored("audio"),
        ("PUT", CONFIG, {"audio": {"audio_device": 5}}),
        *stored("audio"),
        # An index no device has: stored without a name.
        ("PUT", CONFIG, {"audio": {"audio_device": 77}}),
        *stored("audio"),
        ("PUT", CONFIG, {"audio": {"audio_device": None}}),
        *stored("audio"),
        ("PUT", CONFIG, {"melbanks": {"samples": 30}}),
        *stored("melbanks"),
        ("PUT", CONFIG, {"silence_scene": {"timeout_seconds": 9}}),
        *stored("silence_scene"),
        (
            "PUT",
            CONFIG,
            {"wled_preferences": {"wled_preferred_mode": {"setting": "DDP"}}},
        ),
        *stored("wled_preferences"),
        ("PUT", CONFIG, {"audio": {}, "melbanks": {}, "silence_scene": {}}),
    ],
    # One bad value or key refuses the whole update.
    "update_refused": [
        ("PUT", CONFIG, {"global_brightness": 5, "scan_on_startup": True}),
        ("PUT", CONFIG, {"port": "http"}),
        ("PUT", CONFIG, {"bogus": 1, "scan_on_startup": True}),
        ("PUT", CONFIG, {"devices": []}),
        ("PUT", CONFIG, {"audio": {"sample_rate": 30}}),
        ("PUT", CONFIG, {"audio": 5}),
        ("PUT", CONFIG, {"audio": {"min_volume": 7}}),
        ("PUT", CONFIG, {"melbanks": {"bogus": 1}}),
        ("PUT", CONFIG, {"melbanks": {"samples": 1000}}),
        ("PUT", CONFIG, {"silence_scene": {"bogus": 1}}),
        ("PUT", CONFIG, {"silence_scene": None}),
        ("PUT", CONFIG, {"wled_preferences": {"bogus": {}}}),
        ("PUT", CONFIG, {"wled_preferences": {"wled_preferred_mode": 5}}),
        ("PUT", CONFIG, [1]),
        ("PUT", CONFIG, Raw("{not json")),
        *stored("scan_on_startup", "global_brightness", "audio", "melbanks"),
    ],
    "import": [
        (
            "POST",
            CONFIG,
            {
                "schema_version": 5,
                "hosts": ["10.0.0.9"],
                "port": 7777,
                "user_colors": {"mine": "#ff0000"},
            },
        ),
        *stored("port", "user_colors"),
        # A bad value takes its default; the rest is imported.
        ("POST", CONFIG, {"port": 6666, "visualisation_fps": 999, "bogus": 1}),
        *stored("port", "user_colors", "visualisation_fps"),
        ("POST", CONFIG, {}),
        *stored("port"),
    ],
    "import_refused": [
        ("POST", CONFIG, {"schema_version": 9999, "port": 1}),
        ("POST", CONFIG, [1, 2]),
        ("POST", CONFIG, Raw("null")),
        ("POST", CONFIG, Raw("{not json")),
        *stored("port"),
    ],
    "reset": [
        ("PUT", CONFIG, {"global_brightness": 0.5}),
        ("DELETE", CONFIG, None),
        *stored("global_brightness", "port"),
    ],
}


@pytest.fixture
def ledfx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """A fake core over a real store on disk, and two audio input devices."""
    monkeypatch.setattr(AudioInputSource, "input_devices", lambda: INPUT_DEVICES)
    monkeypatch.setattr(
        AudioInputSource, "valid_device_indexes", lambda: tuple(INPUT_DEVICES)
    )
    monkeypatch.setattr(AudioInputSource, "default_device_index", lambda: 0)
    monkeypatch.setattr(AudioInputSource, "query_devices", lambda: ())
    monkeypatch.setattr(AudioInputSource, "query_hostapis", lambda: ())
    core = fake_ledfx()
    core.hosts = ["10.0.0.2"]
    give_real_store(core, tmp_path)
    return core


def stop_codes(ledfx: MagicMock) -> list[object]:
    """The exit codes the endpoint asked LedFx to stop with."""
    calls = ledfx.loop.call_soon_threadsafe.call_args_list
    assert all(call.args[0] is ledfx.stop for call in calls)
    return [call.args[1] for call in calls]


async def check_scenario(ledfx: MagicMock, name: str, steps: list[Step]) -> None:
    records = await replay(build_app(ledfx, (ConfigEndpoint,)), steps)
    check("config", name, [*records, {"stop_codes": stop_codes(ledfx)}])


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_config_is_unchanged(name: str, ledfx: MagicMock) -> None:
    await check_scenario(ledfx, name, SCENARIOS[name])


def enter_safe_mode(ledfx: MagicMock, _patch: pytest.MonkeyPatch) -> None:
    ledfx.config_store.error = "config.json is not valid JSON"


def fail_the_backup(ledfx: MagicMock, patch: pytest.MonkeyPatch) -> None:
    def no_backup(_reason: str) -> None:
        return None

    patch.setattr(ledfx.config_store, "backup", no_backup)


def fail_the_write(ledfx: MagicMock, patch: pytest.MonkeyPatch) -> None:
    def disk_full(_seq: int, _text: str) -> None:
        raise OSError("disk full")

    patch.setattr(ledfx.config_store, "_write", disk_full)


def fail_the_migration(_ledfx: MagicMock, patch: pytest.MonkeyPatch) -> None:
    def broken(_raw: dict[str, object]) -> dict[str, object]:
        raise ValueError("no such version")

    # Wherever the import looks it up.
    patch.setattr(migrations, "MIGRATIONS", [migrations.Step(9999, broken)])


def fail_a_listener(ledfx: MagicMock, _patch: pytest.MonkeyPatch) -> None:
    ledfx.events.fire_event.side_effect = RuntimeError("listener failed")


CHANGES: list[Step] = [
    ("PUT", CONFIG, {"global_brightness": 0.5}),
    *stored("global_brightness"),
    ("POST", CONFIG, {"port": 7777}),
    ("DELETE", CONFIG, None),
    *stored("port", "global_brightness"),
]
FAULTS: dict[str, Callable[[MagicMock, pytest.MonkeyPatch], None]] = {
    "safe_mode": enter_safe_mode,
    "backup_failed": fail_the_backup,
    "write_failed": fail_the_write,
    "migration_failed": fail_the_migration,
    "listener_failed": fail_a_listener,
}


@pytest.mark.parametrize("name", sorted(FAULTS))
async def test_v1_config_is_unchanged_when_something_fails(
    name: str, ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    FAULTS[name](ledfx, monkeypatch)
    await check_scenario(ledfx, name, CHANGES)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("config") == set(SCENARIOS) | set(FAULTS)
