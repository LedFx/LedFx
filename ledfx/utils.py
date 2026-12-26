import builtins
import importlib
import importlib.util
import io
import ipaddress
import json
import logging
import math
import os
import pkgutil
import re
import socket
import sys
import time
import timeit
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC
from collections import deque
from collections.abc import Mapping
from contextlib import suppress
from functools import lru_cache
from http.client import HTTPException, IncompleteRead
from importlib import metadata
from platform import (
    processor,
    python_build,
    python_implementation,
    python_version,
    release,
    system,
)

# from asyncio import coroutines, ensure_future
from typing import TYPE_CHECKING, ClassVar, Generic, NamedTuple, TypeVar, cast

import aiohttp
import numpy as np
import psutil
from dotenv import load_dotenv
from PIL import Image, ImageFile, ImageFont

from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.errors import Invalid, LedFxError, NotReady, RefusedConfig
from ledfx.libraries.cache import ImageCache
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message, Sentence
from ledfx.names import stored_name_and_id
from ledfx.utilities.security_utils import (
    DOWNLOAD_TIMEOUT,
    MAX_IMAGE_SIZE_BYTES,
    DownloadTooLarge,
    Server,
    TooManyScans,
    build_browser_request,
    error_for_log,
    is_allowed_image_extension,
    refuse_too_many_scans,
    resolve_safe_path_in_directory,
    safe_urlopen_within,
    url_for_log,
    validate_image_mime_type,
    validate_local_path,
    validate_pil_image,
    validate_url_safety,
)

if TYPE_CHECKING:
    from ledfx.configuration.lenient import Quarantine
    from ledfx.configuration.models import DeviceEntry, EffectEntry, IntegrationEntry
    from ledfx.configuration.plugin import PluginConfig

# from asyncio import coroutines, ensure_future


_LOGGER = logging.getLogger(__name__)


# perf_counter is high resolution everywhere, and since 3.11 sleep on
# windows is perf based too (monotonic still reports ~15ms there)
clock_source = "perf_counter"


def calc_available_fps():
    """
    Calculates the available frames per second (FPS) based on the sleep resolution of the clock source.

    Returns:
            dict: A dictionary where the keys represent the FPS and the values represent the corresponding multiplier.
    """
    sleep_res = time.get_clock_info(clock_source).resolution

    if sleep_res < 0.001:
        mult = int(0.001 / sleep_res)
    else:
        mult = 1

    max_fps_target = 126
    min_fps_target = 10

    max_fps_ticks = np.ceil((1 / max_fps_target) / (sleep_res * mult)).astype(int)
    min_fps_ticks = np.ceil((1 / min_fps_target) / (sleep_res * mult)).astype(int)
    tick_range = reversed(range(max_fps_ticks, min_fps_ticks))
    return {int(1 / (sleep_res * mult * i)): i * mult for i in tick_range}


AVAILABLE_FPS = calc_available_fps()


@lru_cache(maxsize=32)
def fps_to_sleep_interval(fps):
    """
    Converts frames per second (fps) to a sleep interval in seconds.

    Args:
            fps (float): The desired frames per second.

    Returns:
            float: The sleep interval in seconds.
    """
    sleep_res = time.get_clock_info(clock_source).resolution
    sleep_ticks = next(
        (t for f, t in AVAILABLE_FPS.items() if f >= fps),
        list(AVAILABLE_FPS.values())[-1],
    )
    return max(0.001, sleep_res * (sleep_ticks - 1))


def _outbound_ip() -> str:
    """This computer's IPv4 address on the network that leads to the internet.

    Raises:
        OSError: If no network does.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        # No packets are sent; connect selects the outbound interface.
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]


def get_local_ip():
    """Uses a socket to find the first non-loopback ip address

    Returns:
        string: Either the first non-loopback ip address or hostname, or localhost
    """
    try:
        return _outbound_ip()
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except socket.gaierror:
            return "127.0.0.1"


# The broadcast address of whichever network a packet leaves on.
LIMITED_BROADCAST = "255.255.255.255"
# What a computer calls itself.
LOOPBACK = ipaddress.IPv4Network("127.0.0.0/8")


def check_if_ip_is_broadcast(thisip: str) -> bool:
    """
    Check if provided IP is the broadcast address of
    one of the network interfaces, or 255.255.255.255,
    which is every network's

    Each interface's broadcast address is worked out from its address and
    netmask, so the answer is the same on every OS: psutil reports none on
    Windows. A broadcast address the OS reports counts too.

    Returns:
        True if IP is a broadcast address, False otherwise.

    """
    if thisip == LIMITED_BROADCAST:
        return True
    try:
        interfaces = psutil.net_if_addrs()
    except (OSError, RuntimeError) as e:  # psutil raises RuntimeError on Windows
        _LOGGER.warning("Unable to check if ip is a broadcast address: %s", e)
        return False

    for addresses in interfaces.values():
        for address in addresses:
            if address.family != socket.AF_INET:
                continue
            if address.broadcast == thisip:
                return True
            # A point-to-point link names its peer and has no broadcast.
            if address.ptp is not None:
                continue
            if subnet_broadcast(address.address, address.netmask) == thisip:
                return True
    return False


def subnet_broadcast(address: str, netmask: str | None) -> str | None:
    """The broadcast address of the IPv4 subnet address is on, or None when
    it has none: no netmask, a loopback, a /31 or /32 (point-to-point) or an
    address or netmask that does not parse."""
    if netmask is None:
        return None
    try:
        network = ipaddress.IPv4Interface(f"{address}/{netmask}").network
    except ValueError:
        return None
    if network.is_loopback or network.prefixlen >= 31:
        return None
    return str(network.broadcast_address)


def own_networks() -> list[ipaddress.IPv4Interface]:
    """This computer's own address on each IPv4 network it is on. Not those
    without a broadcast address: loopback and point-to-point links."""
    return [
        ipaddress.IPv4Interface(f"{own.address}/{own.netmask}")
        for own in _own_addresses()
        if not own.is_point_to_point
        and subnet_broadcast(own.address, own.netmask) is not None
    ]


def is_this_computer(address: ipaddress.IPv4Address) -> bool:
    """Whether it is one of this computer's own addresses."""
    return address in LOOPBACK or any(
        str(address) == own.address for own in _own_addresses()
    )


class _OwnAddress(NamedTuple):
    address: str
    netmask: str | None
    is_point_to_point: bool


def _own_addresses() -> list[_OwnAddress]:
    """This computer's IPv4 addresses."""
    try:
        interfaces = psutil.net_if_addrs()
    except (OSError, RuntimeError) as e:  # psutil raises RuntimeError on Windows
        _LOGGER.warning("Unable to list this computer's networks: %s", e)
        return []
    return [
        _OwnAddress(address.address, address.netmask, address.ptp is not None)
        for addresses in interfaces.values()
        for address in addresses
        if address.family == socket.AF_INET
    ]


# Seconds to wait for a WLED's JSON API: an ESP8266 on a busy network can
# take over a second to answer.
WLED_INFO_TIMEOUT_S = 3.0
# The limits on a whole answer: whatever answers there can send without end, a
# little at a time. aiohttp may allow up to a second more.
WLED_ANSWER_LIMIT_S = 5.0
WLED_ANSWER_LIMIT_BYTES = 1024 * 1024


class WLEDNoAnswer(ValueError):
    """The WLED did not answer, or not in time."""


class WLEDRefused(ValueError):
    """The WLED answered with an HTTP error, of this status."""

    def __init__(self, msg: str, status: int) -> None:
        super().__init__(msg)
        self.status = status


# The fields of a web page's form, in its order. One can come twice.
Form = list[tuple[str, str]]


