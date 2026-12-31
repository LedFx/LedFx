"""What a WLED has set for the sound that another device tells it: its part
AudioReactive. LedFx reads that, and changes it only when a person asks for it.

LedFx writes as WLED's own page of its usermods does. A write to json/cfg would be
simpler, but WLED sets a good part of what that leaves out to what a new WLED has: its
gamma correction, its white, its remotes, its I2C pins. The page touches the usermods
only, so LedFx sends all of these back as it read them. It writes nothing when it can't,
nor to a version that it doesn't know, and says what to choose in the WLED instead.
"""

import asyncio
import json
import math
import re
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, NotRequired, TypeVar

from pydantic import (
    ConfigDict,
    JsonValue,
    StrictBool,
    StrictInt,
    TypeAdapter,
    with_config,
)
from typing_extensions import TypedDict

from ledfx.errors import Conflict, NotReady
from ledfx.messages import Message, Sentence
from ledfx.utils import WLED, Form, WLEDNoAnswer, WLEDRefused
from ledfx.wled_discovery import mac_or_none

# Whose set.cpp, xml.cpp, cfg.cpp and AudioReactive were read for this module. Not their
# betas. Read them before you add one: the settings that a WLED shows don't tell how it
# reads the page that LedFx sends.
_KNOWN_VERSION = re.compile(r"(0\.14|0\.15|16\.0|16\.1)\.[0-9]+")

# WLED's numbers for what it does with the sound of others.
_SENDS = 1
_RECEIVES = 2

_SECONDS_TO_RESTART = 40.0
# Until it can be reached again. A real one that ran again after two seconds needed over
# five minutes to get back into its Wi-Fi.
_SECONDS_TO_COME_BACK = 600.0
_SECONDS_BETWEEN_LOOKS = 1.0


# What LedFx doesn't look at is kept as well: it is sent back.
_WITH_THE_REST = with_config(ConfigDict(extra="allow"))


@_WITH_THE_REST
class _Sync(TypedDict):
    port: StrictInt
    mode: StrictInt


@_WITH_THE_REST
class _AudioReactive(TypedDict):
    enabled: StrictBool
    sync: _Sync


@_WITH_THE_REST
class _Settings(TypedDict):
    """WLED's json/cfg."""

    um: NotRequired[dict[str, JsonValue]]  # its usermods


class _Info(TypedDict):
    """The part of WLED's json/info that LedFx reads here."""

    ver: str
    uptime: StrictInt  # seconds
    arch: NotRequired[JsonValue]  # its chip
    mac: NotRequired[JsonValue]
    u: NotRequired[dict[str, JsonValue]]  # what its usermods say


_INFO = TypeAdapter(_Info)
_AUDIO_REACTIVE = TypeAdapter(_AudioReactive)
_SETTINGS = TypeAdapter(_Settings)

SoundSettingName = Literal["enabled", "mode", "port"]
# Where each is in WLED's settings.
_PLACES = {
    "enabled": "um.AudioReactive.enabled",
    "mode": "um.AudioReactive.sync.mode",
    "port": "um.AudioReactive.sync.port",
}

# Stands among them, and is none.
_VERSION_OF_THE_FILE = "vid"


@dataclass(frozen=True)
class SettingChange:
    """One of the settings of a WLED's AudioReactive that has to change. mode is
    off, send or receive."""

    setting: SoundSettingName
    now: bool | int | str
    then: bool | int | str


@dataclass(frozen=True)
class WledSetUp:
    """What setting up a WLED has changed. also_changed names each other setting that
    is not as it was, as in WLED's cfg.json: light.gc.col. It should be empty."""

    device_id: str
    changed: list[SettingChange]
    also_changed: list[str]


