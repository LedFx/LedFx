"""Nothing private gets into a support package: people post it for everybody to read."""

import csv
import datetime
import inspect
import io
import json
import logging
import re
import subprocess
import sys
import threading
import time
import weakref
import zipfile
from collections.abc import Collection, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from errno import ECONNREFUSED, errorcode
from itertools import cycle
from pathlib import Path
from random import Random
from types import FrameType, FunctionType

import pytest
from typing_extensions import override

from ledfx import __main__ as cli
from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import LedFxConfig
from ledfx.devices import Device
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.drawing import Draw, Drawing, Drawn, EndedThread, WhenItHangs
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.saved_type import become, new_saved_type
from ledfx.effects import Effect
from ledfx.integrations import Integration
from ledfx.log_records import (
    Named,
    RecordedLines,
    RecordHandler,
    Said,
    Stack,
    VersionText,
)
from ledfx.messages import Message
from ledfx.support_package import (
    Facts,
    Plain,
    SupportPackage,
    build,
    write_support_package,
)
from ledfx.support_package.cleaning import Cleaner, _forms_of
from ledfx.support_package.computer import Load, Used, cleaned_name, load_between
from ledfx.support_package.figures import Figures, figures_of
from ledfx.support_package.kept_draws import (
    DrawnLight,
    KeptDraws,
    RecordedDraws,
    Second,
    _Draws,
)
from ledfx.support_package.recording import (
    Happened,
    RecordedLight,
    RecordedPreview,
    Recording,
    Stretch,
)
from ledfx.support_package.recording_text import summary
from ledfx.support_package.shipped import is_shipped
from tests.test_utilities.logged import logged
from tests.test_utilities.private_home import MARK, PrivateHome, numbers_in


@pytest.fixture(autouse=True)
def _on_any_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without pauses, and with a processor that doesn't depend on who runs the tests."""
    monkeypatch.setattr("ledfx.support_package.pause._PAUSE_S", 0)
    monkeypatch.setattr("ledfx.support_package.processor", lambda: "Intel N100")


@pytest.fixture(scope="module", autouse=True)
def _plugins() -> None:
    load_plugin_registries()


def record(
    text: str,
    *values: object,
    module: str = "ledfx.devices",
    error: BaseException | None = None,
) -> logging.LogRecord:
    """A line as that module logs it."""
    exc_info = None if error is None else (type(error), error, error.__traceback__)
    line = logging.LogRecord(module, logging.INFO, "", 7, text, values, exc_info)
    line.module = module.rpartition(".")[2]
    return line


def write_home(home: Path, config: object, *lines: logging.LogRecord) -> None:
    (home / "config.json").write_text(json.dumps(config), encoding="utf-8")
    handler = RecordHandler(str(home / "ledfx.log"))
    handler.maxBytes = 100_000_000
    for line in lines:
        handler.handle(line)
    handler.close()


def recorded(
    *light_ids: str,
    log: Iterable[logging.LogRecord] = (),
    frames: int = 3,
    fps: int = 60,
    counts_in_steps: bool = False,
    seconds: float = 5.0,
    draws: Iterable[Draw] | None = None,
    happened: Sequence[Happened] = (),
) -> Recording:
    """A recording in which these lights had so many frames, each with a step of its
    effect, and in which LedFx logged these lines."""
    lines = RecordedLines()
    for number, line in enumerate(log):
        line.levelno, line.levelname = logging.DEBUG, "DEBUG"
        line.lineno = number  # each from a place of its own, or some would be left out
        lines.handle(line)
    drawn = [
        Drawn(f"Virtual {light_id}", lambda: None, light_id=light_id, is_step=is_step)
        for light_id in light_ids
        for is_step in (False, True)
    ]
    if draws is None:
        draws = [
            Draw(one, 100 + n / fps, 0.002, 0.02, 0.015, f"Sender: {one.light_id}")
            for n in range(frames)
            for one in drawn
        ]
    kept = KeptDraws(100.0)
    kept.are_on(light_ids, 100.0)
    for draw in draws:
        kept.keep(draw)
    load = Load(0.5, 40.0, {"Drawing 1": 45.0, "other": 5.0})
    return Recording(
        began_at=datetime.datetime(
            2027, 1, 1, 12, tzinfo=datetime.timezone(datetime.timedelta(hours=11))
        ),
        began=100.0,
        seconds=seconds,
        load=load,
        stretches=[Stretch(0.0, seconds, load, 1)],
        happened=happened,
        lights=[
            RecordedLight(light_id, 57_600, Plain("energy"), fps, True, effect_s=0.01)
            for light_id in light_ids
        ],
        drawn=kept.until(100.0 + seconds),
        previews=[
            RecordedPreview(
                Named(light_id), Plain("a light"), 2, False, 60, frames, 180, 320
            )
            for light_id in light_ids
        ],
        pages=1,
        obs_sources=1,
        listeners_of_v1=0,
        log=lines.lines,
        lines_left_out=lines.left_out,
        counts_in_steps=counts_in_steps,
    )


def text_of(package: SupportPackage, name: str) -> str:
    return next(file.text for file in package.files if file.name == name)


def everything_in(package: SupportPackage) -> str:
    return "\n".join(file.text for file in package.files)


def log_of(home: Path) -> list[str]:
    """What the lines of the log say, without their time, place and level."""
    lines = text_of(build(str(home)), "ledfx.log").splitlines()
    return [re.sub(r"^\d.{22} \S+ +INFO +", "", line) for line in lines]


def config(**sections: object) -> dict[str, object]:
    return {"schema_version": CURRENT_SCHEMA_VERSION, **sections}


def light(name: str, id: str = "vrt_0123456789", **more: object) -> dict[str, object]:
    return {"id": id, "config": {"name": name}, "segments": [], **more}


def raised(error: Exception) -> Exception:
    try:
        raise error
    except Exception as caught:  # noqa: BLE001 - whichever it is
        return caught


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
    full_home: PrivateHome, tmp_path: Path, leaks: set[str]
) -> None:
    """In the settings, and in a log that has each of them in every way to log it."""
    log: list[logging.LogRecord] = []
    for text in full_home.texts.values():
        told = Message("a_key", "{name} is not there", name=text)
        log += [
            record("Something with %s", form)
            for form in {*_forms_of(text), text, text.upper(), f"on {text} at 7"}
        ]
        log += [
            record("Something with %s", Said("a part: %s", text)),
            record("Something with %s", [text, {text: text}]),
            record("Something with %(name)s", {"name": text}),
            record("Something with %s", raised(OSError(5, text, text))),
            record("Something with %s", raised(OutputNotReady(text, told=told))),
            record("Something failed", error=raised(ValueError(text))),
            record(text, module="aiohttp.client"),
            record(text, module="ledfx.effects.zoes_own"),
            record("Something", module=text),
            record("Something with %s", Named(text)),
        ]
    write_home(tmp_path, full_home.config, *log)
    lights = [text for place, text in full_home.texts.items() if "virtuals" in place]

    package = build(
        str(tmp_path),
        Facts(config=full_home.config, recording=recorded(*lights, log=log)),
    )

    said = everything_in(package).casefold()
    left = {
        place: form
        for place, text in full_home.texts.items()
        for form in _forms_of(text)
        if form in said
    }
    assert not left
    # Also no part of one: the number at its end, or a name in it.
    assert not re.search(r"zo\w{1,8}s|qx\d+q", said)
    for name in ("ledfx.log", "recording.log"):
        assert text_of(package, name).count("Something with") > 300
    assert text_of(package, "frames.csv").count("frame") > len(lights) > 0
    assert not leaks


