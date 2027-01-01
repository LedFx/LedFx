"""Hue HTTPS control plane and owned native Entertainment streaming sessions."""

import asyncio
import logging
import math
import threading
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address
from typing import Annotated, Literal, cast
from weakref import WeakSet, WeakValueDictionary

import numpy as np
import requests
from ledfx_senders import HueSender
from numpy.typing import NDArray
from pydantic import Field, JsonValue, StrictFloat, model_validator
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import override

from ledfx.configuration.fields import (
    X_OMIT_DEFAULT,
    X_REQUIRED,
    InForms,
    OutputSetting,
    Secret,
)
from ledfx.configuration.models import HubEntry, HubLogin
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.devices import NetworkedDevice, NotPaired, Preparation
from ledfx.devices.addresses import Host, address_text
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.hue_bridge import (
    ANOTHER_BRIDGE,
    HUE_BUTTON_NOT_PRESSED,
    BridgeAccess,
    connected_only_to,
)
from ledfx.hue_discovery import HUE_FINDER
from ledfx.messages import BadValue, Message, Told

_LOGGER = logging.getLogger(__name__)

# Tries to stop a zone whose stop failed, before giving up for now.
ZONE_STOP_TRIES = 3
# Seconds the bridge has, in all, to answer what a device being shut down asks
# it: LedFx waits for those requests before it exits.
SHUTDOWN_LIMIT_S = 4.0
# Seconds for one more request once that limit is over: the request before it
# can have used up all the time, and only this one then stops the zone.
LAST_TRY_S = 1.0
# Seconds to wait for the bridge to accept a connection, and then to answer.
REQUEST_TIMEOUT_S = (3.0, 5.0)
# The refresh rate a Hue is given when its zone is first discovered: an
# entertainment stream takes no more. The user may change it after.
FIRST_REFRESH_RATE = 30

# The settings the bridge's DTLS identity (hue_application_id) belongs to:
# a change to either makes the stored identity another's.
IDENTITY_SETTINGS = frozenset({"ip_address", "username"})
# The settings discovery reads: a change to any finds the zone again.
DISCOVERY_SETTINGS = IDENTITY_SETTINGS | {"group_name"}


@dataclass(frozen=True)
class KnownBridge:
    """The bridge that this device is behind, once LedFx knows which one it is. Another
    one can be at its address by now: only the one with the certificate gets a
    request."""

    # The SHA-256 of its certificate.
    certificate: str
    # Where the same bridge was before.
    earlier_addresses: frozenset[Host] = frozenset()


@dataclass(frozen=True)
class HueSettings:
    access: BridgeAccess
    entertainment_id: str
    channel_ids: tuple[int, ...]
    port: int = 2100
    connect_timeout: float = 5.0
    send_timeout: float = 0.2
    close_timeout: float = 0.2


@dataclass(frozen=True)
class HueControlSettings:
    access: BridgeAccess
    group_name: str


@dataclass(frozen=True)
class HueCredentials:
    """What pairing with the bridge gave the device."""

    username: str = field(repr=False)
    clientkey: str = field(repr=False)


@dataclass(frozen=True)
class HueZone:
    """What discovery found: the entertainment zone, its channels and
    their positions, and the DTLS identity of the username in use."""

    entertainment_id: str
    application_id: str = field(repr=False)
    channel_ids: tuple[int, ...]
    # Each channel's position in the zone, by channel id.
    pixel_lights: dict[str, list[float]]
    group_id: str


class SharedZone:
    """An entertainment zone of a bridge, as all of LedFx's Hue devices
    share it. A device deleted and added again streams to the same zone,
    while the old one may still be trying to stop it."""

    def __init__(self) -> None:
        # Held while the bridge is asked to start or stop the zone.
        self.lock = threading.Lock()
        # The lease the zone was last started for, until that is stopped:
        # only it may stop the zone. Guarded by lock.
        self.started_for: HueZoneLease | None = None


# The zones in use, by bridge and entertainment id. Loop only.
_shared_zones: WeakValueDictionary[tuple[IPv4Address, str], SharedZone] = (
    WeakValueDictionary()
)


def shared_zone(settings: HueSettings) -> SharedZone:
    """The one SharedZone for the zone in settings. Loop only."""
    return _shared_zones.setdefault(
        (settings.access.address, settings.entertainment_id), SharedZone()
    )


def is_streamed_here(address: IPv4Address, entertainment_id: str) -> bool:
    """Whether a device of this LedFx streams to the zone. Loop only."""
    zone = _shared_zones.get((address, entertainment_id))
    return zone is not None and zone.started_for is not None


@dataclass(eq=False)
class HueZoneLease:
    """An entertainment zone this device asked the bridge to start."""

    settings: HueSettings
    zone: SharedZone
    # Set by the worker once the bridge accepted the start, even if its
    # waiter was cancelled: the zone is then ours to stop.
    started: bool = False
    # The device is behind another bridge now, so this one can't be asked any more.
    is_lost: bool = False
    # For people, when more is known than that the bridge did not do it.
    not_stopped_because: Told | None = None

    @property
    def is_to_stop(self) -> bool:
        return self.started and not self.is_lost


AREA_NOT_READ = Message(
    "hue_area_not_read",
    "LedFx could not read the entertainment area from the Hue bridge.",
)