class WLED:
    """
    A collection of WLED helper functions
    """

    def __init__(self, ip_address):
        self.ip_address = ip_address

    @staticmethod
    async def _http(
        method: str,
        url: str,
        timeout: float,
        sent: Mapping[str, object] | None = None,
        form: Form | None = None,
    ) -> tuple[int, bytes]:
        """The status and body that url answers. timeout is for each wait, and
        WLED_ANSWER_LIMIT_S for all of it. sent goes along as JSON, form as a browser
        sends a page's form."""
        limits = aiohttp.ClientTimeout(
            total=WLED_ANSWER_LIMIT_S, sock_connect=timeout, sock_read=timeout
        )
        async with (
            aiohttp.ClientSession(timeout=limits) as session,
            session.request(method, url, json=sent, data=form) as response,
        ):
            body = bytearray()
            async for chunk in response.content.iter_any():
                body += chunk
                if len(body) > WLED_ANSWER_LIMIT_BYTES:
                    raise aiohttp.ClientPayloadError("the answer is too long")
            return response.status, bytes(body)

    @staticmethod
    async def _wled_request(
        method: str,
        ip_address: str,
        endpoint: str,
        timeout: float = 0.5,
        sent: Mapping[str, object] | None = None,
        form: Form | None = None,
    ) -> bytes:
        """What the WLED answers. Raises WLEDNoAnswer if it does not, and
        WLEDRefused if it refuses: both are ValueErrors."""
        url = f"http://{ip_address}/{endpoint}"

        try:
            status, body = await WLED._http(method, url, timeout, sent, form)
        except (aiohttp.ClientError, TimeoutError):
            # Without a cause: aiohttp's own error says no more than this one.
            msg = f"WLED {ip_address}: Failed to connect"
            raise WLEDNoAnswer(msg) from None

        if status >= 400:
            msg = f"WLED {ip_address}: API Error - {status}"
            raise WLEDRefused(msg, status)

        return body

    async def _read_json(self, endpoint: str, timeout: float = 0.5):
        """The JSON that the WLED has at endpoint. Raises ValueError if it does
        not answer, or with something else."""
        body = await WLED._wled_request("GET", self.ip_address, endpoint, timeout)
        # WLED cuts a name at 32 bytes, also within a character: that must not
        # cost the whole answer.
        text = body.decode("utf-8-sig", errors="replace")
        try:
            return json.loads(text)
        except RecursionError as error:
            msg = f"WLED {self.ip_address}: its JSON is nested too deeply"
            raise ValueError(msg) from error

    async def get_config(self):
        """
            Uses a JSON API call to determine if the device is WLED or WLED compatible
            and return its config.
            As of WLED 0.15 brand is now being used to indicate specific variants of WLED
            The brand field can no longer be depended on to indicate a compatible device
            We now only check that brand exists as a field in the config
        Returns:
            config: dict, with all wled configuration info
        """
        _LOGGER.info("WLED %s: Attempting to contact device...", self.ip_address)
        # Read here, so a test can shorten it.
        wled_config = await self._read_json("json/info", timeout=WLED_INFO_TIMEOUT_S)

        if "brand" not in wled_config:
            raise RefusedConfig(
                Message(
                    "device_not_wled",
                    "WLED {address}: Device is not WLED compatible",
                    address=self.ip_address,
                ),
                setting="ip_address",
            )

        _LOGGER.info(
            "WLED compatible device brand:%s at %s configuration received",
            wled_config["brand"],
            self.ip_address,
        )

        return wled_config

    async def get_info(self) -> object:
        """What the WLED says of itself, as it sent it. Raises ValueError if it
        does not answer, or not with JSON."""
        return await self._read_json("json/info", timeout=WLED_INFO_TIMEOUT_S)

    async def get_settings(self) -> object:
        """All its settings, without its passwords. Raises as get_info does."""
        return await self._read_json("json/cfg", timeout=WLED_INFO_TIMEOUT_S)

    async def get_usermods_page_script(self) -> str:
        """What fills in the pins on WLED's own page of its usermods. Raises
        WLEDNoAnswer, and WLEDRefused with 401 while a PIN locks its settings."""
        endpoint = "settings/s.js?p=8"
        body = await WLED._wled_request(
            "GET", self.ip_address, endpoint, WLED_INFO_TIMEOUT_S
        )
        return body.decode("utf-8", errors="replace")

    async def save_usermods_page(self, form: Form) -> None:
        """What the Save button of that page does. WLED takes a usermod's setting that
        form leaves out as one to set anew: see ledfx.wled_audio_reactive. Raises
        WLEDNoAnswer and WLEDRefused."""
        await WLED._wled_request(
            "POST", self.ip_address, "settings/um", WLED_INFO_TIMEOUT_S, form=form
        )

    async def restart(self) -> None:
        """Raises WLEDNoAnswer and WLEDRefused."""
        await WLED._wled_request(
            "POST", self.ip_address, "json/state", WLED_INFO_TIMEOUT_S, {"rb": True}
        )

    async def get_effect_names(self) -> object:
        """Of each effect that it draws itself, at the place that is its number. Raises
        as get_info does."""
        return await self._read_json("json/effects", timeout=WLED_INFO_TIMEOUT_S)

    async def get_effect_data(self) -> object:
        """What each of them needs and follows, in the same order. Raises as get_info
        does."""
        # WLED 16.0 (respondModeData) sends as many texts at a time as there is room for,
        # and ends its answer early when there is room for none. A real one did so with
        # one answer in eight, and with one in four while it was busy.
        for _ in range(4):
            with suppress(json.JSONDecodeError):
                return await self._read_json("json/fxdata", WLED_INFO_TIMEOUT_S)
        return await self._read_json("json/fxdata", WLED_INFO_TIMEOUT_S)

    async def get_whole_state(self) -> object:
        """What it shows, as it sent it. Raises as get_info does."""
        return await self._read_json("json/state", timeout=WLED_INFO_TIMEOUT_S)

    async def choose_effect(self, segment_id: int, effect_id: int) -> None:
        """For one segment, with the settings that the effect comes with (fxdef). The WLED
        doesn't pass this change on to others. Raises WLEDNoAnswer and WLEDRefused."""
        segment = {"id": segment_id, "fx": effect_id, "fxdef": True}
        state = {"seg": segment, "udpn": {"nn": True}}
        await WLED._wled_request(
            "POST", self.ip_address, "json/state", WLED_INFO_TIMEOUT_S, state
        )

    async def get_nodes(self):
        """
            Uses a JSON API call to pull WLED nodes from the known WLED instance
        Returns:
            nodes: dict, with all wled nodes info
        """
        _LOGGER.info("WLED %s: Attempting to get nodes...", self.ip_address)
        wled_nodes = await self._read_json("json/nodes")

        _LOGGER.debug("WLED %s: Received config %s", self.ip_address, wled_nodes)

        return wled_nodes

    async def get_state(self):
        """
            Uses a JSON API call to determine the full WLED device state

        Returns:
            state, dict. Full device state
        """
        return await self._read_json("json/state")

    async def get_power_state(self):
        """
            Uses a JSON API call to determine the WLED device power state (on/off)

        Args:
            ip_address (string): The device IP to be queried
        Returns:
            boolean: True is "On", False is "Off"
        """
        return (await self.get_state())["on"]

    async def get_segments(self):
        """
            Uses a JSON API call to determine the WLED segment setup

        Args:
            ip_address (string): The device IP to be queried
        Returns:
            dict: array of segments
        """
        res = await self._read_json("json/state", WLED_INFO_TIMEOUT_S)
        return res["seg"]


def read_ledfx_dotenv():
    """
    Loads the environment variables from the ledfx.env file.

    In normal development, this does not exist and thus does nothing.

    During the CI build and release process, the ledfx.env file is created and populated with:

    IS_RELEASE = [true|false]
    GITHUB_SHA = [commit hash]

    It is then packaged in the ledfx folder for distribution.

    If the code is running from a frozen executable, it loads the .env file from the executable's directory.
    Otherwise, it loads the .env file from the parent directory of the current script.


    """
    extDataDir = os.path.dirname(os.path.realpath(__file__))

    if currently_frozen():
        extDataDir = sys._MEIPASS
        path_to_load = os.path.join(extDataDir, "ledfx.env")
    else:
        parent_dir = os.path.dirname(extDataDir)
        path_to_load = os.path.join(parent_dir, "ledfx.env")
    if os.path.exists(path_to_load):
        load_dotenv(dotenv_path=path_to_load)
        _LOGGER.debug("Loaded dotenv from %s", path_to_load)


def currently_frozen():
    """Checks to see if running in a frozen environment such as pyinstaller created binaries
    Args:
        Nil

    Returns:
        boolean
    """
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


# The files that Docker and Podman put into each container.
CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv")


def runs_in_container() -> bool:
    """Whether LedFx runs in a container of Docker, Podman or Kubernetes."""
    return "KUBERNETES_SERVICE_HOST" in os.environ or any(
        # A marker that can't be looked at (os.path.exists is False then)
        # doesn't make the answer fail.
        os.path.exists(marker)
        for marker in CONTAINER_MARKERS
    )


