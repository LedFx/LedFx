"""Audio device listing, apart from opening streams and handling samples.

PortAudio caches its device list when it starts or restarts in
`ledfx.effects.audio`. That module swaps `_portaudio_devices` as a whole;
every reader here reads that snapshot from any thread without touching
PortAudio itself.
"""

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from ledfx.api.web_audio import WEB_AUDIO_CLIENTS
from ledfx.audio_inputs import (
    SENDSPIN,
    WEB_AUDIO,
    AudioInput,
    find_input,
    list_inputs,
    split_name,
)
from ledfx.configuration.models import AudioInputConfig
from ledfx.sendspin import SENDSPIN_AVAILABLE
from ledfx.snapcast.config import HOSTAPI_NAME as SNAPCAST_HOSTAPI
from ledfx.utils import currently_frozen

_LOGGER = logging.getLogger(__name__)

SENDSPIN_ONLY = os.getenv("LEDFX_SENDSPIN_ONLY") == "1"
# The input that hears what a Mac plays, from macOS 14.2. People's settings have the
# name, so it stays.
SYSTEM_AUDIO = "System Audio [Loopback]"

# Sendspin server configurations discovered or configured
SENDSPIN_SERVERS: dict[str, dict[str, object]] = {}
# Snapcast server configurations
SNAPCAST_SERVERS: dict[str, dict[str, object]] = {}

# Network audio sources: display name -> host API.  Their devices are named
# "<host API>: <server id>", and are never silently replaced by a local audio
# device when unavailable, since they may only be temporarily unreachable.
NetworkSourceKind = Literal["Sendspin", "Snapcast"]
NETWORK_AUDIO_SOURCES: Mapping[NetworkSourceKind, str] = {
    "Sendspin": SENDSPIN,
    "Snapcast": SNAPCAST_HOSTAPI,
}

# The inputs LedFx lists itself, beside PortAudio's.
_OWN_HOST_APIS = {WEB_AUDIO, *NETWORK_AUDIO_SOURCES.values()}


class HostApi(TypedDict):
    name: str


class PortAudioDevice(TypedDict):
    name: str
    hostapi: int
    max_input_channels: int
    default_samplerate: float


@dataclass(frozen=True)
class PortAudioDevices:
    """What PortAudio found when it last started: it looks only then."""

    hostapis: tuple[HostApi, ...] = ()
    devices: tuple[PortAudioDevice, ...] = ()
    default_input: int = -1
    default_output: int = -1


# Read from any thread, also while PortAudio restarts. Replaced as a whole by
# ledfx.effects.audio whenever PortAudio starts or restarts.
_portaudio_devices: PortAudioDevices = PortAudioDevices()


def portaudio_devices() -> PortAudioDevices:
    """The PortAudio device list from its latest start or restart."""
    return _portaudio_devices


def network_audio_source(device_name: str) -> tuple[NetworkSourceKind, str] | None:
    """Return (display name, server id) if device_name is a network audio
    source such as "SENDSPIN: living-room", else None."""
    for kind, host_api in NETWORK_AUDIO_SOURCES.items():
        prefix = f"{host_api}:"
        if device_name.startswith(prefix):
            return kind, device_name[len(prefix) :].strip()
    return None


def network_device_name(kind: NetworkSourceKind, server_id: str) -> str:
    """The name of a network audio server's device."""
    return f"{NETWORK_AUDIO_SOURCES[kind]}: {server_id}"


def name_for_people(full_name: str) -> str:
    """An input's name without its host API. A network audio server is listed by its
    id, so for that one it is the name that somebody gave it."""
    source = network_audio_source(full_name)
    if source is None:
        _host_api, name = split_name(full_name)
        return name
    kind, server_id = source
    servers = SENDSPIN_SERVERS if kind == "Sendspin" else SNAPCAST_SERVERS
    server_name = servers.get(server_id, {}).get("server_name")
    return str(server_name) if server_name else server_id


def is_snapcast_device(device_name: str) -> bool:
    source = network_audio_source(device_name)
    return source is not None and source[0] == "Snapcast"


def valid_device_indexes() -> tuple[int, ...]:
    """
    A list of integers corresponding to valid input devices
    """
    return tuple(input_devices().keys())


def default_device_index() -> int | None:
    """The input to take when none is chosen: what the computer plays, or else
    the system's default input, or else the first one, if there is one."""
    portaudio = portaudio_devices()
    output = None
    if portaudio.default_output != -1:
        output = portaudio.devices[portaudio.default_output]["name"]
    # PortAudio's devices come first in the list of all.
    for index, device in enumerate(portaudio.devices):
        name = device["name"]
        # A host API can cut the output's name short.
        if output is not None and output in name and "[Loopback]" in name:
            return index
        # macOS asks for the permission for an app, but not for most terminals,
        # where this input is silent.
        if name == SYSTEM_AUDIO and currently_frozen():
            return index
    inputs_map = input_devices(portaudio)
    if portaudio.default_input in inputs_map:
        return portaudio.default_input
    return next(iter(inputs_map), None)


def query_hostapis(portaudio: PortAudioDevices | None = None):
    """The host APIs of portaudio, a list from PortAudio, or by default of
    the current one, then those of LedFx's own sources."""
    portaudio = portaudio or portaudio_devices()
    # The devices of all sources share one loose type.
    # pyrefly: ignore[explicit-any]
    portaudio_apis: Any = portaudio.hostapis
    apis = portaudio_apis + ({"name": WEB_AUDIO},)
    if SENDSPIN_AVAILABLE:
        apis = apis + ({"name": SENDSPIN},)
    apis = apis + ({"name": SNAPCAST_HOSTAPI},)
    return apis


