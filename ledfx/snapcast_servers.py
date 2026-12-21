"""The Snapcast servers that LedFx can take its audio from."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ledfx.configuration.models import SnapcastServerConfig
from ledfx.errors import InUse, Invalid, NotFound
from ledfx.snapcast.config import build_server_config
from ledfx.utils import generate_id

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


class SnapcastServers:
    """Owner of config.snapcast_servers. Each change is saved and reaches the
    audio devices at once, and a server's open stream too. Loop only."""

    def __init__(self, ledfx: LedFxCore) -> None:
        self._ledfx = ledfx

    def all(self) -> dict[str, SnapcastServerConfig]:
        """Every server by its id."""
        return self._ledfx.config.snapcast_servers

    def get_or_raise(self, server_id: str) -> SnapcastServerConfig:
        server = self.all().get(server_id)
        if server is None:
            raise NotFound("Snapcast server", server_id)
        return server

    def add(self, name: str, settings: Mapping[str, object]) -> str:
        """Add a server and return its id, which it gets from name. Raises
        Invalid for bad settings, and InUse when a server has that id."""
        server = _checked_server(settings)
        server_id = generate_id(name)
        if server_id in self.all():
            msg = f"Server '{server_id}' already exists"
            raise InUse(msg, "snapcast_server", server_id)
        self.all()[server_id] = server
        self._save_and_load()
        return server_id

    def update(self, server_id: str, changes: Mapping[str, object]) -> None:
        """Change a server's settings: those in changes, by name. An open
        stream of the server starts again with them. Raises NotFound, and
        Invalid for a bad value."""
        old = self.get_or_raise(server_id)
        new = _checked_server(changes, old)
        self.all()[server_id] = new
        self._save_and_load()
        if new != old:
            # The stream reads its server's settings when it opens.
            self._ledfx.audio_service.restart_snapcast_stream(server_id)

    def remove(self, server_id: str) -> None:
        """Forget a server and close its stream. Raises NotFound."""
        self.get_or_raise(server_id)
        del self.all()[server_id]
        self._save_and_load()
        self._ledfx.audio_service.close_snapcast_stream(server_id)

    def _save_and_load(self) -> None:
        self._ledfx.config_store.request_save()
        self._ledfx.load_snapcast_servers()


def _checked_server(
    settings: Mapping[str, object], old: SnapcastServerConfig | None = None
) -> SnapcastServerConfig:
    """The server with settings, over those of old. Other keys are ignored.
    Raises Invalid."""
    existing = None if old is None else old.model_dump()
    entry, reason = build_server_config(settings, existing)
    if entry is None:
        raise Invalid(reason)
    return SnapcastServerConfig.model_validate(entry)
