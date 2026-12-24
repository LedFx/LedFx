"""The Snapcast servers that LedFx can take its audio from."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import ClassVar

from typing_extensions import override

from ledfx.configuration.models import SnapcastServerConfig
from ledfx.effects.audio import SNAPCAST_SERVERS, NetworkSourceKind
from ledfx.errors import Invalid
from ledfx.events import Resource
from ledfx.flac import FLAC_AVAILABLE
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import BadValue
from ledfx.network_audio_servers import NetworkAudioServers
from ledfx.snapcast.config import build_server_config

_LOGGER = logging.getLogger(__name__)


class SnapcastServers(NetworkAudioServers[SnapcastServerConfig]):
    """Owner of config.snapcast_servers. Loop only."""

    kind: ClassVar[NetworkSourceKind] = "Snapcast"
    resource: ClassVar[Resource] = Resource.SNAPCAST_SERVER
    listed: ClassVar[dict[str, dict[str, object]]] = SNAPCAST_SERVERS

    def all(self) -> dict[str, SnapcastServerConfig]:
        return self._ledfx.config.snapcast_servers

    @override
    def load(self) -> None:
        assert_loop_thread(self._ledfx.loop)
        super().load()
        if self.listed and not FLAC_AVAILABLE:
            _LOGGER.warning(
                "LedFx can't find libsndfile, so a Snapcast stream must use the pcm "
                "codec. snapserver's default is flac."
            )

    def _reconcile_always_on(self) -> None:
        self._ledfx.audio_service.reconcile_snapcast_always_on()

    def add(self, name: str, settings: Mapping[str, object]) -> str:
        """Add a server and return its id, which is made from name. Raises Invalid
        for a blank name or bad settings, and NameInUse when a server has that
        name."""
        assert_loop_thread(self._ledfx.loop)
        server = _checked_server(settings)
        self._ensure_free_name(name)
        server_id = self._new_id(name)
        self._store_new(server_id, server.model_copy(update={"server_name": name}))
        return server_id

    def add_unnamed(self, server_id: str, settings: Mapping[str, object]) -> None:
        """Add a server as v1 does, by an id. Raises Conflict when a server has the
        id, and Invalid for bad settings."""
        assert_loop_thread(self._ledfx.loop)
        server = _checked_server(settings)
        self._ensure_free_id(server_id)
        self._store_new(server_id, server)

    def update(
        self, server_id: str, changes: Mapping[str, object], *, name: str | None = None
    ) -> None:
        """Change a server's settings, those in changes, and its name: all of it or
        nothing. An open stream of the server starts again with new settings. Raises
        NotFound, NameInUse, and Invalid for a bad value."""
        assert_loop_thread(self._ledfx.loop)
        old = self.get_or_raise(server_id)
        self._replace(server_id, _checked_server(changes, old), name)


def _checked_server(
    settings: Mapping[str, object], old: SnapcastServerConfig | None = None
) -> SnapcastServerConfig:
    """The server with settings, over those of old. Other keys are ignored.
    Raises Invalid."""
    existing = None if old is None else old.model_dump()
    try:
        entry = build_server_config(settings, existing)
    except BadValue as err:
        raise Invalid(err.told) from err
    return SnapcastServerConfig.model_validate(entry)
