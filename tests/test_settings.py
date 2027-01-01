"""The Settings manager: changing, importing and resetting LedFx's settings."""

import asyncio
import copy
import errno
import json
import re
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION, Step
from ledfx.configuration.models import IntegrationEntry, LedFxConfig, VirtualEntry
from ledfx.configuration.store import ConfigStore
from ledfx.errors import Invalid
from ledfx.events import BaseConfigUpdateEvent, Event
from ledfx.settings import ConfigNotWritten, MigrationFailed
from tests.configuration.test_history_corpus import CORPUS
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.sentences import refused_with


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
    with pytest.raises(Invalid) as refused:
        core.settings.update(patch)

    assert refused.value.message is not None
    assert refused.value.message.values["name"] == named
    assert core.config.port == 8888
    assert stored_port(core) == 8888


def test_an_invalid_value_refuses_the_whole_update(core: MagicMock) -> None:
    with pytest.raises(ValidationError):
        core.settings.update({"port": 9999, "melbanks": {"samples": 1000}})

    assert core.config.port == 8888


def _a_room() -> dict[str, object]:
    """A config with something in each section."""
    return {
        "devices": [{"id": "lamp", "type": "fake", "config": {"name": "Lamp"}}],
        "virtuals": [{"id": "lamp", "config": {"name": "Lamp"}, "segments": []}],
        "scenes": {"party": {"name": "Party", "virtuals": {}}},
        "user_presets": {"fire": {"mine": {"name": "Mine", "config": {"speed": 1}}}},
    }


@pytest.fixture
def room(tmp_path: Path) -> MagicMock:
    """As core, with lights, a scene and a preset."""
    core = fake_ledfx()
    give_real_store(core, tmp_path).data = LedFxConfig.model_validate(_a_room())
    return core


def _values(core: MagicMock) -> dict[str, object]:
    """Every value of the config itself, by name: not a copy."""
    return {name: getattr(core.config, name) for name in LedFxConfig.model_fields}


def _changed(before: dict[str, object], core: MagicMock) -> set[str]:
    """The names whose value is another object now."""
    return {name for name, value in _values(core).items() if value is not before[name]}


# Something for each section, and for settings of their own.
EVERY_SECTION = {
    "global_brightness": 0.5,
    "audio": {"delay_ms": 20},
    "silence_scene": {"enabled": True},
    "wled_preferences": {"wled_preferred_mode": {"setting": "DDP"}},
    "melbanks": {"max_frequencies": [300, 2000, 12000]},
}