def get_icon_path(icon_filename) -> str:
    """
    Returns fully qualified path for the tray icon
    Assumes that the file is within ledfx_assets folder


    Parameters:
        icon_filename(str): the filename of the icon

    Returns:
            icon_location(str): fully qualified path
    """

    icon_location = os.path.normpath(os.path.join(LEDFX_ASSETS_PATH, icon_filename))

    if not os.path.isfile(icon_location):
        _LOGGER.error("No icon found at %s", icon_location)

    return icon_location


def finite_number(value: object) -> int | float | None:
    """value when it is a number that JSON can hold, or None: for what v1 stored
    without a check, which may also be NaN."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return value if abs(value) <= sys.float_info.max else None


def generate_title(id):
    """
    Converts an id to a more human readable title.

    Args:
            id (str): The id to be converted.

    Returns:
            str: The human readable title.

    """
    return re.sub("[^a-zA-Z0-9]", " ", id).title()


class MadeTitle(str):
    """A title that was made from a setting's name, as nobody wrote one. v2 shows
    plain_title in its place."""


# How a word of a setting's name is written in its title, where that isn't as it is.
_WORDS_IN_TITLES = {
    "addr": "address",
    "api": "API",
    "avg": "average",
    "baudrate": "baud rate",
    "bg": "background",
    "clientkey": "client key",
    "cols": "columns",
    "com": "COM",
    "cpu": "CPU",
    "dmx": "DMX",
    "flac": "FLAC",
    "fps": "FPS",
    "gif": "GIF",
    "github": "GitHub",
    "gpio": "GPIO",
    "grad": "gradient",
    "id": "ID",
    "ids": "IDs",
    "ip": "IP",
    "led": "LED",
    "lifx": "LIFX",
    "mb": "(MB)",
    "ms": "(ms)",
    "openrgb": "OpenRGB",
    "osc": "OSC",
    "percent": "(%)",
    "rgb": "RGB",
    "s": "(seconds)",
    "sec": "second",
    "secs": "(seconds)",
    "sendspin": "Sendspin",
    "sha": "SHA",
    "snapcast": "Snapcast",
    "spi": "SPI",
    "udp": "UDP",
    "url": "URL",
    "venue": "pads",
    "venues": "pads",
    "virtual": "light",
    "virtuals": "lights",
    "wled": "WLED",
}


# The title of a setting whose name says too little, or something else, by its name.
_TITLES = {
    "across": "Horizontal offset (pixels)",
    "bridge_id": "Bridge ID",
    "center_horizontal": "Horizontal shift",
    "center_vertical": "Vertical shift",
    "chop": "Chop speed",
    "cpu_secs": "Measure the CPU over (seconds)",
    "debug_asyncio": "Debug mode of asyncio",
    "deep_diag": "Draw diagnostics on the light",
    "diag": "Log how long drawing takes",
    "dmx_address_start": "DMX start address",
    "down": "Vertical offset (pixels)",
    "drop_secs": "Time to fall (seconds)",
    "dump": "Show a frame on LedFx's computer",
    "gif_fps": "Frames per second",
    "hardware_id": "Hardware ID",
    "host": "Address",
    "ignored_found": "Found devices to ignore",
    "instance_id": "ID of this LedFx",
    "is_device": "Light of the device",
    "max_vs_mean": "Loudest value, not the average",
    "option_1": "Extra movement",
    "part_of": "Part of the device",
    "peak_percent": "Size of the peak marks",
    "post_amble": "Bytes after the LEDs",
    "pre_amble": "Bytes before the LEDs",
    "run_seconds": "Shortest time to fall (seconds)",
    "scene_midiactivate": "MIDI trigger of the scene",
    "scene_payload": "What to send to the URL",
    "scene_puturl": "URL to call with the scene",
    "server_url": "Address",
    "speed_option_1": "Scroll speed",
    "test": "Show a test pattern",
    "value_option_1": "Time per word",
}


def plain_title(name: str) -> str:
    """The title of a setting that has none of its own, in sentence case: "Flip
    horizontal" for flip_horizontal. What an id names is enough: "Scene" for scene_id,
    "Scenes" for scene_ids. generate_title makes v1's."""
    if name in _TITLES:
        return _TITLES[name]
    words = [_WORDS_IN_TITLES.get(word, word) for word in name.lower().split("_")]
    if len(words) > 1 and words[-1] == "ID":
        words.pop()
    elif len(words) > 1 and words[-1] == "IDs":
        words.pop()
        words[-1] = re.sub("y$", "ie", words[-1]).removesuffix("s") + "s"
    title = " ".join(words)
    return title[:1].upper() + title[1:]


# The device id of a segment that is a gap: pixels of the effect that go to
# no device (see ledfx.virtuals.is_gap).
GAP = "gap"


PICTURE_NOT_STORED = Sentence("picture_not_stored", "LedFx could not store {address}")
_NOT_A_PICTURE = Sentence(
    "picture_download_not_readable",
    "This is not a picture that LedFx can read: {address}",
)
START_AFTER_END = Message("pixel_range_start_after_end", "start must not be after end")


def pixel_range_problem(
    pixel_count: int, start: int, end: int
) -> tuple[str, Message, str] | None:
    """What is wrong with a range (inclusive) of a device's pixels: (field,
    reason, reason for v1 and the log), or None."""
    last = pixel_count - 1
    if start > end:
        return "start", START_AFTER_END, str(START_AFTER_END)
    if start < 0 or start > last:
        told = Message(
            "pixel_range_start_outside_device",
            "start must be within the device's LEDs 0..{last}",
            last=last,
        )
        return "start", told, f"start must be within the device's pixels 0..{last}"
    if end > last:
        told = Message(
            "pixel_range_end_outside_device",
            "end must be within the device's LEDs 0..{last}",
            last=last,
        )
        return "end", told, f"end must be within the device's pixels 0..{last}"
    return None


# The kind of object a registry or a RegistryLoader holds: a Device, an Effect and
# so on.
RegistryObject = TypeVar("RegistryObject", bound="BaseRegistry")


class BaseRegistry(ABC):
    """
    Base registry class used for effects and devices. This maintains a
    list of automatically registered base classes and assembles schema
    information

    The prevent registration for classes that are intended to serve as
    base classes (i.e. GradientEffect) add the following declarator:
        @Effect.no_registration
    """

    # By module name, one for each kind (_registry of Device, of Effect ...).
    # builtins.type, since "type" in this class is the property below.
    _registry: ClassVar[dict[str, "builtins.type[BaseRegistry]"]]

    @classmethod
    def config_model(cls) -> "builtins.type[PluginConfig]":
        """The pydantic model for this class's config (its declared ``Config``)."""
        model = getattr(cls, "Config", None)
        if model is None:
            raise TypeError(f"{cls.__name__} declares no Config model")
        return model

    def _set_config_values(self, **changes: object) -> None:
        """Change derived config values (e.g. discovered pixel_count) and persist them."""
        config = self._config.with_values(**changes)
        if config == self._config:
            return  # e.g. WLED re-reporting the same values on every boot
        self._config = config
        self._save_config()

    def _save_config(self) -> None:
        """Write the running config to the plugin's stored entry, and ask
        for the config to be saved. Nothing here: Device, the one plugin
        that changes its own config, writes its entry."""

    def __init_subclass__(cls, **kwargs):
        """Automatically register the class"""
        super().__init_subclass__(**kwargs)

        if not hasattr(cls, "_registry"):
            cls._registry = {}

        name = cls.__module__.split(".")[-1]
        cls._registry[name] = cls

    @classmethod
    def no_registration(self, cls):
        """Clear registration entity based on special declarator"""

        name = cls.__module__.split(".")[-1]
        del cls._registry[name]
        return cls

    @classmethod
    def registry(
        cls: "builtins.type[RegistryObject]",
    ) -> "dict[str, builtins.type[RegistryObject]]":
        """Returns all the subclasses in the registry"""

        # Each kind has a registry of its own: Device's holds devices only.
        return cast("dict[str, builtins.type[RegistryObject]]", cls._registry)

    @property
    def id(self) -> str:
        """Returns the id for the object"""
        return getattr(self, "_id", None)

    @property
    def type(self) -> str:
        """Returns the type for the object"""
        return getattr(self, "_type", None)

    def identify(self, id: str, type: str) -> None:
        """Give a new object its id and its type."""
        self._id = id
        self._type = type