# Each is whole, so that it can be said in other languages.
NO_ANSWER = Sentence("wled_not_answering", "This WLED isn't responding.")
_NO_WHOLE_ANSWER = Sentence(
    "wled_answer_not_whole", "This WLED is busy, or its answer was cut off. Try again."
)
ANOTHER_WLED = Sentence(
    "another_wled_at_address", "A different WLED is answering at this WLED's address."
)
NO_SOUND_EFFECTS = Sentence(
    "wled_without_sound_effects",
    "This WLED has no AudioReactive, so its effects can't follow sound. An ESP32 has "
    "it from WLED 0.15 onward, and an ESP8266 from WLED 16 onward.",
)
NO_WLED = Sentence(
    "no_wled_at_address", "The device at this WLED's address isn't a WLED."
)
_VERSION_UNKNOWN = Sentence(
    "wled_version_unknown",
    "LedFx doesn't know the settings of WLED {version}. To set it up yourself, open "
    "Config, then Usermods, then AudioReactive in the WLED. Switch it on, set the sync "
    "mode to Receive and the sync port to {port}, save, and restart the WLED.",
)
NEEDS_RESTART = Sentence(
    "wled_needs_restart",
    "This WLED's settings are correct, but it hasn't restarted since they changed. "
    "Switch it off and on again.",
)
RESTARTING = Sentence(
    "wled_restarting",
    "This WLED is receiving its settings and restarting. It may take a few minutes "
    "before it can be reached again.",
)
NOT_SEEN_SINCE_SETTINGS = Sentence(
    "wled_not_seen_since_settings",
    "LedFx sent the new settings to this WLED and hasn't been able to reach it since, "
    "so it can't tell whether they arrived. Switch the WLED off and on again.",
)
NOT_BACK = Sentence(
    "wled_not_back_after_restart",
    "LedFx restarted this WLED and hasn't been able to reach it since. Switch it off "
    "and on again.",
)
_LOCKED = Sentence(
    "wled_settings_locked",
    "This WLED's settings are locked with a PIN. Open them in a browser, enter the "
    "PIN, and try again. To set it up yourself, open Config, then Usermods, then "
    "AudioReactive in the WLED. Switch it on, set the sync mode to Receive and the "
    "sync port to {port}, save, and restart the WLED.",
)
_WOULD_LOSE_A_SETTING = Sentence(
    "wled_would_lose_setting",
    "This WLED's settings page can't keep {setting} as it is, so LedFx leaves the WLED "
    "alone. To set it up yourself, open Config, then Usermods, then AudioReactive in "
    "the WLED. Switch it on, set the sync mode to Receive and the sync port to {port}, "
    "save, and restart the WLED. This also changes {setting}.",
)
_IN_ANOTHER_NETWORK = Sentence(
    "wled_in_another_network",
    "This WLED only accepts settings from a computer on its own network. To set it up "
    "yourself, open Config, then Usermods, then AudioReactive in the WLED. Switch it "
    "on, set the sync mode to Receive and the sync port to {port}, save, and restart "
    "the WLED.",
)


_Said = TypeVar("_Said")


class UnknownSettings(Exception):
    """LedFx doesn't know the settings of this WLED. version is what it says it is, or
    None for what is no WLED."""

    def __init__(self, version: str | None) -> None:
        super().__init__(version)
        self.version = version

    def told(self, port: int) -> Message:
        if self.version is None:
            return NO_WLED()
        return _VERSION_UNKNOWN(version=self.version, port=port)


class CannotSetUp(Conflict):
    """LedFx can't set up the WLED as it is, and has changed nothing. The detail says
    why, and what a person can do in the WLED."""


class LockedWithPin(CannotSetUp):
    """The WLED takes no settings before somebody has entered its PIN."""


class NotSeenAgain(NotReady):
    """LedFx can't reach the WLED since it let it restart."""


class NotRestarted(NotReady):
    """The WLED has the new settings, and uses a new port only after a restart."""


