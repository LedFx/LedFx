"""The Sendspin servers that LedFx can take its audio from."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ledfx.configuration.models import SendspinServerConfig
from ledfx.errors import InUse, Invalid, NotFound
from ledfx.events import Resource, ResourceChange, ResourceChangedEvent
from ledfx.sendspin.config import DEFAULT_CLIENT_NAME, validate_sendspin_server_url
from ledfx.utils import generate_id

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


def server_id_of(name: str) -> str:
    """What a server of this name is stored and chosen by: "Living Room!" is
    "living-room"."""
    return generate_id(name)


class SendspinServers:
    """Owner of config.sendspin_servers. Each change is saved and reaches the
    audio devices at once, and a server's open stream too. Loop only."""

    def __init__(self, ledfx: LedFxCore) -> None:
        self._ledfx = ledfx

    def all(self) -> dict[str, SendspinServerConfig]:
        """Every server by its id."""
        return self._ledfx.config.sendspin_servers

    def get_or_raise(self, server_id: str) -> SendspinServerConfig:
        server = self.all().get(server_id)
        if server is None:
            raise NotFound("Sendspin server", server_id)
        return server

    def add(
        self, name: str, server_url: str, client_name: str = DEFAULT_CLIENT_NAME
    ) -> str:
        """Add a server and return its id, which it gets from name. Raises
        Invalid for a url that can't be a server's, InUse when a server
        has that id, and ValidationError for a value of another type."""
        settings = {"server_url": _checked_url(server_url), "client_name": client_name}
        server_id = server_id_of(name)
        if server_id in self.all():
            msg = f"Sendspin server '{server_id}' already exists"
            raise InUse(msg, "sendspin_server", server_id)
        self.all()[server_id] = SendspinServerConfig.model_validate(settings)
        self._save_and_load()
        self._tell(server_id, "changed")
        return server_id

    def update(self, server_id: str, changes: Mapping[str, object]) -> None:
        """Change a server's settings: those in changes, by name. An open
        stream of the server starts again with them. Raises NotFound, and
        what add does for a bad value."""
        old = self.get_or_raise(server_id)
        settings = {**old.model_dump(), **changes}
        if "server_url" in changes:
            settings["server_url"] = _checked_url(
                changes["server_url"], stored=old.server_url
            )
        new = SendspinServerConfig.model_validate(settings)
        self.all()[server_id] = new
        self._save_and_load()
        if new != old:
            # The stream reads its server's settings when it opens.
            self._ledfx.audio_service.restart_sendspin_stream(server_id)
            self._tell(server_id, "changed")

    def remove(self, server_id: str) -> None:
        """Forget a server and close its stream. Raises NotFound."""
        self.get_or_raise(server_id)
        del self.all()[server_id]
        self._save_and_load()
        self._ledfx.audio_service.close_sendspin_stream(server_id)
        self._tell(server_id, "removed")

    def _tell(self, server_id: str, change: ResourceChange) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.SENDSPIN_SERVER, server_id, change)
        )

    def _save_and_load(self) -> None:
        self._ledfx.config_store.request_save()
        self._ledfx.load_sendspin_servers()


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
