"""MPRIS (Media Player Remote Interfacing Specification) Now Playing provider.

Linux-only. Connects to the D-Bus session bus, and tells the service of every MPRIS
player there. The service chooses which one shows.
"""

import asyncio
import logging
import re
import sys
from typing import TYPE_CHECKING

try:
    from dbus_fast import MessageType
    from dbus_fast.aio import MessageBus
    from dbus_fast.message import Message
except ImportError:  # pragma: no cover - exercised on non-linux/no-dbus-fast envs
    MessageType = None
    MessageBus = None
    Message = None

from ledfx.loop_thread import log_failure_of
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.sources import Source, add_source

if TYPE_CHECKING:
    from dbus_fast import Variant

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "mpris"
add_source(Source(SOURCE_ID, rank=2, is_switched=True))
_DBUS_DEST = "org.freedesktop.DBus"
_DBUS_PATH = "/org/freedesktop/DBus"
_DBUS_IFACE = "org.freedesktop.DBus"
_PROPS_IFACE = "org.freedesktop.DBus.Properties"
_MPRIS_PREFIX = "org.mpris.MediaPlayer2."
_MPRIS_PATH = "/org/mpris/MediaPlayer2"
_MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
# How Spotify's app names what is no song. No other player tells.
_SPOTIFY_NO_SONG = re.compile(r"(?:spotify:|/com/spotify/)(?:ad|episode)[:/]")
# It repeats what another player says.
_PLAYERCTLD = "org.mpris.MediaPlayer2.playerctld"
# One that hangs doesn't hold up the others for longer.
PLAYER_ANSWERS_IN_S = 2.0