class RegistryLoader(Generic[RegistryObject]):
    """Manages loading of components for a given registry"""

    def __init__(self, ledfx, cls, package):
        self._package = package
        self._cls = cls
        self._objects = {}
        self._object_id = 1

        self._ledfx = ledfx
        self.import_registry(package)

    def import_registry(self, package):
        """
        Imports all the modules in the package thus hydrating
        the registry for the class
        """

        found = self.discover_modules(package)
        _LOGGER.debug("Importing %s modules from %s", len(found), package)
        for name in found:
            try:
                importlib.import_module(name)
            except ModuleNotFoundError as e:
                _LOGGER.warning("Failed to import %s from %s: %s", name, package, e)
        _LOGGER.debug("Finished importing from %s", package)

    def discover_modules(self, package):
        """Discovers all modules in the package"""
        module = importlib.import_module(package)

        found = []
        for _, name, _ in pkgutil.iter_modules(module.__path__, package + "."):
            found.append(name)

        return found

    def __iter__(self):
        return iter(self._objects)

    def types(self):
        """Returns all the type strings in the registry"""
        return list(self._cls.registry().keys())

    def classes(self):
        """Returns all the classes in the registry"""
        return self._cls.registry()

    def get_class(self, type):
        return self._cls.registry()[type]

    def knows(self, type: str) -> bool:
        """Whether an object of this type can be created."""
        return type in self._cls.registry()

    def values(self):
        """Returns all the created objects"""
        return self._objects.values()

    def create(self, type, id=None, *args, **kwargs):
        """Loads and creates an object from the registry by type. If type is missing, logs a warning and returns None instead of raising."""
        assert_loop_thread(self._ledfx.loop)
        if not self.knows(type):
            _LOGGER.warning(
                "Couldn't find '%s' in the %s registry. Skipping creation.",
                type,
                self._cls.__name__.lower(),
            )
            return None

        id = self._first_free_id(id or type)

        # Create the new object based on the registry entries and validate the schema.
        _cls = self.get_class(type)
        _config = kwargs.pop("config", None)
        # Startup loads pass lenient=<quarantine callback> (and optionally
        # lenient_path and lenient_entry, the store entry a repair is written back
        # to); API calls validate strictly and raise ValidationError.
        lenient = kwargs.pop("lenient", None)
        lenient_path = kwargs.pop("lenient_path", None)
        lenient_entry = kwargs.pop("lenient_entry", None)
        if _config is not None:
            # Local import: ledfx.configuration imports ledfx.utils.
            from ledfx.configuration.plugin import PluginConfig

            raw = (
                _config.as_dict()
                if isinstance(_config, PluginConfig)
                else dict(_config)
            )
            if lenient is None:
                _config = _cls.config_model().model_validate(raw)
            else:
                _config = self.validate_leniently(
                    _cls, type, id, raw, lenient, lenient_path, lenient_entry
                )
                if _config is None:
                    return None
            obj = _cls(*args, config=_config, **kwargs)
        else:
            obj = _cls(*args, **kwargs)

        obj.identify(id, type)

        # Store the object into the internal list and return it
        self._objects[id] = obj
        return obj

    def _first_free_id(self, wanted: str) -> str:
        """wanted, or the first of "<wanted>-1", "<wanted>-2", ... that is
        free."""
        free_id = wanted
        suffix = 1
        while self._is_id_taken(free_id):
            free_id = f"{wanted}-{suffix}"
            suffix += 1
        return free_id

    def _is_id_taken(self, id: str) -> bool:
        return id in self._objects

    def validate_leniently(
        self,
        _cls: type[BaseRegistry],
        type: str,
        id: str,
        raw: dict[str, object],
        quarantine: "Quarantine",
        path: str | None,
        entry: "DeviceEntry | IntegrationEntry | EffectEntry | None",
    ) -> "PluginConfig | None":
        """Startup load: default and quarantine bad values instead of dropping the
        plugin, and write the repaired config back to its store entry so the next
        boot finds nothing to quarantine. Returns None when the plugin must be
        skipped (its stored config is left untouched)."""
        from pydantic import ValidationError

        from ledfx.configuration.hubs import own_settings
        from ledfx.configuration.lenient import lenient_validate
        from ledfx.configuration.models import DeviceEntry

        model = _cls.config_model()
        with suppress(ValidationError):
            return model.model_validate(raw)
        path = path or f"{self._cls.__name__.lower()}s.{id}.config"
        repaired: list[str] = []

        def noted(record_path: str, value: object, errors: list[str]) -> None:
            repaired.append(record_path)
            quarantine(record_path, value, errors)

        config = lenient_validate(model, raw, path, noted)
        if config is None:
            _LOGGER.warning(
                "Skipping %s %s: its config is unusable.",
                type,
                stored_name_and_id(raw, id),
            )
        elif repaired and entry is not None:
            if self._ledfx.config_store.quarantine_failed:
                # The dropped values exist only in config.json; keep it as is.
                _LOGGER.error(
                    "Not saving the repaired config of %s %s: its invalid values "
                    "could not be quarantined.",
                    type,
                    stored_name_and_id(raw, id),
                )
            else:
                settings = config.as_dict()
                entry.config = (
                    own_settings(entry, settings)
                    if isinstance(entry, DeviceEntry)
                    else settings
                )
                self._ledfx.config_store.request_save()
        return config

    def destroy(self, id):
        assert_loop_thread(self._ledfx.loop)
        if id not in self._objects:
            raise AttributeError(f"Object with id '{id}' does not exist.")
        del self._objects[id]

    def get(self, object_id: str) -> RegistryObject | None:
        """The object with this id, or None."""
        return self._objects.get(object_id)


class Plot_range:
    def __init__(self, key, birth, points=1000):
        self.key = key
        self.xs = deque(maxlen=points)
        self.ys = deque(maxlen=points)
        self.birth = birth

    def append(self, y):
        self.xs.append(timeit.default_timer() - self.birth)
        self.ys.append(y)

    def list_x(self):
        return list(self.xs)

    def list_y(self):
        return list(self.ys)


class Tag:
    def __init__(self, x, y, text, color="black"):
        self.x = x
        self.y = y
        self.text = text
        self.color = color


