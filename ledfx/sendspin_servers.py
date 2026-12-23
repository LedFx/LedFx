"""The Sendspin servers that LedFx can take its audio from."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from typing_extensions import override

from ledfx import sendspin
from ledfx.configuration.models import SendspinServerConfig
from ledfx.effects.audio import SENDSPIN_SERVERS, NetworkSourceKind
from ledfx.errors import Invalid
from ledfx.events import Resource
from ledfx.loop_thread import assert_loop_thread
from ledfx.network_audio_servers import NetworkAudioServers
from ledfx.sendspin.config import DEFAULT_CLIENT_NAME, validate_sendspin_server_url
from ledfx.utilities.security_utils import ws_url_without_login


class SendspinServers(NetworkAudioServers[SendspinServerConfig]):
    """Owner of config.sendspin_servers. Loop only."""

    kind: ClassVar[NetworkSourceKind] = "Sendspin"
    resource: ClassVar[Resource] = Resource.SENDSPIN_SERVER
    listed: ClassVar[dict[str, dict[str, object]]] = SENDSPIN_SERVERS

    def all(self) -> dict[str, SendspinServerConfig]:
        return self._ledfx.config.sendspin_servers

    @override
    def load(self) -> None:
        assert_loop_thread(self._ledfx.loop)
        if sendspin.SENDSPIN_AVAILABLE:
            super().load()

    def _reconcile_always_on(self) -> None:
        self._ledfx.audio_service.reconcile_sendspin_always_on()

    def id_of_url(self, server_url: str) -> str | None:
        """The id of the server at server_url, or None. A login or a token in
        the stored url doesn't count: a search finds none."""
        for server_id, server in self.all().items():
            if ws_url_without_login(server.server_url) == server_url:
                return server_id
        return None

    def add(
        self, name: str, server_url: str, client_name: str = DEFAULT_CLIENT_NAME
    ) -> str:
        """Add a server and return its id, which it gets from name. Raises
        Invalid for a blank name or a url that can't be a server's, InUse when a server
        has that id, and ValidationError for a value of another type."""
        assert_loop_thread(self._ledfx.loop)
        settings = {"server_url": _checked_url(server_url), "client_name": client_name}
        server_id = self._free_id(name)
        self._store_new(server_id, SendspinServerConfig.model_validate(settings))
        return server_id

    def update(self, server_id: str, changes: Mapping[str, object]) -> None:
        """Change a server's settings: those in changes, by name. An open
        stream of the server starts again with them. Raises NotFound, and
        what add does for a bad value."""
        assert_loop_thread(self._ledfx.loop)
        old = self.get_or_raise(server_id)
        settings = {**old.model_dump(), **changes}
        if "server_url" in changes:
            settings["server_url"] = _checked_url(
                changes["server_url"], stored=old.server_url
            )
        self._replace(server_id, SendspinServerConfig.model_validate(settings))


def _checked_url(server_url: object, *, stored: str | None = None) -> str:
    """server_url without the spaces around it. Raises Invalid, but not for
    stored, the url the server has now: an older LedFx may have stored one
    that is refused today, and that one can stay."""
    url = server_url.strip() if isinstance(server_url, str) else server_url
    if isinstance(url, str) and url == stored:
        return url
    valid, reason = validate_sendspin_server_url(url)
    if not valid or not isinstance(url, str):
        raise Invalid(reason, loc=("body", "server_url"))
    return url