def test_a_number_that_says_where_or_who_somebody_is_would_be_noticed() -> None:
    """Numbers are shown. A setting with one of these names needs a look first: if it
    tells something about a person, mark it as Secret."""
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


@pytest.fixture
def leaks(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """What the last check finds from here on."""
    found: set[str] = set()
    find = Cleaner.leaks

    def noted(
        cleaner: Cleaner, texts: Iterable[str], own_texts: Iterable[str]
    ) -> set[str]:
        leaking = find(cleaner, texts, own_texts)
        found.update(leaking)
        return leaking

    monkeypatch.setattr(Cleaner, "leaks", noted)
    return found


def as_it_is(_cleaner: Cleaner, value: object) -> object:
    """In place of a method of Cleaner: a leak."""
    return value


def no_leaks(
    _cleaner: Cleaner, _texts: Iterable[str], _own_texts: Iterable[str]
) -> set[str]:
    return set()


def test_the_last_check_finds_what_the_rest_lets_through(
    full_home: PrivateHome,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    leaks: set[str],
) -> None:
    name = full_home.texts[".scenes.value.name"]
    write_home(tmp_path, full_home.config, record("Scene %s", name), record("Fine"))
    monkeypatch.setattr(Cleaner, "value", as_it_is)
    monkeypatch.setattr(Cleaner, "word", as_it_is)

    package = build(str(tmp_path))

    assert MARK not in everything_in(package)
    assert name in leaks
    assert text_of(package, "ledfx.log").endswith("Fine\n")


def test_without_the_last_check_such_a_leak_is_seen(
    full_home: PrivateHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tests here look at the right texts: a planted leak is one for them."""
    name = full_home.texts[".scenes.value.name"]
    write_home(tmp_path, full_home.config, record("Scene %s", name))
    monkeypatch.setattr(Cleaner, "value", as_it_is)
    monkeypatch.setattr(Cleaner, "leaks", no_leaks)
    assert MARK in text_of(build(str(tmp_path)), "ledfx.log")


def test_the_last_check_finds_a_name_in_a_text_that_was_put_together(
    tmp_path: Path,
) -> None:
    """What tests/test_log_texts.py doesn't let into LedFx's code."""
    write_home(
        tmp_path,
        config(virtuals=[light("Anna's desk")]),
        record("Fine"),
        record("Light Anna's desk is off"),
        record("Light 192.0.2.7 is off"),
        record("Light vrt_0123456789 is off"),
    )
    assert log_of(tmp_path)[:1] == ["Fine"]
    assert "nna" not in everything_in(build(str(tmp_path)))


def test_a_light_that_is_called_like_a_word_of_ledfx_costs_no_line(
    tmp_path: Path,
) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("Device"), light("rain", "vrt_1111111111")]),
        record("Device %s has the effect %s", "Device", "rainbow"),
        record("The effect is %s", "rain"),
    )
    # Its word there would tell that a light has the name of an effect.
    assert log_of(tmp_path) == [
        "Device [Light 1] has the effect rainbow",
        "The effect is [...]",
    ]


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
    assert stored["username"] not in ("mqtt", "[...]")
    assert stored["topic"] == "[...]"
    assert settings["virtuals"][0]["effect"]["config"] == {
        "text": "[...]",
        "text_color": "red",
    }


def test_what_an_osc_button_sends_is_not_in_it(tmp_path: Path) -> None:
    """A program can put the name of a show or a person in it."""
    mapping = {
        "id": "ctl_0123456789",
        "control": {
            "type": "osc",
            "message": "/smith/wedding Flash",
            "sends_at_top": 9,
        },
        "action": {"type": "lights_off"},
    }
    write_home(tmp_path, config(control_mappings=[mapping]))
    package = build(str(tmp_path))
    assert "wedding" not in everything_in(package)
    settings = json.loads(text_of(package, "settings.json"))
    (shown,) = settings["control_mappings"]
    assert shown["action"] == {"type": "lights_off"}
    assert shown["control"]["sends_at_top"] == 9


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


def test_a_password_like_a_word_of_the_file_makes_no_hole_in_it(
    tmp_path: Path, leaks: set[str]
) -> None:
    """The names of the facts, and what LedFx itself says, are nobody's."""
    words = ["light", "version", "devices", "answered", "energy", "note", "settings"]
    mqtt = [
        {"id": f"int_{n}", "type": "mqtt", "config": {"name": "M", "password": word}}
        for n, word in enumerate(words)
    ]
    write_home(tmp_path, config(integrations=mqtt, virtuals=[light("energy")]))
    facts = Facts(
        about={"offline": False},
        lights={
            "lights": [{"light": Named("energy"), "effect": Plain("energy")}],
            "devices": [{"contact": Plain("answered")}],
        },
    )
    package = build(str(tmp_path), facts)
    assert json.loads(text_of(package, "lights.json")) == {
        "lights": [{"light": "[Light 1]", "effect": "energy"}],
        "devices": [{"contact": "answered"}],
    }
    assert "[...]" not in text_of(package, "about.json")
    assert not leaks


def test_the_version_of_the_settings_is_nobodys_secret(tmp_path: Path) -> None:
    said = "Reading a file of 2.3.6."
    write_home(tmp_path, config(), record(said))
    running = Facts(config={"configuration_version": "2.3.6", "virtuals": []})
    assert said in text_of(build(str(tmp_path), running), "ledfx.log")


def test_a_color_of_ones_own_is_shown_without_its_name(
    tmp_path: Path, leaks: set[str]
) -> None:
    gradient = "linear-gradient(90deg, rgb(1, 2, 3) 0%, rgb(4, 5, 6) 100%)"
    effect = {"type": "energy", "config": {"color_lows": "#a1b2c3"}}
    write_home(
        tmp_path,
        config(
            virtuals=[light("Hall", effect=effect)],
            user_colors={"Annas pink": "#a1b2c4"},
            user_gradients={"Annas evening": gradient},
        ),
    )
    package = build(str(tmp_path))
    settings = json.loads(text_of(package, "settings.json"))
    assert settings["virtuals"][0]["effect"] == effect
    assert settings["user_colors"] == {"[Color 1]": "#a1b2c4"}
    assert settings["user_gradients"] == {"[Gradient 1]": gradient}
    assert not leaks


# ---- names and other values ----


@pytest.mark.parametrize(
    "written",
    [
        "Anna's Straße",
        "ANNA'S STRASSE",
        " anna's straße ",
        "vrt_0123456789",
        "Anna's Straße (vrt_0123456789)",
        "Anna's older name (vrt_0123456789)",
    ],
)
def test_a_name_and_its_id_get_the_same_word_everywhere(
    tmp_path: Path, written: str
) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("Anna's Straße"), light("Hall", "vrt_1111111111")]),
        record("Light %s is on", written),
    )
    assert log_of(tmp_path) == ["Light [Light 1] is on"]
    settings = json.loads(text_of(build(str(tmp_path)), "settings.json"))
    names = [(one["id"], one["config"]["name"]) for one in settings["virtuals"]]
    assert names == [("[Light 1]", "[Light 1]"), ("[Light 2]", "[Light 2]")]


