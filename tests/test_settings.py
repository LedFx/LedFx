"""The Settings manager: changing, importing and resetting LedFx's settings."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.configuration.migrations import Step
from ledfx.configuration.models import IntegrationEntry, LedFxConfig
from ledfx.configuration.store import ConfigStore
from ledfx.errors import Invalid
from ledfx.events import BaseConfigUpdateEvent
from ledfx.settings import ConfigNotWritten, MigrationFailed
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store


@pytest.fixture
def core(tmp_path: Path) -> MagicMock:
    """A fake core over a real store on disk."""
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    return core


def stored_port(core: MagicMock) -> int:
    """The port in config.json, as a restart would read it."""
    return ConfigStore.load(core.config_store.config_dir).data.port


def test_update_names_what_changed_and_saves_it(core: MagicMock) -> None:
    changed = core.settings.update({"port": 9999, "scan_on_startup": False})

    assert changed == {"port"}  # scan_on_startup was off already
    assert stored_port(core) == 9999


def test_update_keeps_the_rest_of_a_section(core: MagicMock) -> None:
    core.settings.update({"audio": {"delay_ms": 20}})
    core.settings.update({"audio": {"min_volume": 0.4}})

    assert core.config.audio.delay_ms == 20
    assert core.config.audio.min_volume == 0.4


def test_update_does_not_change_the_mapping_it_is_given(core: MagicMock) -> None:
    patch = {"audio": {"delay_ms": 20}, "port": 9999}

    core.settings.update(patch)

    assert patch == {"audio": {"delay_ms": 20}, "port": 9999}


def test_update_tells_the_listeners(core: MagicMock) -> None:
    core.settings.update({"global_brightness": 0.5, "silence_scene": {}})

    (event,) = core.events.fire_event.call_args.args
    assert isinstance(event, BaseConfigUpdateEvent)
    assert event.config == {"global_brightness": 0.5}


@pytest.mark.parametrize(
    ("patch", "named"),
    [
        ({"port": 9999, "bogus": 1}, "bogus"),
        ({"port": 9999, "devices": []}, "devices"),
        ({"port": 9999, "audio": {"sample_rate": 1}}, "sample_rate"),
        ({"port": 9999, "audio": 5}, "audio"),
    ],
)
def test_a_setting_that_cannot_be_changed_refuses_the_whole_update(
    core: MagicMock, patch: dict[str, object], named: str
) -> None:
    with pytest.raises(Invalid, match=named):
        core.settings.update(patch)

    assert core.config.port == 8888
    assert stored_port(core) == 8888


def test_an_invalid_value_refuses_the_whole_update(core: MagicMock) -> None:
    with pytest.raises(ValidationError):
        core.settings.update({"port": 9999, "melbanks": {"samples": 1000}})

    assert core.config.port == 8888


def test_a_listener_that_fails_undoes_the_update(core: MagicMock) -> None:
    core.events.fire_event.side_effect = RuntimeError("listener failed")

    with pytest.raises(RuntimeError):
        core.settings.update({"port": 9999, "audio": {"delay_ms": 20}})

    assert core.config.port == 8888
    assert core.config.audio.delay_ms == 0
    assert stored_port(core) == 8888


async def test_import_replaces_everything_and_restarts(core: MagicMock) -> None:
    core.settings.update({"global_brightness": 0.5})

    await core.settings.import_config({"port": 7777}, take_access_settings=False)

    assert core.config.port == 7777
    assert core.config.global_brightness == 1.0
    assert stored_port(core) == 7777
    core.loop.call_soon_threadsafe.assert_called_once_with(core.stop, 4)


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ([1], "not a LedFx config"),
        (None, "not a LedFx config"),
        ({"schema_version": 9999}, "newer version"),
    ],
)
async def test_import_refuses_what_it_cannot_read(
    core: MagicMock, raw: object, why: str
) -> None:
    with pytest.raises(Invalid, match=why):
        await core.settings.import_config(raw, take_access_settings=False)

    core.loop.call_soon_threadsafe.assert_not_called()


@pytest.mark.parametrize("take_access_settings", [True, False])
async def test_an_import_puts_no_secret_back_beside_the_files_access_settings(
    core: MagicMock, take_access_settings: bool
) -> None:
    """A website the file lets in could read it."""
    mqtt = {"name": "M", "ip_address": "10.0.0.2", "port": 1883}
    entry = {"id": "m", "type": "mqtt", "config": {**mqtt, "password": "hunter2"}}
    core.config.integrations = LedFxConfig.model_validate(
        {"integrations": [entry]}
    ).integrations
    file = core.settings.export(include_secrets=False)

    imported = await core.settings.import_config(
        {**file, "allowed_origins": ["https://elsewhere.example"]},
        take_access_settings=take_access_settings,
    )

    if take_access_settings:
        assert core.config.allowed_origins == ["https://elsewhere.example"]
        assert "hunter2" not in core.config_store.serialise()
        assert [secrets.id for secrets in imported.secrets_to_enter] == ["m"]
    else:
        assert core.config.allowed_origins == []
        assert "hunter2" in core.config_store.serialise()
        assert imported.secrets_to_enter == []


async def test_a_failed_migration_does_not_quote_the_file(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An error of a migration can hold a value of the file: a password, say."""

    def broken(raw: dict[str, object]) -> dict[str, object]:
        raise ValueError(f"can't read {raw['integrations']}")

    monkeypatch.setattr("ledfx.configuration.migrations.MIGRATIONS", [Step(99, broken)])

    with pytest.raises(MigrationFailed) as failed:
        await core.settings.import_config(
            {"integrations": "hunter2"}, take_access_settings=False
        )

    assert "hunter2" not in failed.value.detail
    assert "hunter2" not in caplog.text
    core.loop.call_soon_threadsafe.assert_not_called()