class Graph:
    """
    Graph is a simple wrapper for bokeh to give high value multi range
    time domain graphs with absolute minimum code
    Supports mulitple ranges, and text tags

    Lifecycle:
        myGraph=("Animal hunt", ["Frogs", "Elephants"], y_title="Distance")
        ...
        myGraph.append_by_key("Frogs", 2.7)
        myGraph.append_by_key("Elephants", 9.2)
        ...
        myGraph.append_by_key("Elephants", 6.0)
        myGraph.append_tag("I am hungry", 1.0, color="red")

        myGraph.dump_graph()
    """

    def __init__(
        self,
        title,
        keys,
        points=1000,
        tags=10,
        y_title="plumbus",
        y_axis_max=None,
    ):
        """
        Creates a graph instance, sets X axis to 0 seconds

        Parameters:
            title (str): String title to be displayed on graph
            keys (list[(str)]: list of range titles to be display in key and available to append data values to
            points (int): how many points to support in rolling buffer
            tags (int): how many text tags to support in rolling buffer
            y_title (str): Axis title for Y range
            y_axis_max (float): If not None, will force the y axis max
        """
        self.title = title
        self.y_title = y_title
        self.y_axis_max = y_axis_max
        self.ranges = {}
        self.keys = keys
        self.birth = timeit.default_timer()
        for key in keys:
            self.ranges[key] = Plot_range(key, self.birth, points=points)
        self.tags = deque(maxlen=tags)

    def append_by_key(self, key, value):
        """
        Appends a value into range ring buffer associated with axis key, timestamp is applied in second since graph creation

        Parameters:
            key (str): key name of the range, matching those used during creation to which to append
            value (float): value which you wish to append to the range
        """
        self.ranges[key].append(value)

    def append_tag(self, text, y, color="black"):
        """
        Appends a text tag into tag ring buffer, timestamp is applied in seconds since graph creation

        Parameters:
            text (str): text to be displayed as tag
            y (float): value which you wish to display the tag
        """

        self.tags.append(Tag(timeit.default_timer() - self.birth, y, text, color=color))

    def dump_graph(self, sub_title=None, jitter=False, only_jitter=False):
        """
        Will spawn an interaction graph session into the browser

        Parameters:
            sub_title (str): Optional sub title to add to the base title
                             Useful for when you want to know why the graph
                             was dumped
            jitter (bool): If true, will dump the jitter graph
            only_jitter (bool): If true, will only dump the jitter graph
        """
        try:
            from itertools import cycle

            from bokeh.io import output_file, show
            from bokeh.layouts import column
            from bokeh.models import Label
            from bokeh.palettes import Category10
            from bokeh.plotting import figure

            from ledfx.configuration.paths import get_default_config_directory
        except ImportError:
            _LOGGER.info("Bokeh is not available, dump is disabled")
            return

        if sub_title:
            compound = f"{self.title} : {sub_title}"
        else:
            compound = self.title

        _LOGGER.info("Attempting to dump graph %s", compound)
        TOOLS = "xpan,xwheel_zoom,box_zoom,reset,save,box_select"
        colors = cycle(Category10[10])

        vals_fig = figure(
            title=compound,
            x_axis_label="sec since start",
            y_axis_label=self.y_title,
            tools=TOOLS,
            active_scroll="xwheel_zoom",
            width=1200,
            height=600,
        )

        for a_range in self.ranges.values():
            if len(a_range.list_x()) > 0:
                vals_fig.line(
                    a_range.list_x(),
                    a_range.list_y(),
                    legend_label=a_range.key,
                    line_width=2,
                    color=next(colors),
                )

        for tag in self.tags:
            label = Label(
                x=tag.x,
                y=tag.y,
                text=tag.text,
                text_font_size="12pt",
                text_color=tag.color,
                angle=1.57,
            )
            vals_fig.add_layout(label)

        if self.y_axis_max is not None:
            vals_fig.y_range.end = self.y_axis_max

        vals_fig.legend.click_policy = "hide"

        if jitter or only_jitter:
            jitter_title = f"{compound} jitter"

            jitter_fig = figure(
                title=jitter_title,
                x_axis_label="sec since start",
                x_range=vals_fig.x_range,
                y_axis_label="periodic secs",
                tools=TOOLS,
                active_scroll="xwheel_zoom",
                width=1200,
                height=600,
            )

            for a_range in self.ranges.values():
                # Calculte jitter for range x and prestuff so len is same
                # don't use numpy due to some side effects
                x = a_range.list_x()
                if len(x) > 0:
                    jitter = [x[i + 1] - x[i] for i in range(len(x) - 1)]
                    jitter.insert(0, 0.0)
                    jitter_fig.scatter(
                        a_range.list_x(),
                        jitter,
                        legend_label=a_range.key,
                        size=3,
                        color=next(colors),
                    )

            for tag in self.tags:
                label = Label(
                    x=tag.x,
                    y=0.001,
                    text=tag.text,
                    text_font_size="12pt",
                    text_color=tag.color,
                    angle=1.57,
                    text_baseline="middle",
                )

                jitter_fig.add_layout(label)

            jitter_fig.legend.click_policy = "hide"

        # work out layour according to requested graphs
        if only_jitter:
            p = column(jitter_fig)
        elif jitter:
            p = column(vals_fig, jitter_fig)
        else:
            p = column(vals_fig)

        save_as = os.path.join(
            get_default_config_directory(),
            f"{re.sub('[^A-Za-z0-9]+', '_', compound)}.html",
        )
        output_file(filename=save_as, title=compound)
        show(p)


def wled_support_DDP(build) -> bool:
    # https://github.com/Aircoookie/WLED/blob/main/CHANGELOG.md#build-2110060
    return build >= 2110060


def clean_ip(ip_address):
    """Strip common error input from IP copy from chrome that is actually a URL

    Args:
        ip_address (string): The IP address to be cleaned

    Returns:
        string: The cleaned IP address
    """

    return ip_address.replace("https://", "").replace("http://", "").replace("/", "")


name_to_icon = {}


def set_name_to_icon(new_dict):
    global name_to_icon
    name_to_icon = new_dict


def get_icon_name(wled_name):
    for name, icon in name_to_icon.items():
        if name.lower() in wled_name.lower():
            return icon
    return "wled"


def extract_positive_integers(s):
    # Use regular expression to find all sequences of digits
    numbers = re.findall(r"\d+", s)

    # Convert each found sequence to an integer
    # filter out non-positive numbers
    # make list unique values via set
    return list({int(num) for num in numbers if int(num) >= 0})


def extract_uint8_seq(s):
    # Use regular expression to find all sequences of digits
    numbers = re.findall(r"\d+", s)
    # discard anything outside of uint8 range
    return [int(num) for num in numbers if 0 <= int(num) <= 255]


def clip_at_limit(numbers, limit):
    # Keep only values that are less than the limit
    return [num for num in numbers if num < limit]


# =============================================================================
# Image Security Validation Functions
# =============================================================================

# Global image cache instance and config directory
_image_cache = None
_config_dir = None


def init_image_cache(config_dir: str, max_size_mb: int = 500, max_items: int = 500):
    """
    Initialize global image cache.

    Args:
        config_dir: LedFx configuration directory
        max_size_mb: Maximum cache size in MB (default 500)
        max_items: Maximum number of cached items (default 500)
    """
    global _image_cache, _config_dir

    _config_dir = os.path.abspath(config_dir)
    _image_cache = ImageCache(config_dir, max_size_mb, max_items)
    _LOGGER.info("Image cache initialized: max %sMB, %s items", max_size_mb, max_items)


def get_image_cache():
    """Get the global image cache instance."""
    return _image_cache


def validate_local_image_path(file_path: str) -> tuple[bool, str | None]:
    """
    Validate that local image file path is within allowed directories (path traversal protection).

    Allowed directories:
    - Config directory (user data)
    - LEDFX_ASSETS_PATH (built-in assets for presets)

    Args:
        file_path: Local file path to validate

    Returns:
        tuple: (is_valid, validated_path) where validated_path is the absolute normalized path
               or None if validation failed
    """
    if not _config_dir:
        _LOGGER.warning("Config directory not initialized, rejecting local file access")
        return False, None

    # Delegate to centralized security function
    return validate_local_path(file_path, [_config_dir, LEDFX_ASSETS_PATH])


def _validate_and_open_image(
    resolved_path: str, original_path: str, check_size: bool = True
) -> ImageFile.ImageFile | None:
    """
    Validate and open an image file with security checks.

    Args:
        resolved_path: Absolute path to the image file
        original_path: Original path for log messages
        check_size: Whether to check file size limits

    Returns:
        PIL Image object or None if validation fails
    """
    # A mistyped URL is looked up as a file too.
    shown_path = url_for_log(original_path)

    # Check file exists
    if not os.path.exists(resolved_path):
        _LOGGER.warning("File not found: %s", shown_path)
        return None

    if not os.path.isfile(resolved_path):
        _LOGGER.warning("Path is not a file: %s", shown_path)
        return None

    # Validate extension
    if not is_allowed_image_extension(resolved_path):
        _LOGGER.warning("Invalid image extension: %s", shown_path)
        return None

    # Check file size
    if check_size:
        file_size = os.path.getsize(resolved_path)
        if file_size > MAX_IMAGE_SIZE_BYTES:
            _LOGGER.warning(
                "File too large: %s bytes (max %s)",
                file_size,
                MAX_IMAGE_SIZE_BYTES,
            )
            return None

    # Validate MIME type
    if not validate_image_mime_type(resolved_path):
        _LOGGER.warning("Invalid image MIME type: %s", shown_path)
        return None

    # Open the image
    try:
        gif = Image.open(resolved_path)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to open image: %s : %s", shown_path, error_for_log(e))
        return None

    # Validate PIL format and dimensions
    if not validate_pil_image(gif):
        _LOGGER.warning("Invalid PIL format or dimensions: %s", shown_path)
        gif.close()
        return None

    # Protect against single frame image like png, jpg
    if not hasattr(gif, "n_frames"):
        gif.n_frames = 1

    return gif


def image_from_url(
    url: str, *, force_refresh: bool = False, timeout: float = DOWNLOAD_TIMEOUT
) -> ImageFile.ImageFile:
    """The picture at an http(s) URL: the cached one, or a download, which is
    cached. With force_refresh it is always a download. The timeout is for the
    whole of it, however slowly the server sends.

    Every picture from the web goes through download_picture, for the checks of
    its address, size and content, and all but the covers of now playing come
    through here. The log says why one is refused. Raises Invalid for an address
    or a file that LedFx doesn't take, and NotReady when the server doesn't give
    it.
    """
    if _image_cache and not force_refresh:
        cached = _cached_image(_image_cache, url)
        if cached is not None:
            return cached

    image, _stored = _download(url, timeout)
    return image


def download_into_cache(url: str, *, timeout: float) -> ImageFile.ImageFile:
    """The picture at an http(s) URL, downloaded again in place of the cached
    one. Raises as image_from_url() does, and NotReady when the cache can't
    store it, so that the old one stays."""
    image, stored = _download(url, timeout)
    if not stored:
        image.close()
        raise NotReady(PICTURE_NOT_STORED(address=url_for_log(url)))
    return image