def test_two_of_the_same_name_are_two(tmp_path: Path) -> None:
    """LedFx refuses that since version 3, but an old config can have it."""
    scenes = {"scn_1": {"name": "Hall"}, "scn_2": {"name": "Hall"}}
    write_home(tmp_path, config(scenes=scenes), record("%s, %s", "scn_1", "scn_2"))
    assert log_of(tmp_path) == ["[Scene 1], [Scene 2]"]
    settings = json.loads(text_of(build(str(tmp_path)), "settings.json"))
    assert list(settings["scenes"]) == ["[Scene 1]", "[Scene 2]"]


def test_an_id_that_is_a_number_does_not_stop_it(tmp_path: Path) -> None:
    """In a config that somebody has changed by hand."""
    lights = [{"id": number, "config": {"name": "Decke"}} for number in (1, 2)]
    write_home(tmp_path, config(devices=lights), record("%s", "Decke"))
    assert log_of(tmp_path) == ["[Light 1]"]


def test_a_letter_with_an_accent_is_the_same_taken_apart(tmp_path: Path) -> None:
    write_home(
        tmp_path, config(virtuals=[light("K\u00fcche")]), record("%s", "Ku\u0308che")
    )
    assert log_of(tmp_path) == ["[Light 1]"]


@pytest.mark.parametrize(
    "name",
    [
        "Kitchen [Light 2]",
        "[Light 1]",
        "[...]",
        "[",
        "[]:80",
        "Light 1",
        "a",
        "7",
        "%s",
    ],
)
def test_a_strange_name_is_a_name(tmp_path: Path, name: str) -> None:
    write_home(
        tmp_path,
        config(virtuals=[light("Hall"), light(name, "vrt_1111111111")]),
        record("%s and %s", "Hall", name),
        record("%s", f"{name}!"),
    )
    assert log_of(tmp_path) == ["[Light 1] and [Light 2]", "[...]"]


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("192.0.2.5", "[Address 1]"),
        ("NAS.local.", "[Address 2]"),
        ("nas.local", "[Address 2]"),
        ("http://me:pw@nas.local:81/a/b?token=c", "[Address 2]"),
        ("FE80:0:0::1%eth0", "[Address 3]"),
        ("[fe80::1]:80", "[Address 3]"),
        ("AA-BB-CC-DD-EE-FF", "[Address 4]"),
        ("aabbccddeeff", "[Address 4]"),
        ("198.51.100.1", "[Address 5]"),  # in no setting
        ("127.0.0.1:8888", "127.0.0.1"),
        ("other.lan", "[...]"),
        ("anna@example.org", "[...]"),
        ("/home/anna/Music/x.mp3", "[...]"),
        (VersionText("0.15.0-b3"), "0.15.0-b3"),
        (VersionText("4.10.0.84"), "4.10.0.84"),
        (VersionText("0.15.0-Anna"), "[...]"),
        ("24.12.1987", "[...]"),  # what somebody called a light that is gone
        ("7.5.2016", "[...]"),
        ("0664.1234567", "[...]"),
        ("48.2082", "[...]"),
        ("4917012345678", "[...]"),
        (4917012345678, "[...]"),
        (60, "60"),
        (0.123456, "0.123"),
        (True, "True"),
        (None, "None"),
        (["wled", 3, "Anna"], "[wled, 3, [...]]"),
        ({"Anna": 1}, "[...]"),
        ("\N{CHRISTMAS TREE}", "[...]"),
    ],
)
def test_values(tmp_path: Path, value: object, shown: str) -> None:
    addresses = ["192.0.2.5", "NAS.local.", "fe80::1", "aa:bb:cc:dd:ee:ff"]
    write_home(tmp_path, config(allowed_hosts=addresses), record("%s", value))
    assert log_of(tmp_path) == [shown]


# ---- the log ----


def test_the_text_is_as_in_ledfx_log(tmp_path: Path) -> None:
    lines = [
        ("%d of %d, %.1f %%", (1, 20, 2.55)),
        ("%-12s|%5d|%x", ("wled", 7, 255)),
        ("100% sure", ()),
        ("%(name)s is on", ({"name": "wled"},)),
    ]
    logged = [record(text, *values) for text, values in lines]
    write_home(tmp_path, config(), *logged)
    assert log_of(tmp_path) == [
        "1 of 20, 2.5 %",
        "wled|    7|ff",
        "100% sure",
        "wled is on",
    ]


def test_an_error_says_what_it_is_and_where_it_came_from(tmp_path: Path) -> None:
    def fail() -> None:
        try:
            raise ConnectionRefusedError(ECONNREFUSED, "Annas text", "Annas file")
        except OSError as error:
            told = Message("a_key", "{name} did not answer.", name="Hall")
            raise OutputNotReady("Annas text", told=told) from error

    lines: list[logging.LogRecord] = []
    try:
        fail()
    except OutputNotReady as error:
        lines += [
            record("Light %s: %s", "Hall", Said("cannot send: %s", error)),
            record("Failed", error=error),
        ]
    write_home(tmp_path, config(virtuals=[light("Hall")]), *lines)
    first, second, *frames, last = log_of(tmp_path)
    # Windows has another number for it.
    number = f"[Errno {ECONNREFUSED}] {errorcode[ECONNREFUSED]}"
    said = f"OutputNotReady from ConnectionRefusedError {number}"
    # The test is no module of LedFx's, so its line and its text are not shown.
    assert first == f"Light [Light 1]: cannot send: {said}"
    assert second == "Failed"
    assert last == f"    {said}"
    assert {frame.strip() for frame in frames} == {"[...]"}


