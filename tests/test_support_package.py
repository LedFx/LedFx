"""Nothing private gets into a support package: people post it for everybody to read."""

import io
import json
import logging
import re
import subprocess
import sys
import urllib.parse
import zipfile
from collections.abc import Iterator
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

from ledfx import __main__ as cli
from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import LedFxConfig
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.integrations import Integration
from ledfx.log_formatter import FileLogFormatter
from ledfx.support_package import (
    Facts,
    SupportPackage,
    build,
    made_of,
    write_support_package,
)
from ledfx.support_package.cleaning import Cleaner
from ledfx.support_package.own_texts import OwnTexts
from ledfx.support_package.private_values import PrivateValues, forms_of
from tests.test_utilities.private_home import MARK, PrivateHome, numbers_in

NOW = "2026-12-29 10:00:00.123"


@pytest.fixture(scope="module", autouse=True)
def _plugins() -> None:
    load_plugin_registries()


@pytest.fixture(scope="module")
def own() -> OwnTexts:
    return OwnTexts()


def line(message: str, module: str = "ledfx.devices", level: str = "INFO") -> str:
    return f"{NOW} {module:<30} {level:<8} {message}"


def write_home(home: Path, config: object, *log: str) -> None:
    (home / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (home / "ledfx.log").write_text("\n".join([*log, ""]), encoding="utf-8")


def text_of(package: SupportPackage, name: str) -> str:
    return next(file.text for file in package.files if file.name == name)


def everything_in(package: SupportPackage) -> str:
    return "\n".join(file.text for file in package.files)


def config(**sections: object) -> dict[str, object]:
    return {"schema_version": CURRENT_SCHEMA_VERSION, **sections}


def light(name: str, id: str = "vrt_0123456789", **more: object) -> dict[str, object]:
    return {"id": id, "config": {"name": name}, "segments": [], **more}


def cleaner(private: PrivateValues, own: OwnTexts, *texts: str) -> Cleaner:
    return Cleaner(private, own, texts)


def as_it_is(_cleaner: Cleaner, text: str) -> str:
    """In place of a method of Cleaner: a leak."""
    return text


def nothing_found(_cleaner: Cleaner, text: str) -> tuple[str, int]:
    return text, 0


# ---- every setting there is ----


@pytest.fixture(scope="module")
def full_home() -> PrivateHome:
    return PrivateHome()


def test_the_made_up_home_has_every_kind_of_setting(full_home: PrivateHome) -> None:
    """Or the tests below would find nothing because nothing is there."""
    places = full_home.texts.keys()
    for expected in (
        ".instance_id",
        "devices.nanoleaf.auth_token",
        "integrations.mqtt.password",
        "integrations.mqtt.topic",
        "user_presets.texter2d.config.text",
        ".hubs[].login.username",
        ".scenes.value.name",
        ".song_moments[].title",
        ".venues.value.name",
        ".sendspin_servers.value.server_url",
        ".audio.audio_device_name",
    ):
        assert expected in places
    assert {"auth_token", "password", "token", "clientkey"} <= full_home.secrets
    assert len(places) > 300


def test_no_text_of_any_setting_is_in_it(
    full_home: PrivateHome, tmp_path: Path
) -> None:
    """In the settings, and in a log that has each of them in every way to write it."""
    log = [
        line(form.replace("\n", " "), module, "ERROR")
        for text in full_home.texts.values()
        for form in sorted(forms_of(text) | {text.upper(), text.lower()})
        for module in ("ledfx.devices", "aiohttp.client")
    ]
    write_home(tmp_path, full_home.config, *log)

    package = build(str(tmp_path), Facts(config=full_home.config))

    said = everything_in(package).casefold()
    left = {
        place: form
        for place, text in full_home.texts.items()
        for form in forms_of(text)
        if form.casefold() in said
    }
    assert not left
    # Also no part of one: the number at its end, or a name in it.
    assert not re.search(r"zo\w{1,8}s|qx\d+q", said)
    assert text_of(package, "ledfx.log").count("ledfx.devices") > 300


def test_a_number_that_says_where_or_who_somebody_is_would_be_noticed() -> None:
    """Numbers are shown. A setting with one of these names needs a look first: mark it
    as Secret, or leave it out in ledfx.support_package.settings."""
    models = [LedFxConfig]
    for registry in (Device, Effect, Integration):
        models += [plugin.config_model() for plugin in registry.registry().values()]
    telling = re.compile(
        r"(?i)(^|_)(lat|latitude|lon|lng|longitude|phone|zip|postcode|pin|code|birthday"
        r"|serial|account|user_id)($|_)"
    )
    found = {
        name for model in models for name in numbers_in(model) if telling.search(name)
    }
    assert found == {"gpio_pin"}  # of the computer's plug


def test_the_last_check_finds_what_the_rest_lets_through(
    full_home: PrivateHome,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    write_home(tmp_path, full_home.config, line(full_home.texts[".scenes.value.name"]))
    monkeypatch.setattr(Cleaner, "value", as_it_is)
    monkeypatch.setattr(Cleaner, "name", as_it_is)

    package = build(str(tmp_path))

    assert MARK not in everything_in(package)
    assert "which only the last check found" in text_of(package, "read-me.txt")
    assert "The last check of a support package found" in caplog.text
    assert MARK not in caplog.text


def test_without_the_last_check_such_a_leak_is_seen(
    full_home: PrivateHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tests here look at the right texts: a planted leak is one for them."""
    write_home(tmp_path, full_home.config, line(full_home.texts[".scenes.value.name"]))
    monkeypatch.setattr(Cleaner, "value", as_it_is)
    monkeypatch.setattr(Cleaner, "still_private", nothing_found)
    assert MARK in text_of(build(str(tmp_path)), "ledfx.log")


def test_a_free_text_is_left_out_also_when_ledfx_has_such_a_word(
    tmp_path: Path,
) -> None:
    """A user name "mqtt" is a user name."""
    broker = {
        "id": "int_0123456789",
        "type": "mqtt",
        "config": {"name": "Broker", "username": "mqtt", "topic": "server"},
    }
    text = {"type": "texter2d", "config": {"text": "red", "text_color": "red"}}
    write_home(
        tmp_path, config(integrations=[broker], virtuals=[light("Hall", effect=text)])
    )
    settings = json.loads(text_of(build(str(tmp_path)), "settings.json"))
    stored = settings["integrations"][0]["config"]
    assert (stored["username"], stored["topic"]) == ("[...]", "[...]")
    assert settings["virtuals"][0]["effect"]["config"] == {
        "text": "[...]",
        "text_color": "red",
    }


def test_a_light_called_like_an_effect_or_a_color_does_not_show_by_that(
    tmp_path: Path,
) -> None:
    rain = {"type": "rain", "config": {"high_color": "red"}}
    write_home(
        tmp_path,
        config(
            virtuals=[light("rain", effect=rain), light("red", "vrt_1111111111")],
            user_presets={"rain": {}},
        ),
    )
    settings = json.loads(text_of(build(str(tmp_path)), "settings.json"))
    assert settings["virtuals"][0]["effect"] == rain
    assert settings["user_presets"] == {"rain": {}}
    names = [one["config"]["name"] for one in settings["virtuals"]]
    assert names == ["[Light 1]", "[Light 2]"]


# ---- names ----


@pytest.mark.parametrize(
    "written",
    [
        "Anna's Küche",
        "ANNA'S KÜCHE",
        "Anna\\'s K\\xfcche",
        "Anna%27s%20K%C3%BCche",
        "Anna%27s+K%c3%bcche",
        "Anna's K\\u00fcche",
        "Anna's Ku\u0308che",
        "Anna's K\\xc3\\xbcche",
        "anna-s-k-che",
        "vrt_0123456789",
    ],
)
def test_a_name_gets_the_same_word_however_it_is_written(
    tmp_path: Path, written: str
) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("Anna's Küche"), light("Hall", "vrt_1111111111")]),
        line(f"Loading virtual from config: {written}", "ledfx.virtuals"),
    )
    package = build(str(tmp_path))
    shown = text_of(package, "ledfx.log")
    assert shown.endswith("Loading virtual from config: [Light 1]\n")
    settings = json.loads(text_of(package, "settings.json"))
    assert settings["virtuals"][0]["id"] == "[Light 1]"
    assert settings["virtuals"][0]["config"]["name"] == "[Light 1]"
    assert settings["virtuals"][1]["config"]["name"] == "[Light 2]"


def test_the_longer_of_two_names_counts(own: OwnTexts) -> None:
    private = PrivateValues()
    private.word_for("Light", "Anna")
    private.word_for("Light", "Anna's desk")
    text = "'Anna's desk' and Anna and Annabel"
    shown = cleaner(private, own, text).value(text)
    assert shown == "'[Light 2]' and [Light 1] and [...]"


def test_a_name_that_is_a_common_word_does_not_show_by_its_gaps(own: OwnTexts) -> None:
    private = PrivateValues()
    private.word_for("Light", "a")
    private.word_for("Light", "7")
    text = "Failed to open a port, 7 times"
    clean = cleaner(private, own, text, "a", "7")
    assert "Light" not in clean.value(text)
    assert clean.value("a") == "[Light 1]"
    assert clean.value("7") == "[Light 2]"


def test_ledfx_own_words_stay_when_a_light_is_called_like_one(tmp_path: Path) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("config"), light("Virtual", "vrt_1111111111")]),
        line("Loading virtual from config: config", "ledfx.virtuals"),
    )
    shown = text_of(build(str(tmp_path)), "ledfx.log")
    assert shown.endswith("Loading virtual from config: [Light 1]\n")


@pytest.mark.parametrize(
    "name", ["Kitchen [Light 2]", "[Light 1]", "[Light 2]", "[...]", "[", "Light 1"]
)
def test_a_name_with_square_brackets_does_not_pass_for_a_word(
    tmp_path: Path, name: str
) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("Hall"), light(name, "vrt_1111111111")]),
        line("Loading virtual from config: Hall", "ledfx.virtuals"),
        line(f"Loading virtual from config: {name}", "ledfx.virtuals"),
        line(f"Something about {name} here", "ledfx.virtuals"),
    )
    package = build(str(tmp_path))
    first, second, _third, _end = text_of(package, "ledfx.log").split("\n")
    assert first.endswith(": [Light 1]")
    assert second.endswith(": [Light 2]")
    assert "Kitchen" not in everything_in(package)


def test_the_last_check_finds_a_name_with_a_word_of_ledfx_in_it(own: OwnTexts) -> None:
    private = PrivateValues()
    private.word_for("Light", "Annas [Light 1]")
    checked = cleaner(private, own).still_private("on [Light 1]: Annas [Light 1]")
    assert checked == ("on [Light 1]: [...]", 1)


def test_one_that_is_gone_is_known_from_a_backup(tmp_path: Path) -> None:
    write_home(
        tmp_path,
        config(),
        line("Loading virtual from config: Bens Bett", "ledfx.virtuals"),
        line("Something with hunter2hunter2", "ledfx.virtuals"),
    )
    nanoleaf = {
        "id": "leaf",
        "type": "nanoleaf",
        "config": {"auth_token": "hunter2" * 2},
    }
    backup = tmp_path / "config_backup_VERSION_20261201-101010.json"
    backup.write_text(
        json.dumps({"devices": [nanoleaf], "virtuals": [light("Bens Bett")]})
    )
    shown = text_of(build(str(tmp_path)), "ledfx.log")
    assert "config: [Light 2]" in shown
    assert "hunter2" not in shown


# ---- places ----


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("192.0.2.5", "[Address 1]"),
        ("('192.0.2.5', 80)", "('[Address 1]', 80)"),
        ("127.0.0.1:8888", "127.0.0.1:8888"),
        ("fe80::1%eth0", "[Address 1]"),
        ("[2001:DB8:0::1]:80", "[[Address 1]]:80"),
        ("aa:bb:cc:dd:ee:ff", "[Address 1]"),
        ("AABBCCDDEEFF", "[Address 1]"),
        ("wled-ab12cd.local", "[Address 1]"),
        ("http://me:pw@nas.lan:81/a/b?token=c", "http://[Address 1]:81/[...]"),
        ("anna@example.org", "[...]"),
        ("/home/anna/Music/x.mp3", "/[...]"),
        ("C:\\Users\\Anna Smith\\x.json", "[...]"),
        (
            "09:03:00 0.15.0-b3 50 LEDs 16x16 0.25",
            "09:03:00 0.15.0-b3 50 LEDs 16x16 0.25",
        ),
        ("4917012345678", "[...]"),
        ("serial d073d5a1b2c3x", "serial [...]"),
        ("Müller", "[...]"),
        ("\N{CHRISTMAS TREE}", "[...]"),
    ],
)
def test_places_and_unknown_words(own: OwnTexts, said: str, shown: str) -> None:
    assert cleaner(PrivateValues(), own, said).value(said) == shown


def test_an_address_gets_the_same_word_in_each_way_to_write_it(own: OwnTexts) -> None:
    clean = cleaner(PrivateValues(), own)
    for first, second in (
        ("FE80:0:0::1%eth0", "fe80::1"),
        ("AA-BB-CC-DD-EE-FF", "aabbccddeeff"),
        ("NAS.local.", "nas.local"),
    ):
        assert clean.value(first) == clean.value(second)
    assert clean.value("10.0.0.1") != clean.value("10.0.0.2")


def test_a_secret_is_gone_also_from_within_a_word_and_a_sentence(own: OwnTexts) -> None:
    private = PrivateValues()
    private.add_secret("not a valid choice")
    private.add_secret("s3cr3t")
    private.add_secret("x")
    text = "it is not a valid choice, xs3cr3tx or x"
    shown = cleaner(private, own, text).value(text)
    assert "valid" not in shown
    assert "s3cr3t" not in shown
    assert "x" not in shown


def test_the_name_of_a_sound_input_keeps_only_what_it_is() -> None:
    assert made_of("ALSA: Anna's AirPods (USB Mic)") == "ALSA [...] USB Mic"


# ---- the log ----


def test_only_lines_of_ledfx_3_are_in_it(tmp_path: Path) -> None:
    old = "2026-01-01 10:00:00,123 ledfx.devices.hue              INFO     "
    write_home(
        tmp_path,
        config(),
        "a line without a start, clientkey 1",
        f"{old}clientkey 2",
        "clientkey 3",
        line("LedFx Core is initializing", "ledfx.__main__"),
        f"{old}clientkey 4",
        line("Stopping LedFx.", "ledfx.core"),
    )
    package = build(str(tmp_path))
    log = text_of(package, "ledfx.log").splitlines()
    assert [one.split("  ")[-1].strip() for one in log] == [
        "LedFx Core is initializing",
        "Stopping LedFx.",
    ]
    assert "4 lines of the log: a LedFx older than 3.0.0" in text_of(
        package, "read-me.txt"
    )


def test_ledfx_writes_lines_that_are_known_as_its_own(tmp_path: Path) -> None:
    write_home(tmp_path, config())
    handler = logging.FileHandler(tmp_path / "ledfx.log", encoding="utf-8")
    handler.setFormatter(FileLogFormatter())
    record = logging.makeLogRecord(
        {"name": "ledfx.core", "levelname": "INFO", "msg": "Stopping LedFx."}
    )
    handler.handle(record)
    handler.close()
    assert "Stopping LedFx." in text_of(build(str(tmp_path)), "ledfx.log")


def test_a_traceback_keeps_its_places_and_no_values(tmp_path: Path) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("Annas Regal")]),
        line("Annas Regal: an error, and the thread ended", "ledfx.__main__", "ERROR"),
        "Traceback (most recent call last):",
        '  File "/home/anna/venv/lib/site-packages/ledfx/devices/wled.py", line 7, in _make_sender',
        "    connect(annas_token)",
        "            ~~~~^^^",
        '  File "C:\\Users\\anna\\mine.py", line 3, in annas_function',
        "  + Exception Group Traceback (most recent call last):",
        "  | OSError: [Errno 113] Connect call failed ('192.0.2.7', 80)",
        "ValueError: Annas Regal is Ben's",
        "Regal of Anna",
        "annas.Error: Anna",
    )
    assert text_of(build(str(tmp_path)), "ledfx.log").splitlines()[1:] == [
        "Traceback (most recent call last):",
        '  File "ledfx/devices/wled.py", line 7, in _make_sender',
        "    [...] 2 lines",
        '  File "[...]"',
        "  + Exception Group Traceback (most recent call last):",
        "  | OSError: [Errno 113] Connect call failed ('[Address 1]', 80)",
        "ValueError: [Light 1] is [...]",
        "    [...] 1 line",
        "Error: [...]",
    ]


def test_the_older_files_come_first(tmp_path: Path) -> None:
    write_home(tmp_path, config(), line("Stopping LedFx.", "ledfx.core"))
    for number in (1, 2):
        (tmp_path / f"ledfx.log.{number}").write_text(
            line(f"Final sorted IP list: {number}", "ledfx.utils") + "\n"
        )
    log = text_of(build(str(tmp_path)), "ledfx.log").splitlines()
    assert [one[-1] for one in log] == ["2", "1", "."]


def test_the_log_can_grow_and_begin_a_new_file_meanwhile(tmp_path: Path) -> None:
    write_home(tmp_path, config())
    log = tmp_path / "ledfx.log"
    handler = RotatingFileHandler(log, maxBytes=20_000, backupCount=5, encoding="utf8")
    handler.setFormatter(FileLogFormatter())
    logger = logging.getLogger("ledfx.utils")
    root = logging.getLogger()
    root.addHandler(handler)
    failed: list[logging.LogRecord] = []
    handler.handleError = failed.append  # type: ignore[method-assign]
    try:
        for number in range(1500):
            logger.warning("Final sorted IP list: %s", number)
            if number % 300 == 299:
                build(str(tmp_path))
    finally:
        root.removeHandler(handler)
        handler.close()
    assert not failed
    assert "Final sorted IP list: 1499" in text_of(build(str(tmp_path)), "ledfx.log")


# ---- what is stored ----


@pytest.mark.parametrize(
    ("stored", "said"),
    [
        (
            '{"devices": [{"id": "leaf", "config": {"auth_token": "s3cr3tkey",',
            "not valid JSON",
        ),
        ("[]", "not a config of LedFx"),
        ("", "not valid JSON"),
        (None, "missing"),
    ],
)
def test_it_is_made_from_a_config_that_ledfx_cannot_load(
    tmp_path: Path, stored: str | None, said: str
) -> None:
    write_home(tmp_path, {}, line("Something with s3cr3tkey", "ledfx.core"))
    if stored is None:
        (tmp_path / "config.json").unlink()
    else:
        (tmp_path / "config.json").write_text(stored)
    package = build(str(tmp_path))
    assert said in json.loads(text_of(package, "about.json"))["settings_file"]
    assert said in text_of(package, "settings.json")
    assert "s3cr3tkey" not in everything_in(package)


def test_of_a_newer_config_only_the_known_settings_are_shown(tmp_path: Path) -> None:
    newer = config(annas="Anna", virtuals=[light("Anna", mood="Annas mood")])
    write_home(tmp_path, {**newer, "schema_version": 999})
    package = build(str(tmp_path))
    settings = json.loads(text_of(package, "settings.json"))
    assert settings["[...]"] == 1
    assert settings["virtuals"][0]["[...]"] == 1
    assert "nna" not in everything_in(package)


def test_the_settings_of_ledfx_2_are_brought_to_this_version(tmp_path: Path) -> None:
    old = {
        "devices": [
            {
                "id": "annas-wled",
                "type": "wled",
                "config": {
                    "name": "Annas WLED",
                    "ip_address": "10.1.2.3",
                    "pixel_count": 9,
                },
            }
        ]
    }
    write_home(tmp_path, old)
    package = build(str(tmp_path))
    settings = json.loads(text_of(package, "settings.json"))
    assert settings["devices"][0]["type"] == "wled"
    assert settings["devices"][0]["config"]["pixel_count"] == 9
    assert "nna" not in everything_in(package)


def test_the_zip_holds_the_files_that_are_shown(tmp_path: Path) -> None:
    write_home(tmp_path, config(), line("Stopping LedFx.", "ledfx.core"))
    package = build(str(tmp_path))
    assert re.fullmatch(r"ledfx-support-\d{4}-\d\d-\d\d\.zip", package.file_name)
    with zipfile.ZipFile(io.BytesIO(package.zipped)) as archive:
        packed = [
            (name, archive.read(name).decode("utf-8")) for name in archive.namelist()
        ]
    assert packed == [tuple(file) for file in package.files]


# ---- the command ----


@pytest.fixture
def command_home(tmp_path: Path) -> Iterator[Path]:
    home = tmp_path / "home"
    home.mkdir()
    write_home(home, config(), line("Stopping LedFx.", "ledfx.core"))
    yield home


def test_the_command_writes_a_new_file_each_time(
    command_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {path.name: path.read_bytes() for path in command_home.iterdir()}
    for _ in range(2):
        assert write_support_package(str(command_home), str(tmp_path)) == 0
    first, second = sorted(tmp_path.glob("*.zip"), key=lambda path: len(path.name))
    assert second.name == f"{first.stem}-2.zip"
    said = capsys.readouterr().out
    assert str(first) in said
    assert str(second) in said
    assert "Look through the files" in said
    assert {path.name: path.read_bytes() for path in command_home.iterdir()} == before


def test_the_command_has_a_folder_of_its_own(
    command_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A container's home folder goes with the container, LedFx's folder doesn't."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("ledfx.support_package.runs_in_container", lambda: False)
    assert write_support_package(str(command_home), "") == 0
    assert len(list(tmp_path.glob("*.zip"))) == 1
    monkeypatch.setattr("ledfx.support_package.runs_in_container", lambda: True)
    assert write_support_package(str(command_home), "") == 0
    assert len(list(command_home.glob("*.zip"))) == 1


def test_the_command_of_a_release_says_that_it_is_one(
    command_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app has that in a file of its own, which LedFx reads as it starts."""

    def read_the_file_of_the_app() -> None:
        monkeypatch.setenv("IS_RELEASE", "true")
        monkeypatch.setenv("GITHUB_SHA", "0123456789abcdef")

    monkeypatch.setattr(cli, "read_ledfx_dotenv", read_the_file_of_the_app)
    options = ["--config", str(command_home), "--support-package", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", ["ledfx", *options])
    assert cli.main() == 0
    [made] = tmp_path.glob("*.zip")
    with zipfile.ZipFile(made) as archive:
        about = json.loads(archive.read("about.json"))
    assert (about["release"], about["commit"]) == (True, "0123456789abcdef")


def test_the_command_says_what_it_can_not_do(
    command_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nowhere = tmp_path / "nowhere"
    assert write_support_package(str(nowhere), str(tmp_path)) == 1
    assert "--config" in capsys.readouterr().out
    assert write_support_package(str(command_home), str(nowhere)) == 1
    assert "can't write" in capsys.readouterr().out


_WATCHED = """
import runpy, sys

def refuse(event, args):
    # urllib3 looks in this way whether the computer has IPv6, as it is imported.
    if event == "socket.bind" and args[1] == ("::1", 0):
        return
    if event in ("socket.connect", "socket.bind", "socket.sendto"):
        raise SystemExit(f"it used the network: {event} {args}")

sys.addaudithook(refuse)
sys.argv = ["ledfx", *sys.argv[1:]]
try:
    runpy.run_module("ledfx", run_name="__main__", alter_sys=True)
except SystemExit as ended:
    code = ended.code
print("sound:", "sounddevice" in sys.modules, "code:", code)
"""


def test_the_command_starts_neither_the_sound_nor_the_network(
    command_home: Path, tmp_path: Path
) -> None:
    (command_home / "config.json").write_text("{ broken")
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            _WATCHED,
            "--config",
            str(command_home),
            "--support-package",
            str(tmp_path),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert "sound: False code: 0" in done.stdout, done.stderr
    assert not done.stderr
    [made] = tmp_path.glob("*.zip")
    with zipfile.ZipFile(made) as archive:
        assert b"Stopping LedFx." in archive.read("ledfx.log")


def test_forms_have_what_an_address_makes_of_a_name() -> None:
    assert urllib.parse.quote("a b/ü", safe="") in forms_of("a b/ü")