def test_a_change_does_not_copy_the_lights(
    room: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody drags the brightness: with many lights and scenes, a copy of them
    for each step keeps LedFx from drawing."""

    def copied(*_args: object) -> None:
        raise AssertionError("a light was copied")

    monkeypatch.setattr(VirtualEntry, "__deepcopy__", copied)
    before = _values(room)

    assert room.settings.update({"global_brightness": 0.5}) == {"global_brightness"}

    assert _changed(before, room) == {"global_brightness"}


def test_a_change_replaces_a_section_and_never_writes_into_it(room: MagicMock) -> None:
    """Who reads a section on another thread has all of the old one, or all of
    the new one."""
    before = _values(room)
    as_it_was = copy.deepcopy(before)

    changed = room.settings.update(EVERY_SECTION)

    assert changed >= EVERY_SECTION.keys()
    assert before == as_it_was
    assert _changed(before, room) >= EVERY_SECTION.keys()
    assert not _changed(before, room) & _a_room().keys()


@pytest.mark.parametrize(
    "refused",
    [
        {"port": "no number"},
        {"audio": {"delay_ms": "no number"}},
        {"silence_scene": {"enabled": "no answer"}},
        {"wled_preferences": {"wled_preferred_mode": {"setting": 5}}},
        {"melbanks": {"samples": 1000}},
    ],
)
def test_a_refused_change_leaves_nothing_behind(
    room: MagicMock, refused: dict[str, object]
) -> None:
    before = _values(room)
    as_it_was = copy.deepcopy(before)

    with pytest.raises((ValidationError, Invalid)):
        room.settings.update({**EVERY_SECTION, **refused})

    assert _changed(before, room) == set()
    assert before == as_it_was


def test_settings_changed_together_are_saved_together(room: MagicMock) -> None:
    room.settings.update(EVERY_SECTION)

    stored = ConfigStore.load(room.config_store.config_dir).data
    assert stored == room.config
    assert stored.global_brightness == 0.5
    assert stored.audio.delay_ms == 20
    assert stored.silence_scene.enabled
    assert stored.wled_preferences.wled_preferred_mode.setting == "DDP"
    assert stored.melbanks.max_frequencies == (300, 2000, 12000)


def test_a_listener_finds_the_new_values_in_the_config(room: MagicMock) -> None:
    before = _values(room)
    seen: list[dict[str, object]] = []

    def look(_event: Event) -> None:
        seen.append(_values(room))

    room.events.fire_event.side_effect = look

    changed = room.settings.update(EVERY_SECTION)

    (at_the_event,) = seen
    assert at_the_event == _values(room)
    # And what it kept from before is still the old one, to compare with.
    assert {name for name in before if before[name] != at_the_event[name]} == changed


def test_a_save_that_fails_changes_no_other_value_and_is_made_up_for(
    room: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx goes on with the new value, and config.json keeps the old one whole
    until a save works."""
    store = room.config_store
    assert store.save_now()
    before = _values(room)

    def full(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as disk:
        disk.setattr(ConfigStore, "_write", full)
        room.settings.update({"global_brightness": 0.5})
    assert store.not_saved is not None
    assert room.config.global_brightness == 0.5
    assert _changed(before, room) == {"global_brightness"}
    on_disk = ConfigStore.load(store.config_dir).data
    assert on_disk.global_brightness == before["global_brightness"]
    assert on_disk.virtuals == room.config.virtuals

    room.settings.update({"audio": {"delay_ms": 20}})
    assert ConfigStore.load(store.config_dir).data == room.config


def test_what_was_sent_is_not_the_stored_value(room: MagicMock) -> None:
    """Who changes what they sent, or the event that tells of it, changes nothing."""
    sent = {"user_presets": {"fire": {"mine": {"name": "Mine", "config": {"a": [1]}}}}}
    room.settings.update(sent)
    as_stored = room.config.model_dump()

    (event,) = room.events.fire_event.call_args.args
    for given in (sent, event.config):
        given["user_presets"]["fire"]["theirs"] = {"name": "Theirs", "config": {}}

    assert room.config.model_dump() == as_stored


def test_a_listener_that_fails_gets_every_old_value_back(room: MagicMock) -> None:
    room.events.fire_event.side_effect = RuntimeError("listener failed")
    before = _values(room)
    as_it_was = copy.deepcopy(before)

    with pytest.raises(RuntimeError):
        room.settings.update(EVERY_SECTION)

    assert _changed(before, room) == set()
    assert before == as_it_was


def test_a_listener_that_fails_undoes_the_update(core: MagicMock) -> None:
    core.events.fire_event.side_effect = RuntimeError("listener failed")

    with pytest.raises(RuntimeError):
        core.settings.update({"port": 9999, "audio": {"delay_ms": 20}})

    assert core.config.port == 8888
    assert core.config.audio.delay_ms == 0
    assert stored_port(core) == 8888


async def test_import_replaces_everything_and_restarts(core: MagicMock) -> None:
    core.settings.update({"global_brightness": 0.5})

    await core.settings.import_config(
        {"port": 7777, "devices": []}, take_access_settings=False
    )

    assert core.config.port == 7777
    assert core.config.global_brightness == 1.0
    assert stored_port(core) == 7777
    core.loop.call_soon_threadsafe.assert_called_once_with(core.stop, 4)


@pytest.mark.parametrize(("version", "is_on"), [(16, True), (17, False)])
async def test_an_import_from_before_lights_went_dark_is_an_update(
    core: MagicMock, version: int, is_on: bool
) -> None:
    await core.settings.import_config(
        {"schema_version": version, "flush_on_deactivate": False},
        take_access_settings=False,
    )
    assert core.config.flush_on_deactivate is is_on


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ([1], "imported_file_not_of_ledfx"),
        (None, "imported_file_not_of_ledfx"),
        ({"schema_version": 9999}, "imported_file_too_new"),
    ],
)
async def test_import_refuses_what_it_cannot_read(
    core: MagicMock, raw: object, why: str
) -> None:
    with refused_with(Invalid, why):
        await core.settings.import_config(raw, take_access_settings=False)

    core.loop.call_soon_threadsafe.assert_not_called()