class LinkButtonNotPressed(NotPaired, ValueError):
    """The bridge pairs only shortly after its link button was pressed. A
    ValueError, as every refusal to add a Hue is."""


class HueRejected(Exception):
    """The bridge refused a request: credentials it does not accept (HTTP
    401 or 403), or a zone action it answered with errors. The same
    request cannot succeed until the config changes. told is for people
    (OutputError)."""

    def __init__(self, message: str, *, told: Told) -> None:
        super().__init__(message)
        self.told = told


class HueZoneActionRejected(HueRejected):
    """The bridge answered a zone action with errors."""


class HueAppNeeded(ValueError):
    """Something on the bridge that the user has to put right in the Hue
    app. told is for people (OutputError)."""

    def __init__(self, message: str, *, told: Told) -> None:
        super().__init__(message)
        self.told = told


class HueAnotherBridge(ConnectionError):
    """Who answers doesn't have the certificate of the bridge that this device is
    behind, and got no request. That one can come back, so opens go on trying. told is
    for people (OutputError)."""

    told = ANOTHER_BRIDGE


class HueHttpError(ConnectionError):
    """The bridge answered with an HTTP error: opens go on trying."""


class HueBusy(Exception):
    """The bridge refused to start a zone while it streams to one, of
    another app: the start can succeed once that app stops."""


class HueOutput:
    """A DTLS stream to the bridge, in a started entertainment zone, and
    the task that keeps the stream alive while it is open."""

    def __init__(self, sender: HueSender, lease: HueZoneLease) -> None:
        self.sender = sender
        self.lease = lease
        self.service: asyncio.Task[None] | None = None

    def send(self, frame: NDArray[np.generic]) -> None:
        if not isinstance(frame, np.ndarray):
            raise TypeError("Hue frames must be numpy arrays")
        try:
            self.sender.send(frame)
        except OSError:
            # Native errors can carry credentials: never interpolate them.
            raise OutputLost("Hue stream failed") from None

    def close(self) -> None:
        """Close the stream only. HueDevice._disconnect also stops the
        keepalive task first, and the zone after."""
        self.sender.close()


@contextmanager
def _requests_to(
    certificate: str | None,
) -> Generator[Callable[..., requests.Response], None, None]:
    """What sends requests: to the one with this certificate alone, or without one
    to whoever is there."""
    if certificate is None:
        yield requests.request
    else:
        with connected_only_to(certificate) as session:
            yield session.request


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("Unexpected Hue response")
    return cast(dict[str, object], value)