@dataclass(frozen=True)
class Reading:
    """What a WLED said of itself."""

    version: str
    uptime: int
    mac: str | None
    is_esp8266: bool
    gets_sound: bool  # now, from any device
    settings: _Settings  # all of them
    audio: _AudioReactive | None  # None: it has none

    def is_another_than(self, mac: str | None) -> bool:
        """A router can give one WLED the address that another had."""
        return mac is not None and self.mac is not None and mac != self.mac

    def changes_for(self, port: int) -> list[SettingChange]:
        """What must change before it receives on port."""
        if self.audio is None:
            return []
        sync = self.audio["sync"]
        wanted: list[tuple[SoundSettingName, bool | int | str, bool | int | str]] = [
            ("enabled", self.audio["enabled"], True),
            ("mode", _mode_name(sync["mode"]), _mode_name(_RECEIVES)),
            ("port", sync["port"], port),
        ]
        return [SettingChange(*each) for each in wanted if each[1] != each[2]]

    def receives_on(self, port: int) -> bool:
        return self.audio is not None and not self.changes_for(port)


def _mode_name(mode: int) -> str:
    if mode & _SENDS:
        return "send"
    return "receive" if mode & _RECEIVES else "off"


def is_known_version(version: str) -> bool:
    return _KNOWN_VERSION.fullmatch(version) is not None


async def read(wled: WLED) -> Reading:
    """Raises WLEDNoAnswer, and UnknownSettings."""
    try:
        info = _INFO.validate_python(await ask(wled.get_info()))
    except WLEDNoAnswer:
        raise
    except ValueError as error:  # also a WLEDRefused, and a ValidationError
        raise UnknownSettings(None) from error
    version = info["ver"]
    if not is_known_version(version):
        raise UnknownSettings(version)
    try:
        settings = _SETTINGS.validate_python(await ask(wled.get_settings()))
        audio = settings.get("um", {}).get("AudioReactive")
        return Reading(
            version=version,
            uptime=info["uptime"],
            mac=mac_or_none(info.get("mac")),
            is_esp8266=info.get("arch") == "esp8266",
            gets_sound=_gets_sound(info),
            settings=settings,
            audio=None if audio is None else _AUDIO_REACTIVE.validate_python(audio),
        )
    except WLEDNoAnswer:
        raise
    except ValueError as error:
        raise UnknownSettings(version) from error


class _NoWholeAnswer(WLEDNoAnswer):
    """A WLED that is busy says so (503), or gives half an answer. That is as good as
    none: a later one will do."""


async def ask(asked: Awaitable[_Said]) -> _Said:
    """Raises WLEDNoAnswer also for a WLED that is busy, and for half an answer."""
    try:
        return await asked
    except json.JSONDecodeError as error:
        raise _NoWholeAnswer("half an answer") from error
    except WLEDRefused as error:
        if error.status == 503:
            raise _NoWholeAnswer("it is busy") from error
        raise


def why_not_ready(error: WLEDNoAnswer) -> Message:
    """For a person who waits for the answer."""
    return _NO_WHOLE_ANSWER() if isinstance(error, _NoWholeAnswer) else NO_ANSWER()


def _gets_sound(info: _Info) -> bool:
    """WLED says "Audio Source": ["UDP sound sync", " - receiving"]."""
    source = info.get("u", {}).get("Audio Source")
    return isinstance(source, list) and " - receiving" in source


async def filled_in_page(wled: WLED, reading: Reading, port: int) -> Form:
    """WLED's page of its usermods as it is, but for what lets it receive on port. Only
    reads. Raises CannotSetUp if the page would change something else too, or is locked;
    also WLEDNoAnswer, and UnknownSettings."""
    assert reading.audio is not None
    audio = {
        **reading.audio,
        "enabled": True,
        "sync": {**reading.audio["sync"], "mode": _RECEIVES, "port": port},
    }
    usermods = {**reading.settings.get("um", {}), "AudioReactive": audio}
    try:
        script = await ask(wled.get_usermods_page_script())
    except WLEDRefused as error:
        if error.status == 401:
            raise LockedWithPin(_LOCKED(port=port)) from error
        raise UnknownSettings(reading.version) from error
    pins = {name: int(pin) for name, pin in _PIN.findall(script)}
    if pins.keys() != _PINS:
        raise _NoWholeAnswer("half an answer")
    try:
        if reading.is_esp8266:
            _check_spi_pins(pins, script)
        return [
            *((name, str(pin)) for name, pin in pins.items()),
            *_fields_of_usermods(usermods),
        ]
    except _PageCannotKeep as error:
        told = _WOULD_LOSE_A_SETTING(setting=error.setting, port=port)
        raise CannotSetUp(told) from error


