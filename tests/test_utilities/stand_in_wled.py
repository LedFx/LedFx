"""A WLED on loopback: its JSON API and the settings page of its usermods, as cfg.cpp,
set.cpp, xml.cpp and AudioReactive of WLED 0.14.4, 0.15.4, 16.0.1 and 16.1.0 answer.

As in WLED, the page sets the usermods and the pins of I2C and SPI from what is sent,
also where that is wrong or missing. What was saved is stored a moment later. It takes
no write to json/cfg, as WLED would set much of what that leaves out anew.
"""

import asyncio
import copy
import re
import struct
import time
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
)
from contextlib import asynccontextmanager
from typing import Literal, NotRequired, TypedDict, cast

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from pydantic import JsonValue

from ledfx.utils import WLED, Form

Gamma = TypedDict("Gamma", {"bri": float, "col": float, "val": float})
Light = TypedDict("Light", {"gc": Gamma, "tr": dict[str, int]})
Led = TypedDict(
    "Led", {"total": int, "fps": int, "rgbwm": int, "ins": list[dict[str, int]]}
)
Buses = TypedDict("Buses", {"i2c-pin": list[int], "spi-pin": list[int]})
Hardware = TypedDict("Hardware", {"led": Led, "if": Buses})
Sync = TypedDict("Sync", {"port": int, "mode": int})


AudioReactive = TypedDict(
    "AudioReactive",
    {
        "enabled": bool,
        "add-palettes": bool,
        "analogmic": dict[str, int],
        "digitalmic": dict[str, int | list[int]],
        "config": dict[str, int],
        "frequency": dict[str, int],
        "dynamics": dict[str, bool | int],
        "sync": Sync,
    },
)


class Usermods(TypedDict):
    AudioReactive: NotRequired[AudioReactive]
    Temperature: dict[str, JsonValue]


class WledSettings(TypedDict):
    """Some of WLED's json/cfg."""

    id: dict[str, str]
    nw: dict[str, list[str]]
    hw: Hardware
    light: Light
    um: Usermods


def _new_settings() -> WledSettings:
    return {
        "id": {"name": "Shelf"},
        "nw": {"linked_remote": ["a1b2c3d4e5f6"]},
        "hw": {
            "led": {
                "total": 60,
                "fps": 60,
                "rgbwm": 3,
                "ins": [{"start": 0, "len": 60}],
            },
            "if": {"i2c-pin": [21, 22], "spi-pin": [23, 18, 19]},
        },
        "light": {"gc": {"bri": 1.0, "col": 2.2, "val": 2.2}, "tr": {"dur": 7}},
        "um": {
            "AudioReactive": {
                "enabled": False,
                "add-palettes": True,
                "analogmic": {"pin": -1},
                "digitalmic": {"type": 1, "pin": [32, 15, 14, -1]},
                "config": {"squelch": 10, "gain": 60, "AGC": 1},
                "frequency": {"scale": 3},
                "dynamics": {"limiter": False, "rise": 80, "fall": 1400},
                "sync": {"port": 11988, "mode": 0},
            },
            "Temperature": {
                "enabled": True,
                "pin": [18, -1],
                "read-interval-s": 0.5,
                "topic": "Küche & Bad=1, false",
                "note": "",
                "limits": {"low": -4.25, "high": 30, "warn": False, "unit": "°C"},
            },
        },
    }


class Segment(TypedDict):
    id: int
    n: NotRequired[str]
    on: bool
    fx: int
    sx: int
    ix: int
    pal: int
    col: list[list[int]]
    start: int
    stop: int
    startY: NotRequired[int]
    stopY: NotRequired[int]


class State(TypedDict):
    on: bool
    bri: int
    ps: int
    pl: int
    seg: list[Segment]