def _items(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("Unexpected Hue response")
    return cast(list[object], value)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Missing Hue configuration")
    return value


def _is_address(host: Host) -> bool:
    try:
        IPv4Address(host)
    except ValueError:  # a name
        return False
    return True


def _stream_login(access: BridgeAccess) -> tuple[bytes, bytes]:
    """The identity and the key of a stream to the bridge. Raises ValueError until
    LedFx is paired with it."""
    identity = _text(access.application_id).encode("utf-8")
    return identity, bytes.fromhex(_text(access.clientkey))


def _finite_number(value: object) -> float | None:
    """The value as a float, or None unless it is a finite int or float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # an int too large for a float
        return None
    return number if math.isfinite(number) else None


def _order_by_position(
    channel_ids: tuple[int, ...], pixel_lights: Mapping[str, Sequence[float]]
) -> tuple[int, ...] | None:
    """Sort channels by their Entertainment-area position: x, then y, then z.

    The bridge numbers channels in the order lights were added to the area, so
    that order rarely matches the layout. Ties keep channel order. Returns None
    if any channel has no usable stored position.
    """
    positions: dict[int, Sequence[float]] = {}
    for channel_id in channel_ids:
        point = pixel_lights.get(str(channel_id), ())
        if len(point) != 3 or not all(math.isfinite(axis) for axis in point):
            return None
        positions[channel_id] = point
    return tuple(
        sorted(channel_ids, key=lambda channel_id: (*positions[channel_id], channel_id))
    )


class HueDevice(NetworkedDevice[HueOutput]):
    """Stream to a Hue entertainment zone. Adding or loading the device
    pairs it with the bridge (async_initialize). Before its first stream,
    and after an address change, it checks the bridge and discovers the
    zone (_prepare_at). The output opens once the zone has started and the
    DTLS connection is up; it closes the connection, then stops the
    zone."""

    NAME = "Philips Hue"
    SUMMARY = "The lights of an entertainment area on a Philips Hue bridge."
    FINDER = HUE_FINDER
    # A DTLS send can wait for the bridge (up to 0.2 s).
    SENDS_CAN_WAIT = True

    class Config(NetworkedDevice.Config):
        ip_address: Annotated[
            Host,
            OutputSetting(),
            InForms(
                title="Address", help="The host name or IP address of the Hue bridge."
            ),
        ] = Field(
            description="Hostname or IP address of the Hue bridge",
            json_schema_extra={X_REQUIRED: True},
        )
        # The zone's id and channels are discovered from its name, so a
        # new name reopens the output once they are found again.
        group_name: Annotated[
            str,
            OutputSetting(),
            InForms(
                title="Entertainment area",
                help="The Entertainment area to light up. Enter its name as it is in "
                "the Hue app.",
            ),
        ] = Field(
            description="Entertainment zone group name",
            json_schema_extra={X_REQUIRED: True},
        )
        udp_port: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Port",
                help="Where the bridge receives the colors. It's always 2100 on a Hue "
                "bridge.",
                advanced=True,
            ),
        ] = Field(2100, description="port")
        pixel_order: Annotated[
            Literal["channel", "position"],
            OutputSetting(),
            InForms(
                title="Order of the lights",
                help="The order in which an effect runs through the Hue lights.",
                labels={
                    "channel": "As they were added in the Hue app",
                    "position": "From left to right",
                },
                choice_help={
                    "channel": "In the order that the Hue bridge lists them.",
                    "position": "By where you placed them in the area in the app.",
                },
                advanced=True,
            ),
        ] = Field(
            "position",
            description=(
                "Order of the zone's lights as pixels. 'position' sorts them left "
                "to right by the positions set in the Hue app (ties are broken by "
                "depth, then height). 'channel' follows the order the lights were "
                "added to the Entertainment area"
            ),
        )
        # Written by the bridge setup (registration and the entertainment
        # zone), not by the user: left out of the schema.
        username: Annotated[SkipJsonSchema[str | None], Secret(), OutputSetting()] = (
            Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
        )
        clientkey: Annotated[SkipJsonSchema[str | None], Secret(), OutputSetting()] = (
            Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
        )
        hue_application_id: Annotated[SkipJsonSchema[str | None], OutputSetting()] = (
            Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
        )
        entertainment_id: Annotated[SkipJsonSchema[str | None], OutputSetting()] = (
            Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
        )
        channel_ids: Annotated[
            SkipJsonSchema[tuple[int, ...] | None], OutputSetting()
        ] = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
        # Each channel's position in the zone, by channel id. Strict, so a
        # true or a numeric string is refused, not read as a coordinate.
        pixel_lights: Annotated[
            SkipJsonSchema[dict[str, list[StrictFloat]] | None], OutputSetting()
        ] = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})

        @model_validator(mode="before")
        @classmethod
        def _existing_zones_keep_channel_order(cls, data: object) -> object:
            # Devices saved before pixel_order existed already store their
            # entertainment_id. Keep their bridge channel order so an upgrade
            # never rearranges a working setup; new devices sort by position.
            if (
                isinstance(data, Mapping)
                and "pixel_order" not in data
                and data.get("entertainment_id")
            ):
                return {**data, "pixel_order": "channel"}
            return data

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # The bridge gives the lights back once the stream stops.
        return False

    @property
    @override
    def stays_black(self) -> bool:
        # The bridge gives the lights back, as above.
        return False

    def __init__(self, context: DeviceContext, config: PluginConfig) -> None:
        super().__init__(context, config)
        # Zones whose stop failed: stopped before the next one starts, and
        # at shutdown. Loop only.
        self._failed_leases: list[HueZoneLease] = []
        # Every lease that something still has: waiting for its stop, or in use.
        self._leases: WeakSet[HueZoneLease] = WeakSet()
        # None until LedFx has learned it. Guarded by device_lock, as the address is.
        self._known_bridge: KnownBridge | None = None
        # What _known_bridge becomes with the next address: set for one update only.
        self._next_bridge: KnownBridge | None = None
        # Set once _drain begins, the last to stop the zones above. Loop
        # only.
        self._draining = False
        # When the bridge's time to answer ends (time.monotonic()), once the
        # device is being shut down. Set on the loop, read by workers.
        self._shutdown_ends_at: float | None = None
        # Whether that end was put off for a last request (LAST_TRY_S).
        self._last_try_given = False
        # The sender whose DTLS connect is running, so a connect that is no
        # longer wanted can be ended early (_interrupt_open). Guarded by
        # device_lock.
        self._connecting: tuple[HueSender, OpenAttempt] | None = None
        # Closes started by _interrupt_open, waited for at shutdown. Loop
        # only.
        self._interrupts: set[asyncio.Task[None]] = set()
        # Warn once per device when pixel_order="position" cannot be used.
        # Guarded by device_lock.
        self._warned_position_fallback = False

    @property
    @override
    def pixel_count(self) -> int:
        """The zone's channels, or 1 until the zone is found. LedFx stores no
        Hue without a count, but an edited or imported config can hold one."""
        count = self.config.as_dict().get("pixel_count")
        return count if isinstance(count, int) and count > 0 else 1

    @contextmanager
    @override
    def _config_update_context(
        self, changed: frozenset[str]
    ) -> Generator[None, None, None]:
        """A new bridge, username or zone name discovers the zone again
        before the next stream, and a new bridge or username drops the
        stored DTLS identity, which belongs to the old one."""
        with super()._config_update_context(changed):
            yield
            if "ip_address" in changed or self._next_bridge is not None:
                self._known_bridge = self._next_bridge
            if changed & IDENTITY_SETTINGS and "hue_application_id" not in changed:
                self._set_config_values(hue_application_id=None)
            if changed & DISCOVERY_SETTINGS:
                self._prepare_again()

    def _channel_ids(self) -> tuple[int, ...]:
        """The zone's channels in the order of the pixels. Raises ValueError
        until the zone is discovered."""
        ids, lights = self.config.channel_ids, self.config.pixel_lights
        if ids is None:
            if lights is None:
                raise ValueError("Missing Hue configuration")
            ids = tuple(int(channel_id) for channel_id in lights)
        if self.config.pixel_order == "position":
            ordered = _order_by_position(ids, lights or {})
            if ordered is not None:
                return ordered
            if not self._warned_position_fallback:
                self._warned_position_fallback = True
                _LOGGER.warning(
                    "Hue device %s has no usable light positions; using channel order",
                    self.log_name,
                )
        return ids

    def _settings_snapshot(self, destination: IPv4Address) -> HueSettings:
        """The settings to stream with. Raises ValueError
        until the bridge is paired and the zone discovered. The caller
        holds device_lock."""
        access = self._access(destination)
        _text(access.username)
        _stream_login(access)
        return HueSettings(
            access=access,
            entertainment_id=_text(self.config.entertainment_id),
            channel_ids=self._channel_ids(),
            port=self.config.udp_port,
        )

    def _certificate(self) -> str | None:
        """The caller holds device_lock."""
        return None if self._known_bridge is None else self._known_bridge.certificate

    def _access(self, destination: IPv4Address) -> BridgeAccess:
        """The bridge that this device is behind now, with its login. The caller holds
        device_lock: a worker never reads the live config."""
        return BridgeAccess(
            host=self.config.ip_address,
            address=destination,
            certificate=self._certificate(),
            username=self.config.username or None,
            clientkey=self.config.clientkey or None,
            application_id=self.config.hue_application_id or None,
        )

    def _sender_for_settings(self, settings: HueSettings) -> HueSender:
        psk_identity, client_key = _stream_login(settings.access)
        return HueSender(
            destination=settings.access.address,
            psk_identity=psk_identity,
            client_key=client_key,
            entertainment_id=settings.entertainment_id,
            channel_ids=settings.channel_ids,
            port=settings.port,
            connect_timeout=settings.connect_timeout,
            send_timeout=settings.send_timeout,
            close_timeout=settings.close_timeout,
        )

    def _control_settings(self, destination: IPv4Address) -> HueControlSettings:
        """What the control plane uses now. The caller holds device_lock."""
        return HueControlSettings(
            access=self._access(destination), group_name=self.config.group_name
        )

    def _shutdown_time_left(self) -> float | None:
        """Seconds the bridge still has to answer, or None unless the
        device is being shut down. Once there are none left, it gives
        LAST_TRY_S more, one time, and after that raises ConnectionError.
        Runs in the executor."""
        if self._shutdown_ends_at is None:
            return None
        time_left = self._shutdown_ends_at - time.monotonic()
        if time_left > 0:
            return time_left
        if self._last_try_given:
            raise ConnectionError("LedFx stops waiting for the Hue bridge")
        self._last_try_given = True
        self._shutdown_ends_at = time.monotonic() + LAST_TRY_S
        return LAST_TRY_S

    def _request_timeout(self) -> tuple[float, float]:
        """The timeouts for one request: together at most the time left."""
        connect, read = REQUEST_TIMEOUT_S
        time_left = self._shutdown_time_left()
        if time_left is None:
            return connect, read
        return min(connect, time_left / 2), min(read, time_left / 2)

    def _https_request(
        self,
        access: BridgeAccess,
        method: str,
        endpoint: str,
        data: dict[str, JsonValue] | None = None,
    ) -> tuple[object, Mapping[str, str]]:
        # Preserve Hue's existing certificate policy, with bounded HTTPS only.
        timeout = self._request_timeout()
        username = access.username
        try:
            with _requests_to(access.certificate) as send:
                response = send(
                    method,
                    f"https://{address_text(access.address)}/{endpoint.lstrip('/')}",
                    json=data,
                    headers={"hue-application-key": username} if username else {},
                    timeout=timeout,
                    verify=False,
                    allow_redirects=False,
                )
            if response.status_code in (401, 403):
                raise HueRejected(
                    "Hue bridge refused the credentials",
                    told=Message(
                        "hue_login_not_accepted",
                        "The Hue bridge does not accept LedFx's login.",
                    ),
                )
            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                raise HueHttpError("Hue HTTPS request rejected")
            return cast(object, response.json()), response.headers
        except requests.exceptions.SSLError:
            if access.certificate is not None:
                raise HueAnotherBridge("Another Hue bridge answered") from None
            raise ConnectionError("Hue HTTPS request failed") from None
        except requests.HTTPError:
            raise HueHttpError("Hue HTTPS request failed") from None
        except requests.RequestException:
            # requests errors include the URL; v1 endpoints contain a credential.
            raise ConnectionError("Hue HTTPS request failed") from None

    def _zone_action_sync(
        self, lease: HueZoneLease, action: Literal["start", "stop"]
    ) -> None:
        """Ask the bridge to start or stop lease's zone. A zone started for
        another device since is that device's to stop: left alone. Runs in
        the executor."""
        time_left = self._shutdown_time_left()
        if not lease.zone.lock.acquire(timeout=-1 if time_left is None else time_left):
            raise ConnectionError("another request for the Hue zone is running")
        try:
            if action == "stop" and lease.zone.started_for is not lease:
                lease.started = False
                return
            self._request_zone_action(lease, action)
            # Record the start in the worker, even if the waiter was cancelled.
            lease.started = action == "start"
            lease.zone.started_for = lease if lease.started else None
        finally:
            lease.zone.lock.release()

    def _request_zone_action(
        self, lease: HueZoneLease, action: Literal["start", "stop"]
    ) -> None:
        settings = lease.settings
        endpoint = (
            f"/clip/v2/resource/entertainment_configuration/{settings.entertainment_id}"
        )
        response, _ = self._https_request(
            settings.access,
            "PUT",
            endpoint,
            {"action": action},
        )
        try:
            errors = _object(response).get("errors")
        except TypeError:
            # A reply Hue cannot use: as if the bridge did not answer.
            raise ConnectionError("Hue zone action reply unexpected") from None
        if errors:
            raise HueZoneActionRejected(
                "Hue zone action rejected",
                told=Message(
                    "hue_area_not_started",
                    "The Hue bridge refused to start the entertainment area.",
                ),
            )

    def _start_zone_sync(self, lease: HueZoneLease) -> None:
        """Start a zone. Raises HueBusy if the bridge refuses while another
        app streams. Runs in the executor."""
        try:
            self._zone_action_sync(lease, "start")
        except HueZoneActionRejected:
            if self._streams_a_zone(lease.settings):
                raise HueBusy("another app streams to the Hue bridge") from None
            raise

    def _streams_a_zone(self, settings: HueSettings) -> bool:
        """Whether any of the bridge's zones is being streamed to. Any
        counts: a bridge streams only so many at once. Runs in the
        executor."""
        response, _ = self._https_request(
            settings.access,
            "GET",
            "/clip/v2/resource/entertainment_configuration",
        )
        try:
            zones = [_object(zone) for zone in _items(_object(response).get("data"))]
        except TypeError:
            raise ConnectionError("Hue zone list unexpected") from None
        return any(zone.get("status") == "active" for zone in zones)

    def _let_go_of_zones(self) -> None:
        """The bridge that they were started at can't be asked to stop them any more."""
        for lease in self._leases:
            lease.is_lost = True
        self._failed_leases.clear()

    async def _stop_failed_zones(self, attempt: OpenAttempt) -> None:
        """Stop the zones whose stop failed, trying each ZONE_STOP_TRIES
        times. Raises OutputNotReady while one is not stopped. Each is taken off the list while
        its stop runs, and put back if it fails, so a shutdown and an open
        never stop one zone twice. It gives up once the open's attempt goes
        stale. Loop only."""
        while self._failed_leases:
            lease = self._failed_leases.pop(0)
            try:
                if self._use_access_of_now(lease):
                    await self._run_blocking(self._stop_zone_sync, lease, attempt)
            finally:
                if lease.is_to_stop:
                    await self._stop_zone_later(lease)
            if lease.is_to_stop:
                told = lease.not_stopped_because
                raise OutputNotReady("an earlier Hue zone did not stop", told=told)

    @override
    def keep_to(self, hub: HubEntry) -> None:
        with self.device_lock:
            known = self._certificate()
            if hub.certificate == known or hub.address != self.config.ip_address:
                return
            self._known_bridge = (
                None if hub.certificate is None else KnownBridge(hub.certificate)
            )
        if known is not None:
            self._let_go_of_zones()

    def bridge_moved(self, address: Host, certificate: str) -> None:
        """The same bridge, with this certificate, is at address now: go on there.
        A plain change of the address can mean another bridge, which must not get
        this one's login. Loop only."""
        self._next_bridge = KnownBridge(certificate, self._addresses_of_bridge())
        try:
            self.update_config({"ip_address": address}, runtime=True)
        finally:
            self._next_bridge = None

    def bridge_paired(
        self, address: Host, certificate: str, login: HubLogin, *, is_another: bool
    ) -> None:
        """The bridge with this certificate has given LedFx this login: use them from
        now on. is_another: it is not the one that this device had. Loop only."""
        if is_another:
            self._let_go_of_zones()
            self._next_bridge = KnownBridge(certificate)
        else:
            self._next_bridge = KnownBridge(certificate, self._addresses_of_bridge())
        try:
            self.update_config(
                {"ip_address": address, **login.model_dump()}, runtime=True
            )
        finally:
            self._next_bridge = None

    def _use_access_of_now(self, lease: HueZoneLease) -> bool:
        """Its bridge may have a new address since the zone was started: under the same
        host name, or because it moved. It may have made a new login too, and
        forgotten the one before. Whether the bridge can be asked: not while LedFx
        doesn't know where it is now, as another one can be where it was. Loop only."""
        host = lease.settings.access.host
        with self.device_lock:
            if host not in self._addresses_of_bridge():
                return True
            has_moved = host != self.config.ip_address
            address = self._destination
            if address is None and _is_address(self.config.ip_address):
                address = IPv4Address(self.config.ip_address)  # not looked up yet
            access = None if address is None else self._access(address)
        if access is None or access.username is None:
            return not has_moved
        lease.settings = replace(lease.settings, access=access)
        return True

    def _addresses_of_bridge(self) -> frozenset[Host]:
        """Where the bridge of this device is, and was."""
        here = frozenset({self.config.ip_address})
        if self._known_bridge is None:
            return here
        return here | self._known_bridge.earlier_addresses

    def _stop_zone_sync(self, lease: HueZoneLease, attempt: OpenAttempt | None) -> None:
        """Try to stop one zone, up to ZONE_STOP_TRIES times: lease.started
        is false once it stopped. Runs in the executor, all tries in one
        call, so a cancel of the waiter doesn't cut them short."""
        for _ in range(ZONE_STOP_TRIES):
            is_stale = attempt is not None and not attempt.is_current()
            if is_stale or not lease.is_to_stop:
                return
            try:
                self._zone_action_sync(lease, "stop")
            except Exception as error:  # noqa: BLE001 - contain arbitrary control-plane failures
                is_another = isinstance(error, HueAnotherBridge)
                lease.not_stopped_because = ANOTHER_BRIDGE if is_another else None
                _LOGGER.warning("Hue zone cleanup retry failed")
            else:
                return

    async def _stop_zone_later(self, lease: HueZoneLease) -> None:
        """Leave a zone whose stop failed for the next open, or _drain, to
        stop. Once _drain has begun, nothing may look at the list again, so
        the zone is tried again here. Loop only."""
        if not self._draining:
            self._failed_leases.append(lease)
        elif self._use_access_of_now(lease):
            await self._run_blocking(self._stop_zone_sync, lease, None)

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Check the bridge and discover the entertainment zone: its id,
        its channels and their positions. A new channel count refits the
        virtuals on the device. Raises OutputUnsupported until the device
        is paired, or if the zone is missing or the bridge too old, and
        OutputNotReady if the bridge does not answer."""
        with self.device_lock:
            settings = self._control_settings(destination)
        if settings.access.username is None:
            raise OutputUnsupported(
                "Hue is not paired with its bridge",
                told=Message(
                    "hue_bridge_not_paired", "LedFx is not paired with the Hue bridge."
                ),
            )
        try:
            with self._asking(destination, no_answer=OSError, answered=HueHttpError):
                zone = await self._run_blocking(self._discover_zone, settings)
        except (HueRejected, HueAppNeeded) as error:
            raise OutputUnsupported(str(error), told=error.told) from None
        except ValueError as problem:
            # Messages written here, with no credential in them.
            raise OutputUnsupported(str(problem)) from None
        except HueAnotherBridge as error:
            raise OutputNotReady(str(error), told=error.told) from None
        except (OSError, TypeError):
            # Also a reply of a shape Hue cannot use (_object, _items).
            raise OutputNotReady("Hue bridge did not answer its discovery") from None
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("superseded while discovering the Hue zone")
            # None until the zone was first discovered.
            stored_count = self.config.as_dict().get("pixel_count")
            channel_count_changed = len(zone.channel_ids) != stored_count
            if stored_count is None:
                # Added just now: the user's own rate is kept after.
                refresh_rate = FIRST_REFRESH_RATE
            else:
                refresh_rate = self.config.refresh_rate
            self._set_config_values(
                entertainment_id=zone.entertainment_id,
                hue_application_id=zone.application_id,
                channel_ids=zone.channel_ids,
                pixel_count=len(zone.channel_ids),
                pixel_lights=zone.pixel_lights,
                group_id=zone.group_id,
                refresh_rate=refresh_rate,
            )
        if channel_count_changed:
            # Outside device_lock: the virtuals take their own locks.
            self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))

    def _zone_was_discovered(self) -> bool:
        """Whether the config holds a zone discovered before: its channels,
        and the channel count that matches them, from which a virtual can
        be made. A count the client gave alone is not enough. Call it
        holding device_lock."""
        channel_ids = self.config.channel_ids
        if not channel_ids:
            return False
        return self.config.as_dict().get("pixel_count") == len(channel_ids)

    def _discover_zone(self, settings: HueControlSettings) -> HueZone:
        """Check the bridge's firmware, then discover the zone. Runs in the
        executor."""
        self._check_hue_bridge(settings)
        return self._discover(settings)

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> HueOutput:
        """Start the zone, then connect the DTLS stream. A failure, or a
        change of mind, on the way stops what was started."""
        await self._stop_failed_zones(attempt)
        with self.device_lock:
            # Stopping the earlier zone can take seconds: don't start this
            # one if the attempt went stale meanwhile.
            if not attempt.is_current():
                raise OutputNotReady("superseded while an earlier Hue zone stopped")
            try:
                settings = self._settings_snapshot(destination)
            except ValueError:
                # Until pairing stores the credentials and the zone. The
                # error can quote a credential: never interpolate it.
                raise OutputUnsupported(
                    "Hue is not paired with its bridge",
                    told=Message(
                        "hue_bridge_not_paired",
                        "LedFx is not paired with the Hue bridge.",
                    ),
                ) from None
        lease = HueZoneLease(settings, shared_zone(settings))
        self._leases.add(lease)
        sender: HueSender | None = None
        try:
            with self._asking(destination, no_answer=OSError, answered=HueHttpError):
                await self._run_blocking(self._start_zone_sync, lease)
            with self.device_lock:
                # The zone start can take seconds: don't connect if the
                # attempt went stale meanwhile (deactivate, a config
                # change, shutdown).
                if not attempt.is_current():
                    raise OutputNotReady("superseded while the Hue zone started")
                sender = self._sender_for_settings(settings)
                self._connecting = (sender, attempt)
            try:
                await self._run_blocking(sender.connect)
            finally:
                with self.device_lock:
                    self._connecting = None
        except HueRejected as error:
            await self._stop_session(lease, sender)
            raise OutputUnsupported(str(error), told=error.told) from None
        except HueBusy as busy:
            await self._stop_session(lease, sender)
            raise OutputNotReady(
                str(busy),
                told=Message(
                    "hue_bridge_in_use", "Another app is streaming to the Hue bridge."
                ),
            ) from None
        except HueAnotherBridge as error:
            await self._stop_session(lease, sender)
            raise OutputNotReady(str(error), told=error.told) from None
        except OSError:
            await self._stop_session(lease, sender)
            # Native and HTTPS errors can carry credentials.
            raise OutputNotReady("Hue bridge did not start streaming") from None
        except BaseException:
            await self._stop_session(lease, sender)
            raise
        output = HueOutput(sender, lease)
        output.service = asyncio.create_task(self._keep_alive(output))
        return output

    @override
    def _interrupt_open(self) -> None:
        """Close the sender whose DTLS connect is running: its connect
        raises at once, and _connect_to stops the zone. The stale open may
        have ended already: the connect of the next one is left alone.
        Loop only."""
        with self.device_lock:
            connecting = self._connecting
        if connecting is None:
            return
        sender, attempt = connecting
        if attempt.is_current():
            return
        closing = asyncio.create_task(self._run_blocking(sender.close))
        self._interrupts.add(closing)
        closing.add_done_callback(self._interrupts.discard)

    async def _keep_alive(self, output: HueOutput) -> None:
        """Keep the stream alive every 0.1 s while it is open. The keepalive
        is a DTLS send that can wait up to the send timeout, so it runs in
        the executor, not on the loop."""
        while True:
            await asyncio.sleep(0.1)
            try:
                await self._run_blocking(output.sender.service)
            except OSError:
                self._supervisor.report_lost(output, "Hue stream failed")
                return
            except Exception:
                _LOGGER.exception("Device %s: the Hue keepalive failed", self.log_name)
                self._supervisor.report_lost(output, "Hue keepalive failed")
                return

    @override
    async def _disconnect(self, output: HueOutput) -> None:
        """Stop the keepalive, close the stream, then stop the zone. The
        core may cancel this at shutdown: each step still runs."""
        try:
            if output.service is not None:
                output.service.cancel()
                await asyncio.wait({output.service})
        finally:
            await self._stop_session(output.lease, output.sender)

    async def _stop_session(
        self, lease: HueZoneLease, sender: HueSender | None
    ) -> None:
        """Close the stream, then stop the zone if it started, even if
        cancelled meanwhile. A zone whose stop fails is stopped before the
        next one starts, or by _drain. Loop only."""
        try:
            if sender is not None:
                await self._run_blocking(sender.close)
        except Exception:  # noqa: BLE001 - the zone must still stop
            _LOGGER.warning("Hue sender close failed")
        finally:
            if lease.is_to_stop:
                await self._stop_started_zone(lease)

    async def _stop_started_zone(self, lease: HueZoneLease) -> None:
        try:
            if self._use_access_of_now(lease):
                await self._run_blocking(self._zone_action_sync, lease, "stop")
        except Exception:  # noqa: BLE001 - _stop_zone_later tries again
            _LOGGER.warning("Hue zone cleanup failed")
        finally:
            # The worker records a stop, even one whose waiter was cancelled.
            if lease.is_to_stop:
                await self._stop_zone_later(lease)

    @override
    def _shutdown_begins(self) -> None:
        # One limit for every request from here on, so that a bridge that
        # has gone does not hold up LedFx's exit for each of them. If the
        # zone is not stopped by then, it is left as it is.
        self._shutdown_ends_at = time.monotonic() + SHUTDOWN_LIMIT_S

    @override
    async def _drain(self) -> None:
        # From here on, a zone whose stop fails is tried again at once
        # (_stop_zone_later): an open or close may still be running, past
        # _stop_output's wait for it.
        self._draining = True
        if self._interrupts:
            await asyncio.wait(set(self._interrupts))
        while self._failed_leases:
            lease = self._failed_leases.pop(0)
            if self._use_access_of_now(lease):
                await self._run_blocking(self._stop_zone_sync, lease, None)
        await super()._drain()

    def _hue_register(self, settings: HueControlSettings) -> HueCredentials | None:
        """Pair with the bridge if the device has no credentials, or the
        bridge revoked them: the new credentials, or None if the stored
        ones stand. Runs in the executor."""
        access = settings.access
        if not access.username or not access.clientkey:
            return self._new_credentials(settings)
        response, _ = self._https_request(access, "GET", f"api/{access.username}")
        if isinstance(response, list) and any(
            "error" in _object(item) for item in _items(response)
        ):
            return self._new_credentials(settings)
        return None

    def _new_credentials(self, settings: HueControlSettings) -> HueCredentials:
        response, _ = self._https_request(
            settings.access.without_login(),
            "POST",
            "api",
            {
                "devicetype": f"LedFx#{settings.group_name}",
                "generateclientkey": True,
            },
        )
        result = _object(_items(response)[0])
        if "success" not in result:
            raise LinkButtonNotPressed(
                "Press the Hue Bridge Link Button and retry",
                told=HUE_BUTTON_NOT_PRESSED,
            )
        credentials = _object(result["success"])
        return HueCredentials(
            username=_text(credentials.get("username")),
            clientkey=_text(credentials.get("clientkey")),
        )

    def _check_hue_bridge(self, settings: HueControlSettings) -> None:
        response, _ = self._https_request(settings.access, "GET", "api/config")
        if int(_text(_object(response).get("swversion"))) < 1948086000:
            raise HueAppNeeded(
                "Update the Hue Bridge firmware using the Hue App",
                told=Message(
                    "hue_firmware_too_old",
                    "The Hue bridge's firmware is too old. Update it in the Hue app.",
                ),
            )

    def _discover(self, settings: HueControlSettings) -> HueZone:
        response, _ = self._https_request(
            settings.access, "GET", "/clip/v2/resource/entertainment_configuration"
        )
        groups = [_object(group) for group in _items(_object(response).get("data"))]
        group = next(
            (
                g
                for g in groups
                if str(
                    _object(g.get("metadata", {})).get("name", g.get("name", ""))
                ).lower()
                == settings.group_name.lower()
            ),
            None,
        )
        if group is None:
            raise HueAppNeeded(
                "Set up the requested Hue Entertainment zone in the Hue App",
                told=Message(
                    "hue_area_not_found",
                    "The Hue bridge has no entertainment area with this name. Create "
                    "one in the Hue app.",
                ),
            )
        identifier = _text(group.get("id"))
        response, _ = self._https_request(
            settings.access,
            "GET",
            f"/clip/v2/resource/entertainment_configuration/{identifier}",
        )
        zone_data = _items(_object(response).get("data"))
        if not zone_data:
            raise TypeError("Unexpected Hue response")
        channels = _items(_object(zone_data[0]).get("channels"))
        lights: dict[str, list[float]] = {}
        ids: list[int] = []
        for item in channels:
            channel = _object(item)
            channel_id = channel.get("channel_id")
            if type(channel_id) is not int or not 0 <= channel_id <= 255:
                raise ValueError("Invalid Hue channel ID")
            ids.append(channel_id)
            position = _object(channel.get("position"))
            point: list[float] = []
            for axis in ("x", "y", "z"):
                value = _finite_number(position.get(axis))
                if value is None:
                    raise TypeError("Invalid Hue channel position")
                point.append(value)
            lights[str(channel_id)] = point
        if not 1 <= len(ids) <= 256 or len(set(ids)) != len(ids):
            raise ValueError("Invalid Hue channel mapping")
        identity = settings.access.application_id
        if not identity:
            _, headers = self._https_request(settings.access, "GET", "/auth/v1")
            identity = _text(headers.get("hue-application-id"))
        return HueZone(
            entertainment_id=identifier,
            application_id=identity,
            channel_ids=tuple(ids),
            pixel_lights=lights,
            group_id=str(group.get("id_v1", "")).rsplit("/", 1)[-1],
        )

    @override
    async def async_initialize(self) -> None:
        """Look the bridge up, then pair with it if the device has no
        credentials, or the bridge revoked them. Pairing needs the
        bridge's link button, so it runs when the device is added (failing
        with ValueError until the button is pressed) or loaded, not on
        every open. Then discover the zone, as the first open would:
        adding a device whose zone is missing fails with ValueError, as it
        did when discovery ran here, and so does adding one whose zone
        could not be discovered (its bridge did not resolve or answer)
        and that holds no zone discovered before."""
        # First, so the bridge's address is known even if it does not
        # answer: adding the same bridge again is then refused.
        await self.resolve_address()
        with self.device_lock:
            owner = self.config
            destination = self._destination
            settings = (
                None if destination is None else self._control_settings(destination)
            )
            pairing_config = self._supervisor.config_ticket()
        try:
            credentials = None
            if settings is not None and destination is not None:
                with self._asking(
                    destination, no_answer=OSError, answered=HueHttpError
                ):
                    credentials = await self._run_blocking(self._hue_register, settings)
        except ConnectionError as error:
            # The bridge did not answer: show the device offline until a
            # lookup or an open reaches it. Unless its config changed
            # meanwhile: the failure is then the old bridge's.
            if pairing_config.is_current():
                told = error.told if isinstance(error, HueAnotherBridge) else None
                self._supervisor.report_lookup(found=False, told=told)
            raise
        if credentials is not None:
            # The application id belongs to the old username.
            self.update_config(
                {
                    "username": credentials.username,
                    "clientkey": credentials.clientkey,
                    "hue_application_id": None,
                },
                _expected_config=owner,
            )
        try:
            await self._prepare_after_adding()
        except OutputNotReady as reason:
            with self.device_lock:
                discovered = self._zone_was_discovered()
            if not discovered:
                # Without the zone's channel count, no virtual can be made
                # for the device: refuse it rather than add it half made.
                raise BadValue(
                    reason.told or AREA_NOT_READ,
                    v1_text=f"Hue zone not discovered: {reason}",
                ) from None
            _LOGGER.info(
                "Device %s: zone not discovered yet: %s", self.log_name, reason
            )
        except OutputUnsupported as problem:
            raise BadValue(
                problem.told or AREA_NOT_READ, v1_text=str(problem)
            ) from None