# The page's fields for the pins of I2C and SPI, and how its script fills them in.
_PINS = {"SDA", "SCL", "MOSI", "MISO", "SCLK"}
_PIN = re.compile(r"d\.Sf\.(SDA|SCL|MOSI|MISO|SCLK)\.value=(-?\d+);")
_OWN_SPI_PIN = re.compile(r"addInfo\('(MOSI|MISO|SCLK)','(-?\d+)'\)")


class _PageCannotKeep(Exception):
    """Saving the page would change this setting."""

    def __init__(self, setting: str) -> None:
        super().__init__(setting)
        self.setting = setting


def _check_spi_pins(pins: Mapping[str, int], script: str) -> None:
    """An ESP8266 has its own, and the page sets any others to these."""
    own_pins = {name: int(pin) for name, pin in _OWN_SPI_PIN.findall(script)}
    for name in ("MOSI", "MISO", "SCLK"):
        if pins[name] not in (-1, own_pins.get(name)):
            raise _PageCannotKeep(name)


def _fields_of_usermods(usermods: Mapping[str, object]) -> Iterator[tuple[str, str]]:
    """The page names a field usermod:setting, or usermod:group:setting."""
    for usermod, settings in usermods.items():
        if not isinstance(settings, dict):
            raise _PageCannotKeep(usermod)
        for name, value in settings.items():
            if isinstance(value, dict):
                for inner_name, inner_value in value.items():
                    yield from _fields((usermod, name, inner_name), inner_value)
            else:
                yield from _fields((usermod, name), value)


def _fields(path: tuple[str, ...], value: object) -> Iterator[tuple[str, str]]:
    """The first field of each setting tells WLED its type. That of a list has none."""
    name = ":".join(path)
    if not all(path) or name.count(":") >= len(path) or "[]" in name:
        raise _PageCannotKeep(name)
    if isinstance(value, bool):
        yield name, "false"
        if value:
            yield name, "true"
    elif isinstance(value, str):
        yield name, "text"
        yield name, value
    elif isinstance(value, list) and value:
        for each in value:
            yield f"{name}[]", _number(each, name)
    else:
        number = _number(value, name)
        yield name, "number"
        yield name, number


def _number(value: object, name: str) -> str:
    """WLED reads one with a point as a float, and any other as a whole number of 32
    bits. It knows no exponents."""
    if isinstance(value, float):
        text = format(Decimal(repr(value)), "f")
        return text if "." in text else f"{text}.0"
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 2**31:
        return str(value)
    raise _PageCannotKeep(name)


async def set_up(
    wled: WLED,
    device_id: str,
    port: int,
    *,
    mac: str | None = None,
    find_again: Callable[[], Awaitable[WLED]] | None = None,
) -> WledSetUp:
    """Let the WLED receive sound on port, and restart it: it takes another port only
    then. Everything else stays as it is. Only for a person who asked for it.
    mac: the WLED must be the one with this address, if LedFx knows it.
    find_again gives the WLED where it is now: its restart can bring it another address.

    Raises Conflict when LedFx can't do that with this WLED, and NotReady when it does
    not answer, or did not take the settings."""
    try:
        before = await read(wled)
        asked_at = time.monotonic()
        if before.is_another_than(mac):
            raise Conflict(ANOTHER_WLED())
        if before.audio is None:
            raise Conflict(NO_SOUND_EFFECTS())
        changes = before.changes_for(port)
        if changes:
            form = await filled_in_page(wled, before, port)
            await _save_and_restart(wled, form, port)
        else:
            await _restart(wled)
    except UnknownSettings as error:
        raise Conflict(error.told(port)) from error
    except WLEDNoAnswer as error:
        raise NotReady(why_not_ready(error)) from error

    async def where_it_was() -> WLED:
        return wled

    after = await _after_its_restart(find_again or where_it_was, before, asked_at, port)
    different = set(_different(before.settings, after.settings))
    return WledSetUp(
        device_id=device_id,
        changed=changes,
        also_changed=sorted(different - {*_PLACES.values(), _VERSION_OF_THE_FILE}),
    )