def test_a_group_of_errors_says_what_is_in_it(tmp_path: Path) -> None:
    group = ExceptionGroup("Annas group", [ValueError("Anna"), OSError(5, "Anna")])
    write_home(tmp_path, config(), record("%s", raised(group)))
    assert log_of(tmp_path) == ["ExceptionGroup of ValueError; OSError [Errno 5] EIO"]


def test_an_error_from_ledfx_has_its_sentence_and_its_line(tmp_path: Path) -> None:
    written = {
        "error": "OutputNotReady",
        "of": "ledfx.devices.output_supervisor",
        "frames": [["ledfx.devices", 12], ["ledfx.devices.addresses", 155]],
        "said": {"text": "{name} was not found.", "values": {"name": "Hall"}},
    }
    line = {
        "time": 1798530000.5,
        "module": "ledfx.devices",
        "file": "__init__",
        "line": 1703,
        "level": "WARNING",
        "text": "Device %s: %s",
        "values": ["Hall", written],
    }
    write_home(tmp_path, config(virtuals=[light("Hall")]))
    (tmp_path / "ledfx.log.json").write_text(json.dumps(line) + "\n")
    [shown] = text_of(build(str(tmp_path)), "ledfx.log").splitlines()
    assert "ledfx.devices:1703" in shown
    assert shown.endswith(
        'Device [Light 1]: OutputNotReady: "[Light 1] was not found."'
        " at ledfx.devices.addresses:155"
    )


def test_an_effect_of_ones_own_is_not_ledfx(tmp_path: Path) -> None:
    assert is_shipped("ledfx.effects.rainbow")
    assert is_shipped("ledfx.devices")
    assert not is_shipped("ledfx.effects.annas_effect")
    assert not is_shipped("annas_effect")
    of_another = record("Annas text", module="ledfx.effects.annas_effect")
    in_the_name_of_ledfx = record("Annas text")
    in_the_name_of_ledfx.module = "annas_effect"
    library = record("Annas text", module="aiohttp.client")
    write_home(tmp_path, config(), of_another, in_the_name_of_ledfx, library)
    shown = text_of(build(str(tmp_path)), "ledfx.log")
    assert "nnas" not in shown
    assert "aiohttp.client" in shown


def test_the_type_of_ones_own_effect_is_not_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def is_not_rainbow(module: str) -> bool:
        return module != "ledfx.effects.rainbow"

    monkeypatch.setattr("ledfx.support_package.settings.is_shipped", is_not_rainbow)
    own = light("Hall", effect={"type": "rainbow", "config": {"speed": 1.0}})
    write_home(tmp_path, config(virtuals=[own]), record("Effect %s", "rainbow"))
    assert "rainbow" not in everything_in(build(str(tmp_path)))


def test_half_a_line_is_passed_over(tmp_path: Path) -> None:
    write_home(tmp_path, config(), record("Fine"))
    file = tmp_path / "ledfx.log.json"
    whole = file.read_bytes()
    file.write_bytes(b'"Anna"\n[]\n{"time": 1}\n\xff\n' + whole + whole[:40])
    assert log_of(tmp_path) == ["Fine"]


def test_what_a_library_says_is_not_stored(tmp_path: Path) -> None:
    """Nobody would see it, and it can have a login in a URL."""
    of_a_library = record(
        "Asked %s", "http://anna:pw@nas/?a=b", module="aiohttp.client"
    )
    of_ledfx = record("Asked http://anna:pw@nas/?a=b")
    write_home(tmp_path, config(), of_a_library, of_ledfx)
    stored = (tmp_path / "ledfx.log.json").read_text()
    assert "aiohttp.client" in stored
    assert "anna" not in stored


def test_a_line_that_is_too_long_is_not_stored_whole(tmp_path: Path) -> None:
    write_home(tmp_path, config(), record("Many: %s", [["x" * 300] * 50] * 50))
    assert (tmp_path / "ledfx.log.json").stat().st_size < 1000
    [line] = log_of(tmp_path)
    assert "xxx" not in line


def test_a_log_that_cannot_be_read_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_home(tmp_path, config(), record("Fine"))

    def refused(_path: Path) -> bytes:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refused)
    package = build(str(tmp_path))
    assert text_of(package, "ledfx.log") == ""
    assert "PermissionError" in text_of(package, "read-me.txt")


def test_the_log_can_begin_a_new_file_meanwhile(tmp_path: Path) -> None:
    write_home(tmp_path, config())
    handler = RecordHandler(str(tmp_path / "ledfx.log"))
    handler.maxBytes = 50_000
    failed: list[logging.LogRecord] = []
    handler.handleError = failed.append  # type: ignore[method-assign]
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        for number in range(1500):
            handler.handle(record("Number %d", number))
            if number % 300 == 299:
                build(str(tmp_path))
    finally:
        root.removeHandler(handler)
        handler.close()
    assert not failed
    numbers = [int(line.split()[-1]) for line in log_of(tmp_path)]
    assert numbers == list(range(numbers[0], 1500))
    assert len(list(tmp_path.glob("ledfx.log.json*"))) == 4


def test_ledfx_runs_without_the_file_and_says_so_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "ledfx.log.json").mkdir()  # nobody can write that
    handler = RecordHandler(str(tmp_path / "ledfx.log"))
    logger = logging.getLogger("ledfx.a_test")
    logger.addHandler(handler)
    try:
        for _ in range(3):
            logger.warning("Fine")
    finally:
        logger.removeHandler(handler)
        handler.close()
    assert caplog.messages.count("Fine") == 3
    assert len(logged(caplog, "ledfx.log_records")) == 1


def test_a_draw_that_hangs_says_where_it_was(tmp_path: Path) -> None:
    """In LedFx, Python and the libraries, but not in code of somebody's own, which the
    draw of this test stands for."""
    write_home(tmp_path, config(virtuals=[light("Annas desk")]))
    handler = RecordHandler(str(tmp_path / "ledfx.log"))
    logger = logging.getLogger("ledfx.drawing")
    logger.addHandler(handler)
    dropped, let_go = threading.Event(), threading.Event()

    def annas_draw() -> None:
        let_go.wait(10)

    drawing = Drawing()
    name = "Virtual Annas desk (vrt_0123456789)"
    drawing.add(Drawn(name, annas_draw, WhenItHangs.IS_DROPPED, dropped.set))
    try:
        assert dropped.wait(10)
    finally:
        let_go.set()
        drawing.stop(10)
        logger.removeHandler(handler)
        handler.close()

    first, *frames = log_of(tmp_path)
    assert "[Light 1]" in first
    # The module, the line and the function of each, the innermost last.
    in_ledfx = [frame for frame in frames if frame.startswith("    ledfx.drawing:")]
    assert re.fullmatch(r" +ledfx\.drawing:\d+ Drawing\._draw", in_ledfx[-1])
    assert frames[frames.index(in_ledfx[-1]) + 1] == "    [...]"
    assert any(re.fullmatch(r" +threading:\d+ Event\.wait", frame) for frame in frames)
    shown = everything_in(build(str(tmp_path)))
    assert "nna" not in shown
    assert str(Path(__file__).parent) not in shown