class MPRISNowPlayingProvider:
    """Linux MPRIS Now Playing provider."""

    def __init__(self, ledfx):
        self._ledfx = ledfx
        self._loop = None
        self._bus = None
        self._init_task = None
        self._push_task = None
        # By the player's address on the bus, such as :1.42: its names. Some have two.
        self._players: dict[str, set[str]] = {}
        self._changed: set[str] = set()
        self._name_owner_handler = None
        self._player_handler = None

    def start(self):
        """Start provider initialization on Linux."""
        if sys.platform != "linux":
            return
        if self._init_task is not None:
            return

        self._loop = asyncio.get_running_loop()
        self._init_task = asyncio.ensure_future(self._initialize())
        log_failure_of(self._init_task)

    def stop(self):
        """Stop provider and disconnect from D-Bus if connected."""
        if self._push_task is not None:
            self._push_task.cancel()
            self._push_task = None

        if self._init_task is not None:
            self._init_task.cancel()
            self._init_task = None

        if self._bus is not None and self._name_owner_handler is not None:
            try:
                self._bus.remove_message_handler(self._name_owner_handler)
            except Exception:  # noqa: BLE001, S110
                pass
        if self._bus is not None and self._player_handler is not None:
            try:
                self._bus.remove_message_handler(self._player_handler)
            except Exception:  # noqa: BLE001, S110
                pass
        self._name_owner_handler = None
        self._player_handler = None
        self._players.clear()
        self._changed.clear()

        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("MPRIS: error while disconnecting bus: %s", exc)
            self._bus = None

    async def _initialize(self):
        """Connect to session D-Bus and set up player discovery hooks."""
        if MessageBus is None:
            _LOGGER.debug("MPRIS: dbus-fast not installed; provider disabled")
            return

        try:
            self._bus = await MessageBus().connect()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("MPRIS: failed to connect to session D-Bus: %s", exc)
            return

        _LOGGER.info("MPRIS: connected to session D-Bus")

        await self._install_name_owner_subscription()
        await self._install_player_subscription()
        await self._follow_open_players()

    async def _install_name_owner_subscription(self):
        """Subscribe to DBus NameOwnerChanged and attach message handler."""
        if self._bus is None:
            return

        rule = (
            "type='signal',"
            f"sender='{_DBUS_DEST}',"
            f"interface='{_DBUS_IFACE}',"
            "member='NameOwnerChanged'"
        )

        _reply = await self._call_method(
            destination=_DBUS_DEST,
            path=_DBUS_PATH,
            interface=_DBUS_IFACE,
            member="AddMatch",
            signature="s",
            body=[rule],
        )

        if _reply is None:
            _LOGGER.warning(
                "MPRIS: failed to register DBus NameOwnerChanged match rule: %s",
                rule,
            )
            return

        def _on_message(message):
            if (
                message.message_type != MessageType.SIGNAL
                or message.interface != _DBUS_IFACE
                or message.member != "NameOwnerChanged"
                or message.path != _DBUS_PATH
            ):
                return

            if not message.body or len(message.body) != 3:
                return

            name, closed, opened = message.body
            if not isinstance(name, str) or not name.startswith(_MPRIS_PREFIX):
                return

            if closed:
                self._forget(name, closed)
            if opened:
                self._follow(name, opened)

        self._name_owner_handler = _on_message
        self._bus.add_message_handler(self._name_owner_handler)

    async def _follow_open_players(self) -> None:
        names = await self._list_mpris_players()
        owners = await asyncio.gather(*map(self._get_name_owner, names))
        for name, owner in zip(names, owners, strict=True):
            if owner is not None:
                self._follow(name, owner)

    def _follow(self, name: str, owner: str) -> None:
        if name == _PLAYERCTLD:
            return
        _LOGGER.info("MPRIS: player opened: %s (%s)", name, owner)
        self._players.setdefault(owner, set()).add(name)
        self._schedule_push_metadata(owner)

    def _forget(self, name: str, owner: str) -> None:
        names = self._players.get(owner)
        if names is None:
            return
        names.discard(name)
        if names:
            return
        _LOGGER.info("MPRIS: player closed: %s (%s)", name, owner)
        del self._players[owner]
        self._ledfx.now_playing.clear(self._source_id_of(owner))

    @staticmethod
    def _source_id_of(owner: str) -> str:
        """Such as mpris:1.42. The address of a player stays the same while it runs."""
        return f"{SOURCE_ID}{owner}"

    async def _install_player_subscription(self):
        """Subscribe to what players tell: a property that changed, and a jump
        in the track."""
        if self._bus is None:
            return

        for interface, member in (
            (_PROPS_IFACE, "PropertiesChanged"),
            (_MPRIS_PLAYER_IFACE, "Seeked"),
        ):
            rule = (
                "type='signal',"
                f"interface='{interface}',"
                f"member='{member}',"
                f"path='{_MPRIS_PATH}'"
            )
            reply = await self._call_method(
                destination=_DBUS_DEST,
                path=_DBUS_PATH,
                interface=_DBUS_IFACE,
                member="AddMatch",
                signature="s",
                body=[rule],
            )
            if reply is None:
                _LOGGER.warning("MPRIS: failed to register DBus match rule: %s", rule)

        def _on_message(message):
            if (
                message.message_type != MessageType.SIGNAL
                or message.path != _MPRIS_PATH
            ):
                return

            if message.sender not in self._players:
                return

            signal = (message.interface, message.member)
            seeked = signal == (_MPRIS_PLAYER_IFACE, "Seeked")
            changed = (
                signal == (_PROPS_IFACE, "PropertiesChanged")
                and message.body
                and message.body[0] == _MPRIS_PLAYER_IFACE
            )
            if seeked or changed:
                self._schedule_push_metadata(message.sender)

        self._player_handler = _on_message
        self._bus.add_message_handler(self._player_handler)

    def _schedule_push_metadata(self, owner: str) -> None:
        if self._loop is None:
            return

        # A change that comes in during a push, often a pause, needs one more:
        # the player may have answered before it.
        self._changed.add(owner)
        if self._push_task is not None and not self._push_task.done():
            return

        self._push_task = asyncio.ensure_future(self._push_until_current())
        log_failure_of(self._push_task)

    async def _push_until_current(self) -> None:
        while self._changed:
            owners = list(self._changed)
            self._changed.clear()
            answers = await asyncio.gather(*map(self._read_properties, owners))
            tracks = [
                (owner, self._track_of(props))
                for owner, props in zip(owners, answers, strict=True)
                if props is not None
            ]
            # The first shows at once, so one that plays goes before the others.
            tracks.sort(key=lambda each: each[1] is None or each[1].playing is False)
            for owner, track in tracks:
                if owner not in self._players:
                    continue  # closed meanwhile
                source_id = self._source_id_of(owner)
                if track is None:
                    self._ledfx.now_playing.clear(source_id)
                else:
                    self._ledfx.now_playing.set_metadata(source_id, track)

    async def _list_mpris_players(self):
        """Return all running bus names that implement MPRIS."""
        reply = await self._call_method(
            destination=_DBUS_DEST,
            path=_DBUS_PATH,
            interface=_DBUS_IFACE,
            member="ListNames",
        )
        if reply is None or not reply.body:
            return []

        names = reply.body[0]
        if not isinstance(names, list):
            return []

        return [
            name
            for name in names
            if isinstance(name, str) and name.startswith(_MPRIS_PREFIX)
        ]

    async def _get_name_owner(self, bus_name):
        """Resolve a well-known bus name to its unique owner name."""
        reply = await self._call_method(
            destination=_DBUS_DEST,
            path=_DBUS_PATH,
            interface=_DBUS_IFACE,
            member="GetNameOwner",
            signature="s",
            body=[bus_name],
        )
        if reply is None or not reply.body:
            return None

        owner = reply.body[0]
        return owner if isinstance(owner, str) else None

    async def _read_properties(self, owner: str) -> dict[str, "Variant"] | None:
        reply = await self._call_method(
            destination=owner,
            path=_MPRIS_PATH,
            interface=_PROPS_IFACE,
            member="GetAll",
            signature="s",
            body=[_MPRIS_PLAYER_IFACE],
        )
        if reply is None or not reply.body:
            return None

        props = reply.body[0]
        return props if isinstance(props, dict) else None

    def _track_of(self, props: dict[str, "Variant"]) -> TrackMetadata | None:
        """None when the player is stopped, also if it still names its last track."""
        status = self._variant_value(props.get("PlaybackStatus"))
        if status == "Stopped":
            return None

        metadata = self._variant_value(props.get("Metadata")) or {}
        if not isinstance(metadata, dict):
            metadata = {}

        title = self._as_text(self._variant_value(metadata.get("xesam:title")))

        artists = self._variant_value(metadata.get("xesam:artist"))
        artist = None
        if isinstance(artists, list) and artists:
            artist = self._as_text(artists[0])
        elif isinstance(artists, str):
            artist = self._as_text(artists)

        album = self._as_text(self._variant_value(metadata.get("xesam:album")))
        track_id_raw = self._variant_value(metadata.get("mpris:trackid"))
        track_id = self._as_text(track_id_raw)

        # Free timing: all of it arrived in the reply above, in microseconds. No
        # player tells of its position as the track goes on, and nothing here asks:
        # the service counts on by itself until the next change or jump.
        duration = None
        length_us = self._variant_value(metadata.get("mpris:length"))
        if isinstance(length_us, (int, float)) and length_us > 0:
            duration = length_us / 1_000_000
        position = None
        position_us = self._variant_value(props.get("Position"))
        if isinstance(position_us, (int, float)) and position_us >= 0:
            position = position_us / 1_000_000

        return TrackMetadata(
            source_id=SOURCE_ID,
            title=title,
            artist=artist,
            album=album,
            track_id=track_id,
            is_song=_SPOTIFY_NO_SONG.match(track_id or "") is None,
            position=position,
            duration=duration,
            playing=(status == "Playing") if status is not None else None,
        )

    @staticmethod
    def _variant_value(value):
        """Return dbus-fast Variant.value if present, else the input value."""
        return getattr(value, "value", value)

    @staticmethod
    def _as_text(value):
        """Convert value to trimmed text or None."""
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    async def _call_method(
        self,
        destination,
        path,
        interface,
        member,
        signature="",
        body=None,
    ):
        """Issue a low-level D-Bus method call and return the reply message."""
        if self._bus is None:
            return None

        if Message is None:
            return None

        if body is None:
            body = []

        try:
            async with asyncio.timeout(PLAYER_ANSWERS_IN_S):
                reply = await self._bus.call(
                    Message(
                        destination=destination,
                        path=path,
                        interface=interface,
                        member=member,
                        signature=signature,
                        body=body,
                    )
                )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            return None

        if reply.message_type == MessageType.ERROR:
            return None

        return reply