# What LedFx wrote when nobody had set anything up yet: all its settings, at their
# defaults (CORE_CONFIG_SCHEMA in ledfx/config.py of the release).
FRESH_0_10_7: dict[str, object] = {
    "crossfade": 1.0,
    "custom_presets": {},
    "default_presets": {},
    "dev_mode": False,
    "devices": [],
    "fade": 1.0,
    "host": "0.0.0.0",
    "integrations": [],
    "port": 8888,
    "scenes": {},
    "virtuals": [],
}
# As the page of that release exported it: without ledfx_presets.
FRESH_2_0_58: dict[str, object] = {
    "audio": {},
    "configuration_version": "2.0.0",
    "dev_mode": False,
    "devices": [],
    "global_transitions": True,
    "host": "0.0.0.0",
    "integrations": [],
    "melbanks": {},
    "port": 8888,
    "port_s": 8443,
    "scan_on_startup": False,
    "scenes": {},
    "user_colors": {},
    "user_gradients": {},
    "user_presets": {},
    "virtuals": [],
    "visualisation_fps": 30,
    "visualisation_maxlen": 50,
    "wled_preferences": {},
}


def with_ids_numbered(store: ConfigStore) -> dict[str, object]:
    """What people set up. The migration gives everything a new id each time, so
    here an id is the place where it comes first."""
    numbers: dict[str, str] = {}

    def number(found: re.Match[str]) -> str:
        return numbers.setdefault(found[0], f'"{found[1]}_{len(numbers)}"')

    text = re.sub(r'"([a-z]{2,4})_[0-9a-z]{10}"', number, store.serialise())
    config = json.loads(text)
    sections = ("hubs", "devices", "virtuals", "scenes", "playlists", "integrations")
    return {name: config[name] for name in (*sections, "user_presets", "audio")}


@pytest.mark.parametrize("source", CORPUS, ids=lambda source: Path(source).name)
async def test_a_config_of_every_old_version_can_be_imported(
    core: MagicMock, tmp_path: Path, source: str
) -> None:
    """With all that LedFx reads of it when it is its own config.json."""
    text = Path(source).read_text("utf-8")
    (tmp_path / "as-its-own").mkdir()
    (tmp_path / "as-its-own" / "config.json").write_text(text, "utf-8")
    own = ConfigStore.load(str(tmp_path / "as-its-own"))

    await core.settings.import_config(json.loads(text), take_access_settings=False)

    assert core.config.virtuals
    assert with_ids_numbered(core.config_store) == with_ids_numbered(own)
    core.loop.call_soon_threadsafe.assert_called_once_with(core.stop, 4)


@pytest.mark.parametrize(
    "file",
    [
        FRESH_0_10_7,
        FRESH_2_0_58,
        {"schema_version": 1},
        {"devices": [], "virtuals": []},
        # What a later version, an extension or a person added doesn't matter.
        {**FRESH_2_0_58, "later": 1, "comment": "my flat"},
    ],
    ids=["0.10.7", "2.0.58", "only a version", "shortened by hand", "with more"],
)
async def test_a_config_with_little_in_it_can_be_imported(
    core: MagicMock, file: dict[str, object]
) -> None:
    core.settings.update({"global_brightness": 0.5})

    await core.settings.import_config(dict(file), take_access_settings=False)

    assert core.config.global_brightness == 1.0