async def test_reset_brings_the_defaults_back_and_restarts(core: MagicMock) -> None:
    core.settings.update({"port": 9999})

    await core.settings.reset()

    assert core.config.port == 8888
    assert stored_port(core) == 8888
    core.loop.call_soon_threadsafe.assert_called_once_with(core.stop, 4)


@pytest.mark.parametrize("broken", ["backup", "_write"])
@pytest.mark.parametrize("action", ["import", "reset"])
async def test_nothing_changes_when_the_disk_refuses(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, broken: str, action: str
) -> None:
    core.settings.update({"port": 9999})

    def refuse(*_args: object) -> None:
        if broken == "_write":
            raise OSError("disk full")

    monkeypatch.setattr(core.config_store, broken, refuse)

    with pytest.raises(ConfigNotWritten):
        if action == "import":
            await core.settings.import_config(
                {"port": 7777}, take_access_settings=False
            )
        else:
            await core.settings.reset()

    assert core.config.port == 9999
    assert stored_port(core) == 9999
    core.loop.call_soon_threadsafe.assert_not_called()


async def test_an_import_keeps_an_access_setting_changed_during_the_backup(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.settings.update({"port": 9999})
    loop = asyncio.get_running_loop()
    changed = threading.Event()
    copy_config = core.config_store.backup

    def change_a_setting() -> None:
        core.settings.update({"allowed_hosts": ["new.example"]})
        changed.set()

    def slow_backup(reason: str) -> str | None:
        loop.call_soon_threadsafe(change_a_setting)
        assert changed.wait(timeout=5), "the loop waited for the backup"
        return copy_config(reason)

    monkeypatch.setattr(core.config_store, "backup", slow_backup)

    await core.settings.import_config({"port": 7777}, take_access_settings=False)

    assert core.config.port == 7777
    assert core.config.allowed_hosts == ["new.example"]


async def test_an_import_keeps_a_password_changed_during_the_backup(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def mqtt_with(password: str) -> list[IntegrationEntry]:
        settings = {"name": "M", "ip_address": "10.0.0.2", "port": 1883}
        entry = {
            "id": "m",
            "type": "mqtt",
            "config": {**settings, "password": password},
        }
        return LedFxConfig.model_validate({"integrations": [entry]}).integrations

    core.config.integrations = mqtt_with("before")
    core.settings.update({"port": 9999})
    export = core.settings.export(include_secrets=False)
    loop = asyncio.get_running_loop()
    changed = threading.Event()
    copy_config = core.config_store.backup

    def change_the_password() -> None:
        core.config.integrations = mqtt_with("after")
        changed.set()

    def slow_backup(reason: str) -> str | None:
        loop.call_soon_threadsafe(change_the_password)
        assert changed.wait(timeout=5), "the loop waited for the backup"
        return copy_config(reason)

    monkeypatch.setattr(core.config_store, "backup", slow_backup)

    await core.settings.import_config(export, take_access_settings=False)

    assert '"after"' in core.config_store.serialise()


async def test_reset_copies_the_config_off_the_loop(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.settings.update({"port": 9999})
    copied_on: list[threading.Thread] = []
    copy_config = core.config_store.backup

    def backup(reason: str) -> str | None:
        copied_on.append(threading.current_thread())
        return copy_config(reason)

    monkeypatch.setattr(core.config_store, "backup", backup)

    await core.settings.reset()

    assert len(copied_on) == 1
    assert copied_on[0] is not threading.current_thread()