def test_a_screen_that_cannot_be_read_shows_in_the_stack(tmp_path: Path) -> None:
    """Clone draws what mss reads from the screen."""

    def read_the_screen() -> FrameType | None:
        return inspect.currentframe()

    name = {"__name__": "mss.base"}
    frame = FunctionType(read_the_screen.__code__, {**name, "inspect": inspect})()
    assert frame is not None
    write_home(tmp_path, config(), record("It hangs:\n%s", Stack(frame)))
    assert re.search(r"^ +mss\.base:\d+ ", "\n".join(log_of(tmp_path)), re.MULTILINE)


# ---- the recording ----


def test_a_song_that_is_called_like_an_effect_is_not_shown(tmp_path: Path) -> None:
    """No setting has it, and LedFx has the word."""
    log = [
        record("song_detected: %s", Named("Rainbow")),
        record("Found %r", Named("energy")),
        record("The effect is %s", "Rainbow"),
    ]
    write_home(tmp_path, config(), *log)
    package = build(str(tmp_path), Facts(recording=recorded(log=log)))
    for name in ("ledfx.log", "recording.log"):
        lines = text_of(package, name).splitlines()
        shown = [re.split(r" (?:INFO|DEBUG) +", line)[1] for line in lines]
        assert shown == ["song_detected: [...]", "Found [...]", "The effect is Rainbow"]


@pytest.mark.parametrize(
    "private",
    [
        "zoe",
        "zoes-laptop.local",
        "Zoes Wifi 5",
        "/home/zoe/Music/Zoe sings.mp3",
        "C:\\\\Users\\\\zoe\\\\AppData",
        "http://zoe:zoe@192.168.77.23:8080/zoe?q=zoe",
        "192.168.77.23",
        "77:23:zoe",
    ],
)
def test_no_debug_line_shows_what_is_in_no_setting(
    tmp_path: Path, private: str
) -> None:
    """A user, a host, a network, a folder, a song, an address."""
    write_home(tmp_path, config())
    forms = [private, f"on {private}", [private], {private: private}, Path(private)]
    forms += [Named(private), Said("a part: %s", private)]
    forms += [raised(OSError(5, private, private)), raised(ValueError(private))]
    log = [record(f"Something {how}", form) for how in ("%s", "%r") for form in forms]
    log += [
        record("Something %(name)s", {"name": private}),
        record("Something failed", error=raised(RuntimeError(private))),
        record(private, module="aiohttp.client"),
        record(private, module="ledfx.effects.zoes_own"),
        record("Something", module=private),
    ]
    recording = replace(recorded(private, log=log), pages=1)
    package = build(str(tmp_path), Facts(recording=recording))
    assert text_of(package, "recording.log").count("Something") > len(forms)
    assert not re.search(r"zo\w*e|192\.168|77[.:]23", everything_in(package).casefold())


def test_the_threads_in_it_have_no_name_of_a_device(tmp_path: Path) -> None:
    write_home(tmp_path, config(virtuals=[light("Annas desk", "vrt_1111111111")]))
    facts = Facts(recording=recorded("vrt_1111111111"))
    package = build(str(tmp_path), facts)
    rows = list(csv.DictReader(io.StringIO(text_of(package, "frames.csv"))))
    assert {(row["light"], row["thread"]) for row in rows} == {("[Light 1]", "Sender")}
    assert "1111111111" not in everything_in(package)


def frames_of(
    light_id: str,
    times: Iterable[float],
    *,
    took: float = 0.02,
    late: float = 0.002,
    drew: bool = True,
) -> list[Draw]:
    """A light's frames that began so many seconds after the recording did."""
    drawn = Drawn(f"Virtual {light_id}", lambda: None, light_id=light_id)
    return [
        Draw(drawn, 100 + one, late, took, 0.015, "Drawing 1", drew) for one in times
    ]


def test_what_one_light_took_can_be_read_in_it(tmp_path: Path) -> None:
    write_home(tmp_path, config(virtuals=[light("Hall", "a"), light("Desk", "b")]))
    slow = frames_of("a", [n / 20 for n in range(100)])
    quick = frames_of("b", [n / 60 for n in range(300)])
    both = recorded("b", "a", draws=[*quick, *slow])
    said = text_of(build(str(tmp_path), Facts(recording=both)), "recording.txt")
    # The one that has too few frames comes first: 100 and 300 in 5 seconds.
    of_slow, of_quick = said.split("[Light 1]")[1].split("[Light 2]")[:2]
    assert re.findall(r"\d+\.\d", of_slow)[0] == "20.0"
    assert re.findall(r"\d+\.\d", of_quick)[0] == "60.0"
    # How long a frame took on average and at most, the computing and the waiting.
    assert re.findall(r"\d+\.\d", of_slow)[1:5] == [
        "20.0",
        "20.0",
        "15.0",
        "5.0",
    ]


def test_a_draw_that_drew_nothing_is_no_frame(tmp_path: Path) -> None:
    """And one that hung is told of late, which makes no gap longer."""
    write_home(tmp_path, config(virtuals=[light("Hall", "a")]))
    first, *rest = frames_of("a", range(5))  # 5 seconds, and a frame in each
    gave_up = frames_of("a", [0.5] * 200, drew=False)
    recording = recorded("a", fps=1, draws=[*rest, first, *gave_up])
    package = build(str(tmp_path), Facts(recording=recording))
    [figures] = figures_in(package)["lights"]
    assert (figures["fps"], figures["longest_gap_ms"]) == (1.0, 1000.0)
    assert figures["drew_nothing"] == 200
    assert text_of(package, "frames.csv").count("nothing") == 200


def steady(light_id: str, seconds: int, *, but: Collection[int] = ()) -> list[Draw]:
    """60 frames a second, but in some seconds only the first half of them."""
    return frames_of(
        light_id,
        (
            second + n / 60
            for second in range(seconds)
            for n in range(30 if second in but else 60)
        ),
    )


def figures_in(package: SupportPackage) -> Figures:
    return json.loads(text_of(package, "recording.json"))


def rows_of(package: SupportPackage, name: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text_of(package, name))))