def query_devices(portaudio: PortAudioDevices | None = None):
    """The devices of portaudio, or by default of the current list, then
    those of LedFx's own sources."""
    portaudio = portaudio or portaudio_devices()
    hostapis = query_hostapis(portaudio)
    web_audio_idx = next(i for i, h in enumerate(hostapis) if h["name"] == WEB_AUDIO)
    # pyrefly: ignore[explicit-any]
    raw_devices: Any = portaudio.devices
    devices = raw_devices + tuple(
        {
            "hostapi": web_audio_idx,
            "name": f"{client}",
            "max_input_channels": 1,
            "client": client,
        }
        for client in (() if SENDSPIN_ONLY else WEB_AUDIO_CLIENTS)
    )
    if SENDSPIN_AVAILABLE:
        sendspin_idx = next(i for i, h in enumerate(hostapis) if h["name"] == SENDSPIN)
        sendspin_devices = tuple(
            {
                "hostapi": sendspin_idx,
                "name": name,
                "max_input_channels": 1,
                "sendspin_config": config,
            }
            for name, config in SENDSPIN_SERVERS.items()
        )
        devices = devices + sendspin_devices
    snapcast_idx = next(
        i for i, h in enumerate(hostapis) if h["name"] == SNAPCAST_HOSTAPI
    )
    devices = devices + tuple(
        {
            "hostapi": snapcast_idx,
            "name": name,
            "max_input_channels": 1,
            "snapcast_config": config,
        }
        for name, config in (() if SENDSPIN_ONLY else SNAPCAST_SERVERS.items())
    )
    return devices


def input_devices(portaudio: PortAudioDevices | None = None) -> dict[int, str]:
    """The input devices by index, from portaudio, a list from PortAudio,
    or by default from the current one."""
    # One list for both: a refresh off the loop can replace it meanwhile,
    # and a device's hostapi is an index into the list it came with.
    portaudio = portaudio or portaudio_devices()
    hostapis = query_hostapis(portaudio)
    devices = query_devices(portaudio)
    return {
        idx: f"{hostapis[device['hostapi']]['name']}: {device['name']}"
        for idx, device in enumerate(devices)
        if (
            device["max_input_channels"] > 0
            # Names from outside PortAudio are people's own: a server can
            # be called "casio".
            and (
                hostapis[device["hostapi"]]["name"] in _OWN_HOST_APIS
                or "asio" not in device["name"].lower()
            )
        )
    }


def get_index_name(index: int | None) -> str:
    if index is None:
        return ""
    devices = input_devices()
    return devices.get(index, "")


def inputs() -> tuple[AudioInput, ...]:
    """The input devices with their ids. Safe from any thread."""
    return list_inputs(input_devices())


def input_id(index: int) -> str | None:
    """The id of the input with this index now, or None."""
    for audio_input in inputs():
        if audio_input.index == index:
            return audio_input.id
    return None


def get_device_index_by_name(device_name: str) -> int:
    """
    Find device index by name string.
    Tries exact match first, then falls back to partial match since
    device names can be truncated.

    Uses careful partial matching to avoid false positives when device
    names are similar (e.g., "Microphone" vs "Microphone (Realtek)").
    """
    devices = input_devices()

    # First try exact match
    for key, value in devices.items():
        if device_name == value:
            return key

    if (
        SENDSPIN_ONLY
        or network_audio_source(device_name) is not None
        or device_name.startswith(f"{WEB_AUDIO}:")
    ):
        # Server and browser names are exact; a similar name is another input.
        return -1

    # Fallback to partial match (device names can be truncated)
    # Only match if the stored name is contained in the current device name
    # (not the reverse, to avoid matching shorter names incorrectly)
    best_match_idx = -1
    best_match_len = 0

    for key, value in devices.items():
        # Case 1: Stored name is substring of current device name
        # This handles truncation where stored name is shorter
        if device_name in value and len(value) > best_match_len:
            # Prefer longer matches to find the most specific device
            best_match_idx = key
            best_match_len = len(value)

    if best_match_idx != -1:
        _LOGGER.debug(
            "Found device by partial match: '%s' in '%s' at index %s",
            device_name,
            devices[best_match_idx],
            best_match_idx,
        )
        return best_match_idx

    return -1


def index_now(audio: AudioInputConfig) -> int | None:
    """The index of the input that LedFx goes by, or None when that is a
    server or browser that isn't there. Their indexes move when one before
    them is removed, so only their names say which one is which."""
    name = audio.audio_device_name
    if network_audio_source(name) is None and not name.startswith(f"{WEB_AUDIO}: "):
        return audio.audio_device
    index = get_device_index_by_name(name)
    return None if index == -1 else index


def find_stored_input(
    full_name: str, id: str | None, index: int | None
) -> AudioInput | None:
    """The input stored with this name, id and index, if it is there
    (find_input), or else one whose name contains the stored one: a host
    API can cut names short."""
    if not full_name:
        return None
    listed = inputs()
    found = find_input(listed, full_name, id, index)
    if found is not None:
        return found
    partial_index = get_device_index_by_name(full_name)
    for audio_input in listed:
        if audio_input.index == partial_index:
            return audio_input
    return None