# A few of WLED's own, with what it says of them in json/fxdata.
EFFECTS = (
    "Solid",
    "Blink@!,Duty cycle;!,!;!;01",
    "RSVD",
    "Hiphotic@X scale,Y scale,,,Speed;!;!;2",
    "Gravcenter@Rate of fall,Sensitivity;!,!;!;12v;ix=128,m12=2,si=0",
    "GEQ@Fade speed,Ripple decay,# of bands,,,Color bars;!,,Peaks;!;2f;c1=255",
    "Rocktaves@;!,!;!;1f;m12=1,si=0",
    "Drip@Gravity,# of drips;!,!;!;;m12=1",
    "-",
    "RSVD 2",
)


def _new_state() -> State:
    first: Segment = {
        "id": 0,
        "n": "",
        "on": True,
        "fx": 0,
        "sx": 128,
        "ix": 128,
        "pal": 0,
        "col": [[255, 160, 0], [0, 0, 0], [0, 0, 0]],
        "start": 0,
        "stop": 40,
    }
    named: Segment = {
        "id": 2,
        "n": "Edge",
        "on": False,
        "fx": 1,
        "sx": 90,
        "ix": 30,
        "pal": 6,
        "col": [[0, 0, 255], [0, 255, 0], [0, 0, 0]],
        "start": 40,
        "stop": 60,
    }
    return {"on": True, "bri": 40, "ps": 3, "pl": -1, "seg": [first, named]}


