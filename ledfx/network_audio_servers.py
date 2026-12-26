"""What the servers that send LedFx its audio have in common, whichever way they
send it. Each kind has an owner of its own: ledfx.sendspin_servers and
ledfx.snapcast_servers."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from itertools import chain, count
from typing import TYPE_CHECKING, ClassVar, Generic, TypeVar

from ledfx import audio_devices
from ledfx.audio_devices import NetworkSourceKind
from ledfx.configuration.models import SendspinServerConfig, SnapcastServerConfig
from ledfx.errors import Conflict, NotFound
from ledfx.events import (
    AudioDeviceListChangedEvent,
    Resource,
    ResourceChange,
    ResourceChangedEvent,
)
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message
from ledfx.names import NAME_IN_BODY, ensure_unique_name, name_and_id

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

ServerConfigT = TypeVar("ServerConfigT", SendspinServerConfig, SnapcastServerConfig)


def server_id_of(name: str) -> str:
    """The id made from the first name of a server: "Living Room!" is "living-room".
    It stays when the name changes: the chosen audio input is stored with it."""
    words = re.sub("[^a-zA-Z0-9]", " ", name).lower().split()
    return "-".join(words) or "default"


def name_of(server_id: str, server: SendspinServerConfig | SnapcastServerConfig) -> str:
    """What people call a server: its id until somebody names it."""
    return server.server_name or server_id


class NetworkAudioServers(ABC, Generic[ServerConfigT]):
    """Owner of the servers of one kind in the config. Each change is saved and
    reaches the audio devices at once, and a server's open stream too. Loop
    only."""

    kind: ClassVar[NetworkSourceKind]
    resource: ClassVar[Resource]
    # The servers that ledfx.audio_devices lists as audio devices, by id.
    listed: ClassVar[dict[str, dict[str, object]]]

    def __init__(self, ledfx: LedFxCore) -> None:
        self._ledfx = ledfx

    @abstractmethod
    def all(self) -> dict[str, ServerConfigT]:
        """Every server by its id."""

    @abstractmethod
    def _reconcile_always_on(self) -> None:
        """Open the chosen server's stream if it is always on, or let go of one
        that nothing uses."""

    def load(self) -> None:
        """List the servers as audio devices, as the config has them now. The
        start calls it, and each change here."""
        assert_loop_thread(self._ledfx.loop)
        devices_before = audio_devices.valid_device_indexes()
        self.listed.clear()
        for server_id, server in self.all().items():
            self.listed[server_id] = server.model_dump()
        if self.listed:
            shown = (
                name_and_id(s.server_name, server_id)
                for server_id, s in self.all().items()
            )
            _LOGGER.info("Loaded %s servers: %s", self.kind, ", ".join(shown))
        if audio_devices.valid_device_indexes() != devices_before:
            self._ledfx.events.fire_event(AudioDeviceListChangedEvent())
        self._reconcile_always_on()

    def get_or_raise(self, server_id: str) -> ServerConfigT:
        server = self.all().get(server_id)
        if server is None:
            raise NotFound(f"{self.kind} server", server_id)
        return server

    def remove(self, server_id: str) -> None:
        """Forget a server and close its stream. Raises NotFound."""
        assert_loop_thread(self._ledfx.loop)
        self.get_or_raise(server_id)
        del self.all()[server_id]
        self._save_and_load()
        self._ledfx.audio_service.close_server_stream(self.kind, server_id)
        self._tell(server_id, "removed")

    def _ensure_free_name(self, name: str, renamed_id: str | None = None) -> None:
        """Raise Invalid for a blank name, and NameInUse when a server other than
        renamed_id has it."""
        names = {
            server_id: name_of(server_id, s) for server_id, s in self.all().items()
        }
        ensure_unique_name(
            self.resource.value, name, names, renamed_id, loc=NAME_IN_BODY
        )

    def _new_id(self, name: str) -> str:
        """The id of a new server of this name. "-1" and so on follow when another
        server has it: one that has a new name since, or one whose name differs only
        in what an id leaves out."""
        wanted = server_id_of(name)
        ids = chain([wanted], (f"{wanted}-{number}" for number in count(1)))
        return next(server_id for server_id in ids if server_id not in self.all())

    def _ensure_free_id(self, server_id: str) -> None:
        """Raise Conflict when a server has this id, which v1 gives itself."""
        if server_id in self.all():
            raise Conflict(
                Message(
                    "audio_server_exists",
                    "{kind} server '{id}' already exists",
                    kind=self.kind,
                    id=server_id,
                )
            )

    def _store_new(self, server_id: str, server: ServerConfigT) -> None:
        """Add a server. If it is the chosen input, its stream opens when
        something wants sound: it may have been removed and added again."""
        self.all()[server_id] = server
        self._save_and_load()
        self._ledfx.audio_service.open_server_stream(self.kind, server_id)
        self._tell(server_id, "changed")

    def _replace(self, server_id: str, new: ServerConfigT, name: str | None) -> None:
        """Give a server its new settings, and a name unless that is None. An open
        stream of the server starts again with new settings, not for a name."""
        old = self.get_or_raise(server_id)
        if name is not None:
            self._ensure_free_name(name, server_id)
            new = new.model_copy(update={"server_name": name})
        self.all()[server_id] = new
        has_new_settings = (
            new.model_copy(update={"server_name": old.server_name}) != old
        )
        if new != old and not has_new_settings:
            # Not load: with always-on it starts the search for the beat again.
            self._ledfx.config_store.request_save()
            if server_id in self.listed:
                self.listed[server_id] = new.model_dump()
        else:
            self._save_and_load()
        if has_new_settings:
            # The stream reads its server's settings when it opens.
            self._ledfx.audio_service.restart_server_stream(self.kind, server_id)
        if new != old:
            self._tell(server_id, "changed")
        if new.server_name != old.server_name:
            # The list of audio inputs shows it.
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.AUDIO_DEVICE, None)
            )

    def _tell(self, server_id: str, change: ResourceChange) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(self.resource, server_id, change)
        )

    def _save_and_load(self) -> None:
        self._ledfx.config_store.request_save()
        self.load()