async def _save_and_restart(wled: WLED, form: Form, port: int) -> None:
    # RBT is the page's "Reboot after save?". WLED then stores the settings first.
    try:
        await wled.save_usermods_page([*form, ("RBT", "on")])
    except WLEDNoAnswer:
        pass  # it can have taken them all the same
    except WLEDRefused as error:
        if error.status == 401:  # and no PIN locks it
            raise CannotSetUp(_IN_ANOTHER_NETWORK(port=port)) from error
        raise NotReady(
            Message(
                "wled_refused_settings", "The WLED refused the settings. Try again."
            )
        ) from error


async def _restart(wled: WLED) -> None:
    try:
        await wled.restart()
    except WLEDNoAnswer:
        pass  # it was gone before it had answered
    except WLEDRefused as error:
        raise NotReady(
            Message("wled_refused_restart", "The WLED refused to restart. Try again.")
        ) from error


async def _after_its_restart(
    find: Callable[[], Awaitable[WLED]], before: Reading, asked_at: float, port: int
) -> Reading:
    """What it says once it is back, with the settings for port."""
    still_on: Reading | None = None
    while (waited := time.monotonic() - asked_at) < _SECONDS_TO_COME_BACK:
        if still_on is not None and waited > _SECONDS_TO_RESTART:
            break
        await asyncio.sleep(_SECONDS_BETWEEN_LOOKS)
        try:
            reading = await read(await find())
        except WLEDNoAnswer:
            still_on = None
            continue
        except UnknownSettings as error:
            raise NotReady(error.told(port)) from error
        if reading.is_another_than(before.mac):
            raise NotReady(ANOTHER_WLED())
        # Less by more than the seconds that both round.
        if reading.uptime >= before.uptime + (time.monotonic() - asked_at) - 2:
            still_on = reading
            continue
        if not reading.receives_on(port):
            raise NotReady(
                Message(
                    "wled_restarted_without_settings",
                    "The WLED has restarted without the new settings. Try again.",
                )
            )
        return reading
    if still_on is None:
        is_only_restarted = before.receives_on(port)
        raise NotSeenAgain(
            NOT_BACK() if is_only_restarted else NOT_SEEN_SINCE_SETTINGS()
        )
    if still_on.receives_on(port):
        raise NotRestarted(NEEDS_RESTART())
    raise NotReady(
        Message(
            "wled_did_not_take_settings",
            "The WLED didn't apply the settings. Try again.",
        )
    )


def _different(before: object, after: object, place: str = "") -> Iterator[str]:
    """The places of the settings that are not the same. One that before lacks is new:
    WLED 0.14 and 0.15 answer with their file, and that can be from an older version."""
    if isinstance(before, dict) and isinstance(after, dict):
        for name in before:
            inner = f"{place}.{name}" if place else name
            if name not in after:
                yield inner
            else:
                yield from _different(before[name], after[name], inner)
    elif isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            yield place
        for one_before, one_after in zip(before, after, strict=False):
            yield from _different(one_before, one_after, place)
    elif isinstance(before, float) and isinstance(after, float):
        # WLED has numbers of 32 bits, and writes 0.1 as 0.100000001.
        if not math.isclose(before, after, rel_tol=1e-6):
            yield place
    elif before != after:
        yield place