class StandInWled:
    def __init__(self, version: str = "0.15.4") -> None:
        self.version = version
        self.settings = _new_settings()
        self.chip = "esp32"
        self.has_pin = False
        self.is_in_another_network = False
        self.is_there = True
        self.gets_sound = False
        self.is_busy = False  # it answers that it has saved, and takes nothing
        self.ignores_restart = False
        self.address = "127.0.0.1"  # nobody answers at another
        self.seconds_away = 0.1  # until it is in its network again
        self.loses_its_answer = False  # to the save
        # To GET: as it should, that it is busy, or cut in the middle.
        self.next_answers: list[Literal["good", "busy", "half"]] = []
        self.requests: list[str] = []  # the path of each
        self.restarts = 0
        self.written: list[Form] = []
        self.changes_by_itself: dict[str, object] = {}  # with the next write
        # As WLED has them: name@sliders;colors;palette;flags
        self.effects = list(EFFECTS)
        self.state = _new_state()
        self.with_a_choice: Literal[
            "takes", "ignores", "has no segments", "has strips only"
        ] = "takes"
        self.state_writes: list[dict[str, JsonValue]] = []
        self.mac = "aabbccddeeff"
        self.uptime = 5000  # when it started
        self._started_at = time.monotonic()
        self._stored = copy.deepcopy(self.settings)

    @property
    def audio(self) -> AudioReactive:
        return self.settings["um"]["AudioReactive"]

    def set_audio(self, *, enabled: bool, mode: int, port: int) -> None:
        """As somebody does it in WLED."""
        self.audio["enabled"] = enabled
        self.audio["sync"] = {"port": port, "mode": mode}
        self._stored = copy.deepcopy(self.settings)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._gone_while_it_restarts])
        app.router.add_get("/json/info", self._info)
        app.router.add_get("/json/cfg", self._get_settings)
        app.router.add_get("/settings/s.js", self._page_script)
        app.router.add_post("/settings/um", self._save_page)
        app.router.add_get("/json/effects", self._effect_names)
        app.router.add_get("/json/fxdata", self._effect_data)
        app.router.add_get("/json/state", self._get_state)
        app.router.add_post("/json/state", self._write_state)
        return app

    @web.middleware
    async def _gone_while_it_restarts(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> web.StreamResponse:
        self.requests.append(request.path)
        if not self.is_there:
            assert request.transport is not None
            request.transport.close()
        if request.method == "GET" and self.next_answers:
            next_one = self.next_answers.pop(0)
            if next_one == "busy":
                return web.Response(status=503)
            if next_one == "good":
                return await handler(request)
            whole = await handler(request)
            assert isinstance(whole, web.Response)
            assert whole.text is not None
            return web.Response(text=whole.text[:40])
        return await handler(request)

    async def _info(self, request: web.Request) -> web.Response:
        state = " - receiving" if self.gets_sound else " - idle"
        uptime = self.uptime + int(time.monotonic() - self._started_at)
        said = {"Audio Source": ["UDP sound sync", state]}
        return web.json_response(
            {
                "ver": self.version,
                "brand": "WLED",
                "arch": self.chip,
                "mac": self.mac,
                "uptime": uptime,
                "leds": {"count": 60, "fps": 60, "rgbw": False},
                "u": said,
            }
        )

    async def _get_settings(self, request: web.Request) -> web.Response:
        # Before 16 it answers with its file.
        is_file = self.version.startswith("0.")
        return web.json_response(self._stored if is_file else self.settings)

    def _pins(self) -> dict[str, int]:
        buses = self.settings["hw"]["if"]
        return dict(
            zip(
                ("SDA", "SCL", "MOSI", "SCLK", "MISO"),
                (*buses["i2c-pin"], *buses["spi-pin"]),
                strict=True,
            )
        )

    async def _page_script(self, request: web.Request) -> web.Response:
        assert request.query["p"] == "8"
        if self.has_pin:
            return web.Response(text="alert('PIN incorrect.');", status=401)
        filled_in = [f"d.Sf.{name}.value={pin};" for name, pin in self._pins().items()]
        own = [f"addInfo('{name}','{pin}');" for name, pin in OWN_SPI_PINS.items()]
        return web.Response(
            text=f"function GetV(){{var d=document;{''.join(filled_in + own)}}}"
        )

    async def _save_page(self, request: web.Request) -> web.Response:
        sent = [(name, str(value)) for name, value in (await request.post()).items()]
        if request.headers.keys() & {"Origin", "Referer"}:
            # WLED 16.1 looks where a browser comes from. LedFx is none.
            return web.Response(text="Cross-site request blocked.", status=403)
        if self.has_pin or self.is_in_another_network:
            return web.Response(text="Access Denied", status=401)
        if self.is_busy:
            return web.Response(text="Usermods settings saved.")
        self.written.append(sent)
        form = dict(sent)
        pins = {name: _whole(form.get(name) or "-1") for name in self._pins()}
        if self.chip == "esp8266":
            pins |= {name: pin for name, pin in OWN_SPI_PINS.items() if pins[name] >= 0}
        self.settings["hw"]["if"] = {
            "i2c-pin": [pins["SDA"], pins["SCL"]],
            "spi-pin": [pins["MOSI"], pins["SCLK"], pins["MISO"]],
        }
        self.settings["um"] = cast("Usermods", _usermods_in(sent))
        _merge(cast("dict[str, object]", self.settings), self.changes_by_itself)
        if "RBT" in form:
            self._store()
            self._restart_soon()
        else:
            asyncio.get_running_loop().call_later(0.03, self._store)
        if self.loses_its_answer:
            assert request.transport is not None
            request.transport.close()
        return web.Response(text="Usermods settings saved.")

    def _store(self) -> None:
        self._stored = copy.deepcopy(self.settings)

    async def _effect_names(self, request: web.Request) -> web.Response:
        return web.json_response([effect.partition("@")[0] for effect in self.effects])

    async def _effect_data(self, request: web.Request) -> web.Response:
        return web.json_response([effect.partition("@")[2] for effect in self.effects])

    async def _get_state(self, request: web.Request) -> web.Response:
        return web.json_response(self.state)

    async def _write_state(self, request: web.Request) -> web.Response:
        sent = await request.json()
        self.state_writes.append(sent)
        if "rb" in sent:
            self._restart_soon()
        if self.with_a_choice == "has no segments":
            self.state["seg"] = []
        for segment in self.state["seg"]:
            if self.with_a_choice == "has strips only":
                segment["stopY"] = 1
            if self.with_a_choice == "ignores":
                continue
            if "seg" in sent and segment["id"] == sent["seg"]["id"]:
                self._show(segment, sent["seg"])
                self.state["pl"] = self.state["ps"] = -1
        return web.json_response({"success": True})

    def _show(self, segment: Segment, sent: Mapping[str, object]) -> None:
        """As WLED's Segment::setMode, with some of the sliders."""
        effect = sent["fx"]
        assert isinstance(effect, int)
        if effect == segment["fx"]:
            return
        segment["fx"] = effect
        if sent.get("fxdef"):
            brings = dict(re.findall(r"(\w+)=(\d+)", self.effects[effect]))
            segment["sx"] = int(brings.get("sx", 128))
            segment["ix"] = int(brings.get("ix", 128))
            segment["pal"] = int(brings.get("pal", segment["pal"]))

    def _restart_soon(self) -> None:
        """It answers a little longer."""
        if not self.ignores_restart:
            asyncio.get_running_loop().call_later(0.05, self._restart)

    def _restart(self) -> None:
        self.restarts += 1
        self.is_there = False
        self.settings = copy.deepcopy(self._stored)
        asyncio.get_running_loop().call_later(self.seconds_away, self._come_back)

    def _come_back(self) -> None:
        self.is_there = True
        self.uptime = 0
        self._started_at = time.monotonic()


# Of an ESP8266, which can use no others.
OWN_SPI_PINS = {"MOSI": 13, "MISO": 12, "SCLK": 14}


def _usermods_in(form: Iterable[tuple[str, str]]) -> dict[str, dict[str, JsonValue]]:
    """What handleSettingsSet makes of the page's fields."""
    usermods: dict[str, dict[str, JsonValue]] = {}
    for field, value in form:
        usermod, colon, name = field.partition(":")
        if not usermod or not colon:
            continue
        settings = usermods.setdefault(usermod, {})
        group, colon, inner_name = name.partition(":")
        if group and colon:
            inner = settings.setdefault(group, {})
            assert isinstance(inner, dict)
            settings, name = inner, inner_name
        known = settings.get(name)
        if name.endswith("[]"):
            numbers = settings.setdefault(name.replace("[]", ""), [])
            assert isinstance(numbers, list)
            numbers.append(_number(value))
        elif known is None:  # the field that tells the type
            settings[name] = False if value == "false" else value
        elif isinstance(known, bool):
            settings[name] = True
        elif known == "number":
            settings[name] = _number(value)
        elif known == "int":
            settings[name] = _whole(value)
        else:
            settings[name] = value
    return usermods


def _number(value: str) -> int | float:
    """A float has 32 bits."""
    value = value.replace(",", ".")
    if "." not in value:
        return _whole(value)
    [as_kept] = struct.unpack("f", struct.pack("f", float(value)))
    return as_kept


def _whole(value: str) -> int:
    """As toInt() of an Arduino: 32 bits, and 0 for what is no number."""
    digits = re.match(r"-?\d+", value)
    return max(-(2**31), min(int(digits[0]), 2**31 - 1)) if digits else 0


def _merge(settings: dict[str, object], sent: dict[str, object]) -> None:
    for name, value in sent.items():
        inner = settings.get(name)
        if isinstance(value, dict) and isinstance(inner, dict):
            _merge(inner, value)
        else:
            settings[name] = value


@asynccontextmanager
async def on_loopback(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[None, None]:
    """It answers at its address for LedFx, which asks at port 80. Nothing else gets a
    request: at another address on loopback nobody answers, and any other is an error."""
    real_http = WLED._http
    async with TestServer(wled.app(), host="127.0.0.1") as server:

        async def http(
            method: str,
            url: str,
            timeout: float,
            sent: Mapping[str, object] | None = None,
            form: Form | None = None,
        ) -> tuple[int, bytes]:
            host, endpoint = url.removeprefix("http://").split("/", maxsplit=1)
            assert host.startswith("127."), f"{url} is not on loopback"
            if host != wled.address:
                raise aiohttp.ClientError("nobody is there")
            return await real_http(
                method, str(server.make_url(f"/{endpoint}")), timeout, sent, form
            )

        monkeypatch.setattr(WLED, "_http", staticmethod(http))
        yield