def test_the_worst_moment_of_ten_minutes_is_still_there(tmp_path: Path) -> None:
    """Somebody saw it in the second minute, and came back in the tenth."""
    ids = [f"vrt_{n:010}" for n in range(9)]
    write_home(tmp_path, config(virtuals=[light(f"Light {one}", one) for one in ids]))
    draws = [
        draw
        for one in ids
        for draw in steady(one, 600, but=[90] if one == ids[4] else ())
    ]
    draws.sort(key=lambda draw: draw.began)
    recording = recorded(
        *ids,
        seconds=600,
        draws=draws,
        happened=[
            Happened(20.0, Plain("a scene was started")),
            Happened(90.3, Plain("an effect was started")),
        ],
    )
    package = build(str(tmp_path), Facts(recording=recording))

    figures = figures_in(package)
    [worst] = figures["moments"]
    assert worst["just_before"] == {"an effect was started": 1}
    assert "12:01:30" in text_of(package, "recording.txt")

    kept = {
        (row["light"], int(float(row["began_ms"]) // 1000))
        for row in rows_of(package, "frames.csv")
    }
    its_word = worst["light"]
    assert (its_word, 91) in kept  # the gap ended there
    assert (its_word, 300) not in kept
    assert {second for _, second in kept} >= {597, 598, 599}
    seconds = {
        one["light"]: one["seconds"] for one in figures["lights"] if one["seconds"]
    }
    assert [one["second"] for one in seconds.values()] == [[*range(600)]] * 9
    assert seconds[its_word]["frames"].index(30) == 90
    assert [one["what"] for one in figures["happened"]] == [
        "a scene was started",
        "an effect was started",
    ]
    assert len(package.zipped) < 1_000_000


def test_lights_that_stand_still_together_are_one_moment(tmp_path: Path) -> None:
    write_home(tmp_path, config())
    ids = ["a", "b", "c"]
    draws = [draw for one in ids for draw in steady(one, 5, but=[2])]
    facts = Facts(recording=recorded(*ids, draws=draws))
    [moment] = figures_in(build(str(tmp_path), facts))["moments"]
    assert moment["other_lights"] == 2


def test_a_light_that_was_deleted_counts_only_while_it_was_on(tmp_path: Path) -> None:
    write_home(tmp_path, config(virtuals=[light("Hall", "a")]))
    kept = KeptDraws(100.0)
    kept.are_on({"a", "b"}, 100.0)
    for draw in [*steady("a", 30), *steady("b", 6)]:
        kept.keep(draw)
    kept.are_on({"a"}, 106.5)
    recording = recorded("a", "b", seconds=30)
    of_a, of_b = recording.lights
    recording = replace(
        recording, lights=[replace(of_b, is_there=False), of_a], drawn=kept.until(130.0)
    )
    package = build(str(tmp_path), Facts(recording=recording))
    figures = figures_in(package)
    assert [round(one["fps"]) for one in figures["lights"]] == [60, 60]
    assert {one["light"]: one["was_deleted"] for one in figures["lights"]} == {
        "[Light 1]": False,
        "[Light 2]": True,
    }
    assert "12:00:05" in text_of(package, "recording.txt")
    assert figures["moments"] == []


def test_a_light_that_is_off_does_not_stand_still() -> None:
    kept = KeptDraws(100.0)
    kept.are_on({"a"}, 100.0)
    for draw in frames_of("a", [0, 0.5, 1]):
        kept.keep(draw)
    kept.are_on(set(), 102.0)
    for draw in frames_of("a", [60, 60.5, 61]):  # somebody switched it on again
        kept.keep(draw)
    kept.are_on({"a"}, 161.2)
    did = kept.until(161.5).lights["a"]
    assert (did.longest_gap, did.on_s) == (0.5, 2.5)
    # One that is on, and has no frames any more.
    assert kept.until(171.0).lights["a"].longest_gap == 10.0


def test_a_light_that_hung_until_it_was_switched_off_stood_still() -> None:
    kept = KeptDraws(100.0)
    for second in range(10):
        kept.are_on({"a"}, 100.0 + second)
    for draw in frames_of("a", [0, 0.5, 1]):
        kept.keep(draw)
    kept.are_on(set(), 110.0)
    (hung,) = frames_of("a", [1.5])  # it ends only now
    kept.keep(hung)
    did = kept.until(130.0).lights["a"]
    assert (did.longest_gap, did.on_s, did.went_off) == (8.0, 9.0, 9.0)


def test_a_slow_frame_that_ends_after_the_light_went_off_does_not_switch_it_on() -> (
    None
):
    kept = KeptDraws(100.0)
    kept.are_on({"a"}, 100.0)
    for draw in frames_of("a", [0, 0.5, 1]):
        kept.keep(draw)
    (slow, back) = frames_of("a", [1.1, 5.5])
    kept.are_on(set(), 102.0)
    kept.keep(slow)  # somebody switched the light off while it was drawn
    did = kept.until(102.9).lights["a"]
    assert (did.frames, did.longest_gap) == (4, 0.5)
    assert (did.on_s, did.went_off) == (1.0, 1.0)

    kept.are_on(set(), 105.0)
    kept.keep(back)
    did = kept.until(105.75).lights["a"]
    assert (did.frames, did.longest_gap) == (5, 0.5)
    assert (did.on_s, did.went_off) == (1.25, None)


def test_a_light_that_was_on_only_between_two_looks_is_off() -> None:
    """Its first frame ends after LedFx has looked."""
    kept = KeptDraws(100.0)
    kept.are_on(set(), 101.0)
    kept.are_on(set(), 102.0)
    (slow,) = frames_of("a", [1.5])
    kept.keep(slow)
    did = kept.until(102.9).lights["a"]
    assert (did.frames, did.on_s, did.longest_gap) == (1, 0.0, 0.0)
    assert (did.came_on, did.went_off) == (1.5, 1.5)


def test_draws_can_come_while_the_file_is_made() -> None:
    kept = KeptDraws(100.0)
    for one in steady("b", 90):  # it takes a while to read these
        kept.keep(one)
    (draw,) = frames_of("a", [0])

    def go_on() -> None:
        for number in range(15_000):  # a light can move to another thread
            kept.keep(draw._replace(thread=f"Drawing {number}"))

    with ThreadPoolExecutor() as threads:
        drawing = threads.submit(go_on)
        while not drawing.done():
            kept.until(101.0)
    assert len(kept.until(101.0).draws) == 15_000 + 90 * 60


def test_somebodys_own_effect_is_not_named_also_if_ledfx_has_such_a_word(
    tmp_path: Path,
) -> None:
    saved = new_saved_type("eff_0123456789")
    document: dict[str, object] = {
        "version": 1,
        "nodes": list[object](),
        "output": None,
    }
    become(saved, "Rainbow", read_description(document))
    write_home(
        tmp_path, config(), record("Effect %s activated.", saved.NAME), record("End")
    )
    assert "Rainbow" not in text_of(build(str(tmp_path)), "ledfx.log")


def test_a_recording_lets_go_of_a_light_that_was_deleted() -> None:
    """A Drawn holds its light, with all its pixels."""
    kept = KeptDraws(100.0)
    drawn = Drawn("Virtual a", lambda: None, light_id="a")
    kept.keep(Draw(drawn, 100.5, 0.0, 0.01, 0.01, "Drawing 1"))
    was_there = weakref.ref(drawn)
    del drawn
    assert was_there() is None
    assert [draw.light_id for draw in kept.until(101.0).draws] == ["a"]


def test_two_seconds_can_be_equally_bad() -> None:
    """Two threads can tell of the same second of a light."""
    kept = KeptDraws(100.0)
    source = kept._source("a", False)
    for _ in range(4):
        kept._keep_if_worst(source, Second(1, 60, 0.5, 1.5, 0.0, 0.0), _Draws())
    assert len(source.worst) == 3


def test_a_drawing_thread_that_ended_meanwhile_counts_too() -> None:
    """LedFx changes how many there are when it draws slowly, and the system can give the
    number of one that ended to the next one."""

    def used(at: float, **seconds: tuple[int, float]) -> Used:
        names = {
            number: name.replace("_", " ") for name, (number, _) in seconds.items()
        }
        return Used(at, 0.0, None, None, dict(seconds.values()), names)

    load = load_between(
        used(0.0, Drawing_1=(7, 5.0), MainThread=(1, 1.0)),
        used(10.0, Drawing_2=(7, 3.0), MainThread=(1, 2.0)),
        [
            EndedThread(7, "Drawing 1", 9.0),
            EndedThread(7, "Drawing 2", 0.5),
            EndedThread(8, "Drawing 1 after hang", 1.0),
        ],
    )
    # In 10 seconds: 4 and 1, 0.5 and 3, and 1.
    assert load.threads == {"Drawing 1": 50.0, "Drawing 2": 35.0, "MainThread": 10.0}


def test_windows_says_nothing_of_the_computing_of_one_frame(tmp_path: Path) -> None:
    write_home(tmp_path, config())
    for in_steps in (False, True):
        facts = Facts(recording=recorded("a", counts_in_steps=in_steps))
        package = build(str(tmp_path), facts)
        text = text_of(package, "frames.csv")
        rows = list(csv.DictReader(io.StringIO(text)))
        assert {row["computing_ms"] for row in rows} == {"" if in_steps else "15.00"}
        [one] = figures_in(package)["lights"]
        assert one["computing_ms_average"] == (None if in_steps else 15.0)
        assert (one["waiting_ms_average"] is None) is in_steps


def test_a_hundred_lights_make_no_large_file(tmp_path: Path) -> None:
    ids = [f"vrt_{n:010}" for n in range(100)]
    write_home(tmp_path, config(virtuals=[light(f"Light {one}", one) for one in ids]))
    log = [record("A line %d", n, module="ledfx.core") for n in range(500)]
    random = Random(1)
    draws = [
        one._replace(took=random.random() / 50, late=random.random() / 100)
        for light_id in ids
        for one in steady(light_id, 60)
    ]
    draws.sort(key=lambda draw: draw.began)
    recording = recorded(*ids, seconds=60, draws=draws, log=log)
    package = build(str(tmp_path), Facts(recording=recording))
    assert len(package.zipped) < 1_500_000
    assert len(rows_of(package, "frames.csv")) < 35_000
    lights = figures_in(package)["lights"]
    assert all(one["seconds"] is not None for one in lights)


def test_the_seconds_of_all_lights_have_a_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.support_package.figures.MOST_SECONDS", 12)
    write_home(tmp_path, config(virtuals=[light("Hall", "a"), light("Bath", "b")]))
    draws = [*steady("a", 10), *steady("b", 10, but=[4])]
    facts = Facts(recording=recorded("a", "b", seconds=10, draws=draws))
    worse, other = figures_in(build(str(tmp_path), facts))["lights"]
    assert worse["light"] == "[Light 2]"
    assert worse["seconds"] is not None
    assert other["seconds"] is None


def test_the_text_has_the_values_of_the_figures(tmp_path: Path) -> None:
    """Of each light, of the worst moments, and how much was left out."""
    write_home(tmp_path, config(virtuals=[light("Hall", "a"), light("Bath", "b")]))
    draws = [
        one._replace(took=took, late=took / 3, worked=0.0067)
        for light_draws in (
            steady("a", 60, but=range(0, 60, 4)),
            steady("b", 60, but=[7]),
        )
        for one, took in zip(light_draws, cycle([0.0123, 0.0234]), strict=False)
    ]
    draws.sort(key=lambda one: one.began)
    happened = [Happened(7.2, Plain("a scene was started"))]
    recording = recorded("a", "b", seconds=60, draws=draws, happened=happened)
    recording = replace(recording, drawn=replace(recording.drawn, left_out=7_200_000))
    figures = figures_of(recording, 4)
    said = [line.values for line in summary(figures)]

    lights, moments = figures["lights"], figures["moments"]
    first_lines = [
        said.index((one["light"], one["leds"], one["effect"])) for one in lights
    ]
    ends = [*first_lines[1:], len(said)]
    for one, first_line, end in zip(lights, first_lines, ends, strict=True):
        assert set(said[first_line:end]) >= {
            (one["fps"], one["wanted_fps"]),
            (one["took_ms_average"], one["took_ms_longest"]),
            (one["computing_ms_average"], one["waiting_ms_average"]),
            (one["effect_ms_average"],),
            (one["late_ms_average"], one["late_ms_longest"]),
            (one["longest_gap_ms"],),
            (one["one_processor_percent"],),
        }
        seconds = one["seconds"]
        assert seconds is not None
        assert sum(seconds["frames"]) == one["frames"]
        assert max(seconds["longest_gap_ms"]) == round(one["longest_gap_ms"], 1)
        assert max(seconds["longest_draw_ms"]) == round(one["took_ms_longest"], 1)
        assert max(seconds["latest_ms"]) == round(one["late_ms_longest"], 1)
    worst = [(one["light"], one["gap_ms"]) for one in moments[:10]]
    assert [line for line in said if line in worst] == worst
    assert (len(moments) - 10,) in said
    [with_scene] = [one for one in moments if one["just_before"]]
    assert with_scene["just_before"] == {"a scene was started": 1}

    package = build(str(tmp_path), Facts(recording=recording))
    in_file = figures_in(package)
    # A number this large could also be somebody's phone's.
    assert in_file["frames"]["left_out"] == 7_200_000
    assert "7200000" in text_of(package, "recording.txt")
    # No time zone: it would tell where somebody lives.
    assert in_file["started_at"] == "2027-01-01T12:00:00.000"
    assert "+11" not in everything_in(package)


def test_ten_minutes_of_lights_that_are_always_slow_are_counted_quickly() -> None:
    """Each of their seconds stood still."""
    ids = [f"vrt_{n:010}" for n in range(100)]
    slow = [Second(n, 12, 0.08, n + 0.5, 0.01, 0.01) for n in range(600)]
    drawn = RecordedDraws({one: DrawnLight(slow, 600.0) for one in ids}, [], 0)
    recording = replace(recorded(*ids, seconds=600), drawn=drawn)
    began = time.process_time()
    figures = figures_of(recording, 4)
    assert time.process_time() - began < 2
    assert {one["other_lights"] for one in figures["moments"]} == {99}
    lights = figures["lights"]
    assert (
        sum(len(one["seconds"]["second"]) for one in lights if one["seconds"]) == 60_000
    )


def test_a_place_that_logs_again_and_again_leaves_room_for_the_others() -> None:
    lines = RecordedLines()
    for number in range(5000):
        lines.handle(record("Again %d", number))
    other = record("Once")
    other.lineno = 8
    lines.handle(other)
    of_a_library = record("Debug", module="aiohttp.client")
    of_a_library.levelno = logging.DEBUG
    lines.handle(of_a_library)
    assert b"Once" in lines.lines[-1]
    assert len(lines.lines) < 1000
    assert len(lines.lines) + lines.left_out == 5001


def test_the_oldest_lines_of_a_long_recording_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.log_records._MOST_BYTES_RECORDED", 10_000)
    lines = RecordedLines()
    for number in range(1000):
        line = record("Number %d", number)
        line.created = float(number)  # one a second
        lines.handle(line)
    assert b"999" in lines.lines[-1]
    assert sum(map(len, lines.lines)) <= 10_000
    assert len(lines.lines) + lines.left_out == 1000


def test_without_a_running_ledfx_there_is_no_recording(tmp_path: Path) -> None:
    write_home(tmp_path, config())
    package = build(str(tmp_path))
    names = [file.name for file in package.files]
    assert "recording.txt" in names
    assert "frames.csv" not in names
    why = json.loads(text_of(package, "recording.json"))["why_none"]
    assert f"{why}\n" == text_of(package, "recording.txt")


def test_a_recording_that_failed_costs_nothing_else(tmp_path: Path) -> None:
    write_home(tmp_path, config(), record("Fine"))
    package = build(str(tmp_path), Facts(recording=ValueError("Annas desk")))
    for name in ("recording.txt", "recording.json"):
        assert "ValueError" in text_of(package, name)
    assert "Fine" in text_of(package, "ledfx.log")
    assert "Annas" not in everything_in(package)


def test_figures_that_fail_cost_nothing_else(tmp_path: Path) -> None:
    write_home(tmp_path, config(), record("Fine"))
    broken = replace(recorded("a"), seconds=0.0)
    package = build(str(tmp_path), Facts(recording=broken))
    assert "ZeroDivisionError" in text_of(package, "recording.txt")
    assert "Fine" in text_of(package, "ledfx.log")


@pytest.mark.parametrize(
    "name",
    [
        "AMD Ryzen 9 9900X 12-Core Processor",
        "AMD Ryzen 7 5800X3D 8-Core Processor",
        "AMD Ryzen AI 9 HX 370 w/ Radeon 890M",
        "AMD EPYC 7763 64-Core Processor",
        "AMD EPYC 9V74 80-Core Processor",
        "AMD EPYC 9V45 96-Core Processor",
        "Intel(R) Xeon(R) Platinum 8573C",
        "Intel(R) Xeon(R) 6973P-C",
        "13th Gen Intel(R) Core(TM) i7-13700K",
        "Intel(R) Core(TM) i7-1065G7 CPU @ 1.30GHz",
        "Intel(R) Core(TM) Ultra 7 155H",
        "Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz",
        "Intel(R) Celeron(R) J4125 CPU @ 2.00GHz",
        "Intel(R) N100",
        "Snapdragon(R) X Elite - X1E78100 - Qualcomm(R) Oryon(TM) CPU",
        "Apple M2 Pro",
        "Raspberry Pi 4 Model B Rev 1.4",
        "Common KVM processor",
    ],
)
def test_the_name_of_a_processor_is_shown(name: str) -> None:
    assert "[...]" not in cleaned_name(name)


@pytest.mark.parametrize("name", ["", "Annas box", "Intel Annas box", "QEMU anna@home"])
def test_a_name_that_somebody_gave_a_processor_is_not(name: str) -> None:
    assert "nna" not in cleaned_name(name)


# ---- what is stored ----


@pytest.mark.parametrize(
    "stored", ['{"devices": [{"auth_token": "s3cr3tkey",', "[]", "", None]
)
def test_it_is_made_from_a_config_that_ledfx_cannot_load(
    tmp_path: Path, stored: str | None
) -> None:
    write_home(tmp_path, {}, record("Something with %s", "s3cr3tkey"))
    if stored is None:
        (tmp_path / "config.json").unlink()
    else:
        (tmp_path / "config.json").write_text(stored)
    package = build(str(tmp_path))
    why = json.loads(text_of(package, "about.json"))["settings_file"]
    assert why in json.loads(text_of(package, "settings.json"))["note"]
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
    write_home(tmp_path, config(), record("Fine", module="ledfx.core"))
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
    write_home(home, config(), record("Fine", module="ledfx.core"))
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


def test_the_command_works_beside_a_broken_effect(
    command_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With one, LedFx doesn't start, and the file is there to say so."""

    def broken() -> None:
        raise SyntaxError("Annas effect")

    monkeypatch.setattr("ledfx.api.v2.core.registry.load_plugin_registries", broken)
    assert write_support_package(str(command_home), str(tmp_path)) == 0
    [made] = tmp_path.glob("*.zip")
    with zipfile.ZipFile(made) as archive:
        about = json.loads(archive.read("about.json"))
        assert b"Annas" not in archive.read("ledfx.log")
    assert "SyntaxError" in about["effects_and_devices"]


def test_the_command_says_what_it_can_not_do(
    command_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nowhere = tmp_path / "nowhere"
    assert write_support_package(str(nowhere), str(tmp_path)) == 1
    assert str(nowhere) in capsys.readouterr().out
    assert write_support_package(str(command_home), str(nowhere)) == 1
    assert str(nowhere) in capsys.readouterr().out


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
        assert b"Fine" in archive.read("ledfx.log")


def test_half_a_file_does_not_stay_on_a_full_disk(
    command_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = build(str(command_home))

    def made(_folder: str, not_loaded: Exception | None) -> SupportPackage:
        assert not_loaded is None
        return package

    monkeypatch.setattr("ledfx.support_package.build", made)
    (tmp_path / package.file_name).write_text("an earlier one")

    class Full(io.BytesIO):
        @override
        def write(self, _data: object) -> int:
            raise OSError(28, "No space left on device")

    real = Path.open

    def full(path: Path, mode: str = "r") -> object:
        if mode != "xb":
            return real(path, mode)
        real(path, mode).close()
        return Full()

    monkeypatch.setattr(Path, "open", full)
    assert write_support_package(str(command_home), str(tmp_path)) == 1
    assert [path.name for path in tmp_path.glob("*.zip")] == [package.file_name]