class DownloadedPicture(NamedTuple):
    """A picture from the web, and what its server said of it."""

    image: ImageFile.ImageFile
    data: bytes  # as they were sent
    content_type: str


def download_picture(
    url: str,
    *,
    timeout: float,
    allow_private: bool = False,
    own_server: Server | None = None,
    may_be_missing: bool = False,
) -> DownloadedPicture:
    """The whole picture at an http(s) URL, downloaded and checked. It is not
    cached. allow_private also takes an address on the user's own network, and
    own_server that server's (see Server). With may_be_missing, the log doesn't
    warn of a 404. Raises as image_from_url() does."""
    shown = url_for_log(url)
    if not is_allowed_image_extension(url):
        _LOGGER.warning("URL has invalid image extension: %s", shown)
        raise Invalid(
            Message(
                "picture_type_not_supported",
                "LedFx doesn't take pictures of this type: {address}",
                address=shown,
            )
        )

    # SSRF protection. The reason can tell what a name resolves to, so it goes
    # to the log alone.
    is_safe, reason = validate_url_safety(url, allow_private, own_server)
    if not is_safe:
        _LOGGER.warning("URL blocked for security: %s - %s", shown, reason)
        raise Invalid(
            Message(
                "picture_address_not_allowed",
                "LedFx doesn't download from this address: {address}",
                address=shown,
            )
        )

    too_large = Invalid(
        Message(
            "picture_download_too_large",
            "The picture is larger than {most_mb} MB: {address}",
            most_mb=MAX_IMAGE_SIZE_BYTES // 1024**2,
            address=shown,
        )
    )
    try:
        with safe_urlopen_within(
            timeout,
            build_browser_request(url),
            allow_private=allow_private,
            own_server=own_server,
        ) as response:
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > MAX_IMAGE_SIZE_BYTES:
                _LOGGER.warning(
                    "Image too large: %s bytes (max %s)",
                    content_length,
                    MAX_IMAGE_SIZE_BYTES,
                )
                raise too_large
            data = response.read(MAX_IMAGE_SIZE_BYTES + 1)
            headers = response.headers
            # Python doesn't say so itself when it is asked for a number of bytes.
            if content_length and len(data) < int(content_length):
                raise IncompleteRead(data, int(content_length) - len(data))
    except DownloadTooLarge as e:
        _LOGGER.warning("Image exceeded size limit during download")
        raise too_large from e
    except urllib.error.HTTPError as e:
        is_no_news = may_be_missing and e.code == 404
        level = logging.DEBUG if is_no_news else logging.WARNING
        _LOGGER.log(level, "HTTP error fetching %s: %s %s", shown, e.code, e.reason)
        raise NotReady(
            Message(
                "picture_server_answered_error",
                "The server answered {status} for {address}",
                status=e.code,
                address=shown,
            )
        ) from e
    except urllib.error.URLError as e:
        _LOGGER.warning("URL error fetching %s: %s", shown, e.reason)
        raise NotReady(
            Message(
                "picture_server_not_reached",
                "LedFx can't reach {address}",
                address=shown,
            )
        ) from e
    except (OSError, HTTPException, ValueError) as e:
        _LOGGER.warning("Failed to open image: %s : %s", shown, error_for_log(e))
        raise NotReady(
            Message(
                "picture_download_failed",
                "The download of {address} failed",
                address=shown,
            )
        ) from e
    if len(data) > MAX_IMAGE_SIZE_BYTES:
        _LOGGER.warning("Image exceeded size limit during download")
        raise too_large

    try:
        image = Image.open(io.BytesIO(data))
    except Exception as e:
        _LOGGER.warning("Failed to open image: %s : %s", shown, error_for_log(e))
        raise Invalid(_NOT_A_PICTURE(address=shown)) from e
    try:
        refuse_too_many_scans(image)
    except TooManyScans as e:
        _LOGGER.warning("Too many scans in a JPEG: %s", shown)
        raise Invalid(e.told) from None
    if not validate_pil_image(image):
        _LOGGER.warning("Invalid PIL format or dimensions: %s", shown)
        raise Invalid(
            Message(
                "picture_format_or_size_not_supported",
                "LedFx doesn't take this picture's format or size: {address}",
                address=shown,
            )
        )
    if not content_length:
        # Such a server can break off unnoticed: only decoding shows that a part is
        # missing. After the check above, which limits how much there is to decode.
        try:
            _decode_every_frame(data)
        except Exception as e:
            _LOGGER.warning("Failed to decode image: %s : %s", shown, error_for_log(e))
            raise Invalid(_NOT_A_PICTURE(address=shown)) from e

    content_type = headers.get("Content-Type", "image/jpeg")
    return DownloadedPicture(image, data, content_type.split(";")[0].strip().lower())


def _decode_every_frame(data: bytes) -> None:
    """Raises what Pillow raises when a part of the picture is missing or broken.
    Opens it anew, as decoding a picture takes its bytes from it, which effects
    read (ImageAsset)."""
    with Image.open(io.BytesIO(data)) as image:
        for frame_index in range(getattr(image, "n_frames", 1)):
            image.seek(frame_index)
            image.load()


def _download(url: str, timeout: float) -> tuple[ImageFile.ImageFile, bool]:
    """The picture at an http(s) URL, downloaded and checked, and whether the
    cache stored it."""
    picture = download_picture(url, timeout=timeout)
    stored = _image_cache is not None and _image_cache.put(
        url, picture.data, picture.content_type
    )
    return _with_frame_count(picture.image), stored


def _cached_image(cache: ImageCache, url: str) -> ImageFile.ImageFile | None:
    """The cached picture of a URL. A broken one is dropped, for a download to
    replace it."""
    cached_path = cache.get(url)
    if not cached_path:
        return None
    try:
        image = Image.open(cached_path)
        if validate_pil_image(image):
            return _with_frame_count(image)
        _LOGGER.warning(
            "Cached image failed validation, re-downloading: %s", url_for_log(url)
        )
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning(
            "Error reading cached image, re-downloading: %s : %s", url_for_log(url), e
        )
    cache.delete(url)
    return None


def _with_frame_count(image: ImageFile.ImageFile) -> ImageFile.ImageFile:
    """A still picture has no n_frames in some formats."""
    if not hasattr(image, "n_frames"):
        image.n_frames = 1
    return image


