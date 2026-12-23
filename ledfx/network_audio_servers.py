"""What the servers that send LedFx its audio have in common, whichever way they
send it. Each kind has an owner of its own: ledfx.sendspin_servers and
ledfx.snapcast_servers."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar, Generic, TypeVar

from ledfx.configuration.models import SendspinServerConfig, SnapcastServerConfig
from ledfx.effects.audio import AudioInputSource, NetworkSourceKind
from ledfx.errors import InUse, NotFound
from ledfx.events import (
    AudioDeviceListChangedEvent,
    Resource,
    ResourceChange,
    ResourceChangedEvent,
)
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message
from ledfx.names import NAME_IN_BODY, ensure_named

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

ServerConfigT = TypeVar("ServerConfigT", SendspinServerConfig, SnapcastServerConfig)


def server_id_of(name: str) -> str:
    """What a server of this name is stored and chosen by: "Living Room!" is
    "living-room". The selected audio device names it, so it has no other
    id."""
    words = re.sub("[^a-zA-Z0-9]", " ", name).lower().split()
    return "-".join(words) or "default"


class NetworkAudioServers(ABC, Generic[ServerConfigT]):
    """Owner of the servers of one kind in the config. Each change is saved and
    reaches the audio devices at once, and a server's open stream too. Loop
    only."""

    kind: ClassVar[NetworkSourceKind]
    resource: ClassVar[Resource]
    # The servers that AudioInputSource lists as audio devices, by id.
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
        devices_before = AudioInputSource.valid_device_indexes()
        self.listed.clear()
        for server_id, server in self.all().items():
            self.listed[server_id] = server.model_dump()
        if self.listed:
            _LOGGER.info("Loaded %s servers: %s", self.kind, ", ".join(self.listed))
        if AudioInputSource.valid_device_indexes() != devices_before:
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

    def _free_id(self, name: str) -> str:
        """The id of a new server of this name. Raises Invalid for a blank name,
        and InUse when a server has the id."""
        ensure_named(f"{self.kind} server", name, loc=NAME_IN_BODY)
        server_id = server_id_of(name)
        if server_id in self.all():
            raise InUse(
                Message(
                    "audio_server_id_taken",
                    '"{name}" gives the id "{id}", which another {kind} server has',
                    name=name,
                    id=server_id,
                    kind=self.kind,
                ),
                self.resource.value,
                server_id,
                with_ids=f"{self.kind} server '{server_id}' already exists",
            )
        return server_id

    def _store_new(self, server_id: str, server: ServerConfigT) -> None:
        """Add a server. If it is the chosen input, its stream opens when
        something wants sound: it may have been removed and added again."""
        self.all()[server_id] = server
        self._save_and_load()
        self._ledfx.audio_service.open_server_stream(self.kind, server_id)
        self._tell(server_id, "changed")

    def _replace(self, server_id: str, new: ServerConfigT) -> None:
        """Give a server its new settings. An open stream of the server starts
        again with them."""
        old = self.get_or_raise(server_id)
        self.all()[server_id] = new
        self._save_and_load()
        if new != old:
            # The stream reads its server's settings when it opens.
            self._ledfx.audio_service.restart_server_stream(self.kind, server_id)
            self._tell(server_id, "changed")

    def _tell(self, server_id: str, change: ResourceChange) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(self.resource, server_id, change)
        )

    def _save_and_load(self) -> None:
        self._ledfx.config_store.request_save()
        self.load()