def stored_id(core: MagicMock) -> str:
    """The id in config.json, as a restart would read it."""
    return ConfigStore.load(core.config_store.config_dir).data.instance_id


async def test_a_reset_ledfx_is_still_the_same_one(core: MagicMock) -> None:
    core.config.instance_id = "this-one"

    await core.settings.reset()

    assert stored_id(core) == "this-one"


@pytest.mark.parametrize(
    ("in_the_file", "id_after"),
    [
        ({"instance_id": "the-old-computer"}, "the-old-computer"),
        # Such as the example of the guide, which many people load.
        ({}, "this-one"),
        ({"instance_id": ""}, "this-one"),
    ],
)
async def test_an_import_takes_the_id_of_the_file(
    core: MagicMock, in_the_file: dict[str, object], id_after: str
) -> None:
    core.config.instance_id = "this-one"

    await core.settings.import_config(
        {**FRESH_2_0_58, **in_the_file}, take_access_settings=False
    )

    assert stored_id(core) == id_after


async def test_a_fresh_export_can_be_imported(core: MagicMock) -> None:
    await core.settings.reset()
    file = core.settings.export(include_secrets=False)

    await core.settings.import_config(file, take_access_settings=False)


@pytest.mark.parametrize(
    ("file", "method"),
    [
        (FRESH_2_0_58, "beatnn"),
        ({"schema_version": 19}, "beatnn"),  # of 3.0.0rc1
        ({"schema_version": CURRENT_SCHEMA_VERSION}, "default"),
    ],
)
async def test_an_import_of_an_older_config_switches_to_beatnn(
    core: MagicMock, file: dict[str, object], method: str
) -> None:
    audio = {"audio_device": 1, "tempo_method": "default"}
    await core.settings.import_config(
        {**file, "audio": audio}, take_access_settings=False
    )
    assert core.config.audio.tempo_method == method


async def test_a_reset_brings_beatnn_back(core: MagicMock) -> None:
    core.settings.update({"audio": {"tempo_method": "default"}})
    await core.settings.reset()
    assert core.config.audio.tempo_method == "beatnn"


OTHER_FILES: dict[str, dict[str, object]] = {
    "nothing": {},
    "one unknown name": {"zz": 1},
    "a server's settings": {"host": "0.0.0.0", "port": 8888},
    "a versioned file": {"schema_version": 1, "name": "Kitchen"},
    "a list of devices": {"devices": [], "homes": [], "rooms": [], "user": "me"},
    "npm": {"name": "x", "version": "1.0.0", "scripts": {}, "dependencies": {}},
    "WLED": {"rev": [1, 0], "vid": 2410270, "id": {"name": "WLED"}, "hw": {}},
    # An answer of LedFx 0.10's API. LedFx would read none of it.
    "a config in another object": {"config": FRESH_0_10_7},
}


@pytest.mark.parametrize("file", OTHER_FILES.values(), ids=OTHER_FILES)
async def test_an_import_of_another_file_changes_nothing(
    core: MagicMock, file: dict[str, object]
) -> None:
    core.settings.update({"port": 9999})
    folder = Path(core.config_store.config_dir)
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    with pytest.raises(Invalid) as refused:
        await core.settings.import_config(dict(file), take_access_settings=False)

    assert refused.value.message is not None
    assert refused.value.message.key == "imported_file_not_of_ledfx"
    assert core.config.port == 9999
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before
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


async def test_lights_go_dark_when_they_stop_after_a_reset(core: MagicMock) -> None:
    core.settings.update({"flush_on_deactivate": False})
    await core.settings.reset()
    assert ConfigStore.load(core.config_store.config_dir).data.flush_on_deactivate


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
                {"port": 7777, "devices": []}, take_access_settings=False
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

    await core.settings.import_config(
        {"port": 7777, "devices": []}, take_access_settings=False
    )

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