def open_gif(
    gif_path: str, force_refresh: bool = False, config_dir: str | None = None
) -> ImageFile.ImageFile | None:
    """
    Open a GIF image from a URL or local file path with file type validation.

    Supports:
    - URLs: http://, https:// (with caching)
    - Built-in assets: builtin://path (from LEDFX_ASSETS_PATH/gifs/)
    - Legacy built-in: ./ledfx_assets/gifs/path or ledfx_assets/gifs/path (converted to builtin://)
    - User assets: plain paths like "my_animation.gif" (from config_dir/assets/) - requires config_dir
    - Legacy: absolute/relative local file paths (validated within config directory)

    Args:
        gif_path: URL, builtin://path, or plain filename/path to the image
        force_refresh: Force download from URL, bypassing cache (default False)
        config_dir: LedFx config directory (required for user assets and local paths)

    Returns:
        PIL Image object or None if failed

    Examples:
        "https://example.com/image.gif" -> Downloads and caches
        "builtin://skull.gif" -> Built-in asset from LEDFX_ASSETS_PATH/gifs/
        "builtin://pixelart/dj_bird.gif" -> Nested built-in asset
        "./ledfx_assets/gifs/skull.gif" -> Legacy format, converted to builtin://skull.gif
        "my_animation.gif" -> User asset from config_dir/assets/my_animation.gif (when config_dir provided)
        "subfolder/animation.gif" -> User asset from config_dir/assets/subfolder/animation.gif
    """
    gif_path = gif_path.strip()

    try:
        # Handle legacy ledfx_assets paths (e.g., "./ledfx_assets/gifs/skull.gif")
        # Convert to builtin:// format for consistent handling
        if gif_path.startswith("./ledfx_assets/gifs/"):
            # Strip "./ledfx_assets/gifs/" prefix, keep filename
            actual_path = gif_path[20:]  # Remove "./ledfx_assets/gifs/"
            gif_path = f"builtin://{actual_path}"
        elif gif_path.startswith("ledfx_assets/gifs/"):
            # Strip "ledfx_assets/gifs/" prefix, keep filename
            actual_path = gif_path[18:]  # Remove "ledfx_assets/gifs/"
            gif_path = f"builtin://{actual_path}"

        # Handle builtin:// prefix
        if gif_path.startswith("builtin://"):
            actual_path = gif_path[10:]  # Remove "builtin://" prefix
            gifs_root = os.path.join(LEDFX_ASSETS_PATH, "gifs")

            # Resolve and validate path
            is_valid, resolved_path, error = resolve_safe_path_in_directory(
                gifs_root,
                actual_path,
                create_dirs=False,
                directory_name="built-in assets",
            )
            if not is_valid:
                _LOGGER.warning("Built-in asset path validation failed: %s", error)
                return None

            # Validate and open the image
            return _validate_and_open_image(resolved_path, gif_path, check_size=False)

        if gif_path.startswith(("http://", "https://")):
            return image_from_url(gif_path, force_refresh=force_refresh)
        else:
            # Local file or user asset
            # Reject any URL schemes (file://, ftp://, etc.)
            # Note: http/https and builtin:// are handled in the if branches above
            parsed = urllib.parse.urlparse(gif_path)
            # Allow single-letter schemes (Windows drive letters like C:)
            if parsed.scheme and len(parsed.scheme) > 1:
                _LOGGER.warning(
                    "Invalid URL scheme for local file: %s", url_for_log(gif_path)
                )
                return None

            # If config_dir is provided and path is relative, treat as user asset
            if config_dir and not os.path.isabs(gif_path):
                # User asset - resolve to config_dir/assets/
                assets_root = os.path.join(config_dir, "assets")

                # Resolve and validate path
                is_valid, resolved_path, error = resolve_safe_path_in_directory(
                    assets_root,
                    gif_path,
                    create_dirs=False,
                    directory_name="user assets",
                )
                if not is_valid:
                    _LOGGER.warning("User asset path validation failed: %s", error)
                    return None

                # Validate and open the image
                gif = _validate_and_open_image(resolved_path, gif_path, check_size=True)
                return gif if gif else None
            else:
                # Legacy: absolute path or no config_dir - use existing validation
                is_valid, validated_path = validate_local_image_path(gif_path)
                if not is_valid:
                    _LOGGER.warning(
                        "Path traversal blocked or path outside config directory: %s",
                        url_for_log(gif_path),
                    )
                    return None

                # Validate and open the image
                gif = _validate_and_open_image(
                    validated_path, gif_path, check_size=True
                )
                return gif if gif else None

    except LedFxError:  # from image_from_url, which logged it
        return None
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning(
            "Failed to open gif: %s : %s", url_for_log(gif_path), error_for_log(e)
        )
        return None


def on_black(picture: Image.Image) -> Image.Image:
    """The picture in RGB, on black where it is see-through, as LEDs show it. A
    see-through pixel has a color too, which convert("RGB") would show."""
    if not picture.has_transparency_data:
        return picture.convert("RGB")
    with_alpha = picture.convert("RGBA")
    black = Image.new("RGBA", picture.size, (0, 0, 0))
    black.alpha_composite(with_alpha)
    black.info = with_alpha.info  # a color profile, say
    return black.convert("RGB")


def open_image(image_path, force_refresh=False, config_dir=None):
    """
    Open an image from a URL or local file path with file type validation.

    Supports:
    - URLs: http://, https:// (with caching)
    - Built-in assets: builtin://path (from LEDFX_ASSETS_PATH/test_images/)
    - User assets: plain paths like "my_image.png" (from config_dir/assets/) - requires config_dir
    - Legacy: absolute/relative local file paths (validated within config directory)

    Args:
        image_path: URL, builtin://path, or plain filename/path to the image
        force_refresh: Force download from URL, bypassing cache (default False)
        config_dir: LedFx config directory (required for user assets and local paths)

    Returns:
        PIL Image object or None if failed

    Examples:
        "https://example.com/image.png" -> Downloads and caches
        "builtin://pattern.png" -> Built-in asset from LEDFX_ASSETS_PATH/test_images/
        "my_image.png" -> User asset from config_dir/assets/my_image.png (when config_dir provided)
        "subfolder/image.png" -> User asset from config_dir/assets/subfolder/image.png
    """
    image_path = image_path.strip()

    try:
        # Handle builtin:// prefix
        if image_path.startswith("builtin://"):
            actual_path = image_path[10:]  # Remove "builtin://" prefix
            images_root = os.path.join(LEDFX_ASSETS_PATH, "test_images")

            # Resolve and validate path
            is_valid, resolved_path, error = resolve_safe_path_in_directory(
                images_root,
                actual_path,
                create_dirs=False,
                directory_name="built-in images",
            )
            if not is_valid:
                _LOGGER.warning("Built-in image path validation failed: %s", error)
                return None

            # Validate and open the image
            return _validate_and_open_image(resolved_path, image_path, check_size=False)

        if image_path.startswith(("http://", "https://")):
            return image_from_url(image_path, force_refresh=force_refresh)
        else:
            # Local file or user asset
            # Reject any URL schemes (file://, ftp://, etc.)
            # Note: http/https and builtin:// are handled in the if branches above
            parsed = urllib.parse.urlparse(image_path)
            # Allow single-letter schemes (Windows drive letters like C:)
            if parsed.scheme and len(parsed.scheme) > 1:
                _LOGGER.warning(
                    "Invalid URL scheme for local file: %s", url_for_log(image_path)
                )
                return None

            # If config_dir is provided and path is relative, treat as user asset
            if config_dir and not os.path.isabs(image_path):
                # User asset - resolve to config_dir/assets/
                assets_root = os.path.join(config_dir, "assets")

                # Resolve and validate path
                is_valid, resolved_path, error = resolve_safe_path_in_directory(
                    assets_root,
                    image_path,
                    create_dirs=False,
                    directory_name="user assets",
                )
                if not is_valid:
                    _LOGGER.warning("User asset path validation failed: %s", error)
                    return None

                # Validate and open the image
                image = _validate_and_open_image(
                    resolved_path, image_path, check_size=True
                )
                return image if image else None
            else:
                # Legacy: absolute path or no config_dir - use existing validation
                is_valid, validated_path = validate_local_image_path(image_path)
                if not is_valid:
                    _LOGGER.warning(
                        "Path traversal blocked or path outside config directory: %s",
                        url_for_log(image_path),
                    )
                    return None

                # Validate and open the image
                image = _validate_and_open_image(
                    validated_path, image_path, check_size=True
                )
                return image if image else None

    except LedFxError:  # from image_from_url, which logged it
        return None
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning(
            "Failed to open image: %s : %s", url_for_log(image_path), error_for_log(e)
        )
        return None


def get_mono_font(size):
    """
    Get a monospace font from a list of fonts common across platforms

    Args:
        size: int
            font size in points
    Returns:
        font: ImageFont
    """

    font_names = [
        "Courier New",
        "cour.ttf",
        "DejaVu Sans Mono",
        "DejaVuSansMono.ttf",
        "DejaVuSansMono-Regular.ttf",
        "Liberation Mono",
        "LiberationMono-Regular.ttf",
        "Consolas",
        "consola.ttf",
        "monospace",
    ]
    return get_font(font_names, size)


def get_font(font_list, size):
    """
    Get the first font from a list of fonts that is available on the system

    Args:
        font_list: list
            list of font name str to try
        size: int
            font size in points
    """

    for font_name in font_list:
        try:
            font = ImageFont.truetype(font_name, size)
            _LOGGER.info("Found font: %s", font_name)
            return font
        except OSError:
            continue
    raise RuntimeError("None of the fonts are available on the system.")


def generate_default_config(ledfx_effects, effect_id):
    """The default settings of an effect."""
    return ledfx_effects.get_class(effect_id).get_combined_default_schema()


def _package_name(dist: metadata.Distribution) -> str | None:
    """None for a package that pip left half removed."""
    try:
        return dist.metadata.get("Name")
    except FileNotFoundError:  # from Python 3.15 on, without the file that has it
        return None


def log_packages():
    _LOGGER.debug("%s : %s : %s", system(), release(), processor())
    _LOGGER.debug(
        "%s : %s : %s",
        python_version(),
        python_build(),
        python_implementation(),
    )
    _LOGGER.debug("Packages")
    named = [dist for dist in metadata.distributions() if _package_name(dist)]
    for dist in sorted(named, key=lambda dist: dist.name):
        _LOGGER.debug("%s : %s", dist.name, dist.version)


# pre stuff this to prevent per frame
log_256 = np.log(256)


def pixels_boost(pixels, compression_factor, max_floor):
    # Compute the new floor based on the compression factor
    floor = max_floor * compression_factor

    # Precompute constants and reduce repeated computations
    factor = 255 - floor
    blend_factor = 1 - compression_factor

    # Logarithmic compression: map pixel_array from [0, 255] to [floor, 255]
    log_compressed = floor + (np.log1p(pixels) / log_256) * factor

    # Apply the blend only where pixels are greater than 1, else leave unchanged
    boosted = np.where(
        pixels > 1,
        blend_factor * pixels + compression_factor * log_compressed,
        pixels,
    )

    return boosted


def resize_pixels(pixels, old_shape, new_shape):
    """
    Resizes a 1D pixel array that represents a for 1D or 2D image by interpolating it in 2D space using PIL.

    Profiled as at least as good as or better than interpolate_pixels() for performance even with the overhead of creating a PIL image.

    Parameters:
    - pixels: 1D array of concatenated RGB pixel values
    - old_shape: tuple, the original shape of the 2D image (height, width)
    - new_shape: tuple, the desired shape of the resized 2D image (height, width)

    Returns:
    - A resized 1D pixel array
    """
    # Reshape the 1D array into a 2D image (height, width, 3)
    pixel_matrix = pixels.reshape((old_shape[0], old_shape[1], 3)).astype(np.uint8)

    # Create a PIL image from the pixel data
    image = Image.fromarray(pixel_matrix)

    # Resize the image using PIL (bilinear interpolation is default)
    resized_image = image.resize((new_shape[1], new_shape[0]), Image.BILINEAR)

    # Convert the resized image back to a numpy array
    resized_pixel_matrix = np.array(resized_image)

    # Flatten the resized pixel matrix back to 1D
    return resized_pixel_matrix.reshape(-1, 3)


def shape_to_fit_len(max_len, shape, pixels_len):
    """Converts the shape of a visualisation to obey constraints
       The max_len pixels which is a system variable a user can change
       Additionally a max dimension of 64 in rows or columns is enforced
       As the shape has already been reduced to max pixels, both CANNOT
       be greate than 64

    Args:
        max_len : The maximum number of pixels allowed in the final visualisation
        shape : The current shape of the visualisation before resizing
        pixels_len : The number of pixels in the current visualisation

    Returns:
        new_shape : The shape calculated to use in resizing
        pixels_len : The number of pixels implied in the new_shape
    """

    if shape[0] > 1:
        # this is a 2d visualisation
        pixels_len = shape[0] * shape[1]
        reduction_ratio = math.sqrt(pixels_len / max_len)
        new_rows = shape[0] / reduction_ratio
        new_cols = shape[1] / reduction_ratio

        # protect against extreme shapes
        # see function description for magic number 64
        if new_rows > 64:
            reduction_ratio = 64 / new_rows
            new_rows = 64
            new_cols = new_cols * reduction_ratio
        elif new_cols > 64:
            reduction_ratio = 64 / new_cols
            new_cols = 64
            new_rows = new_rows * reduction_ratio

        # protect from less than 1 values
        if new_rows < 1.0:
            new_shape = (1, int(new_cols))
        elif new_cols < 1.0:
            new_shape = (int(new_rows), 1)
        else:
            new_shape = (
                int(new_rows),
                int(new_cols),
            )
    else:
        # this is a 1d visualisation
        # pixels_len will be unchanged
        new_shape = (1, max_len)

    return new_shape, pixels_len


class Teleplot:
    """
    Helper class for the use of vscode Teleplot extension

    import and inline call
    Teleplot.send("variable_name:value")
    """

    # only one socket for all instances
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    @staticmethod
    def send(string):
        """Send string to teleplot

        https://github.com/nesnes/teleplot

        Args:
            string: The string carrying the teleplot data of the format as per link above
        """

        try:
            Teleplot.sock.sendto(string.encode(), ("127.0.0.1", 47269))
        except Exception as e:  # noqa: BLE001
            _LOGGER.error("Failed to send data to teleplot: %s", e)


def aggressive_top_end_bias(x, boost):
    """
    Apply an aggressive top-end bias to input values.

    This function blends between a linear curve and a non-linear curve that
    pulls higher values closer to 1.0 as boost increases.

    - At boost = 0: the output is equal to the input (linear).
    - At boost = 1: higher input values are strongly biased toward 1.0.

    The transformation is applied element-wise if `x` is a NumPy array.

    Parameters:
        x (float or np.ndarray): Input value(s) between 0 and 1.
        boost (float): Boost factor between 0 and 1.

    Returns:
        float or np.ndarray: Transformed value(s), same shape and type as `x`.
    """

    aggressive_curve = 1 - (1 - x) ** 4  # Adjust power for curve steepness
    return (1 - boost) * x + boost * aggressive_curve


def get_sorted_physical_ips() -> list[str]:
    """
    Returns a sorted list of local non-loopback IPv4 addresses from physical interfaces.
    Sorts by:
        1. Primary outbound IP (used for external connections)
        2. Interface activity (bytes sent + received)
    Logs interface decisions and IPs for triage.
    """
    try:
        ip_usage_list = []

        # Heuristics for physical interfaces
        physical_keywords = [
            "eth",
            "en",
            "ens",
            "eno",
            "enp",
            "wlan",
            "wl",  # Linux
            "Wi-Fi",
            "Ethernet",
            "Local Area",  # Windows
            "en",
            "bridge",  # macOS
        ]

        _LOGGER.debug("Starting local IP discovery")

        stats = psutil.net_if_stats()
        counters = psutil.net_io_counters(pernic=True)

        for iface_name, iface_addrs in psutil.net_if_addrs().items():
            if not any(keyword in iface_name for keyword in physical_keywords):
                _LOGGER.debug("Skipping non-physical interface: %s", iface_name)
                continue
            if iface_name not in stats or not stats[iface_name].isup:
                _LOGGER.debug("Skipping inactive interface: %s", iface_name)
                continue

            _LOGGER.debug("Inspecting interface: %s", iface_name)
            for addr in iface_addrs:
                if addr.family == socket.AF_INET:
                    if addr.address.startswith("127."):
                        _LOGGER.debug(
                            "Skipping loopback address on %s: %s",
                            iface_name,
                            addr.address,
                        )
                        continue
                    counter = counters.get(iface_name)
                    usage = (counter.bytes_sent + counter.bytes_recv) if counter else 0
                    _LOGGER.debug(
                        "Discovered IP %s on %s with usage %s",
                        addr.address,
                        iface_name,
                        usage,
                    )
                    ip_usage_list.append((usage, addr.address))
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Failed to get network interface info: %s", e)
        primary_ip = get_primary_ip()
        if primary_ip:
            return [primary_ip]
        else:
            _LOGGER.warning(
                "No network interfaces found and primary IP detection failed."
            )
            return []

    ip_usage_list.sort(reverse=True)
    sorted_ips = [ip for _, ip in ip_usage_list]

    # Try to determine the primary IP based on routing
    primary_ip = get_primary_ip()

    if primary_ip is not None:
        if primary_ip in sorted_ips:
            sorted_ips.remove(primary_ip)
        sorted_ips.insert(0, primary_ip)

    _LOGGER.info("Final sorted IP list: %s", sorted_ips)
    return sorted_ips


def get_primary_ip() -> str | None:
    """
    Returns the primary local IPv4 address used for outbound traffic, or None
    when there is none.
    This works across Windows, macOS, Linux, and Android (Termux, etc.).
    """
    try:
        ip = _outbound_ip()
    except OSError as e:
        # Not a fault: a network for lights alone may have no gateway.
        _LOGGER.debug("Primary IP detection via socket failed: %s", e)
        return None  # no fallback
    _LOGGER.debug("Primary outbound IP detected: %s", ip)
    return ip


def nonlinear_log(x, power=3):
    """
    Apply a nonlinear logarithmic transformation to the input value(s).
    This function applies a transformation that is similar to a logarithm but
    allows for a customizable power to control the steepness of the curve.
    - At power = 1: the output is equal to the input (linear).
    - At power > 1: higher input values are pulled closer to 1.0.
    The transformation is applied element-wise if `x` is a NumPy array.
    Parameters:
        x (float or np.ndarray): Input value(s) between 0 and 1.
        power (float): Power factor to control the steepness of the curve.
    Returns:
        float or np.ndarray: Transformed value(s), same shape and type as `x`.
    """
    return np.sign(x) * (abs(x) ** power)
