"""v2 models of the Sendspin servers."""

import urllib.parse
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ledfx.api.v2.models.network_audio_servers import (
    ClientName,
    InputId,
    ServerName,
    input_id_of,
)
from ledfx.configuration.models import SendspinServerConfig
from ledfx.network_audio_servers import name_of
from ledfx.sendspin.config import DEFAULT_CLIENT_NAME
from ledfx.utilities.security_utils import (
    ws_url_has_login_or_token,
    ws_url_without_login,
)

_CLOSED = ConfigDict(extra="forbid", frozen=True)

ServerUrl = Annotated[
    str,
    StringConstraints(strip_whitespace=True),
    Field(
        min_length=1,
        max_length=2048,
        pattern=r"^\S+$",
        title="Address",
        description="Its ws:// or wss:// address, where it listens for players.",
        examples=["ws://music.local:8927/sendspin"],
        # For forms. LedFx's own check refuses the rest too, and says why.
        json_schema_extra={"pattern": r"^[Ww][Ss][Ss]?://\S+$"},
    ),
]


# ServerUrl, or "", which GET shows of a stored url that LedFx can't tell a
# secret from.
ShownServerUrl = Annotated[
    str,
    StringConstraints(strip_whitespace=True),
    Field(
        max_length=2048,
        pattern=r"^\S*$",
        title="Address",
        description="Its ws:// or wss:// address, where it listens for players.",
        examples=["ws://music.local:8927/sendspin"],
    ),
]


class SendspinServer(BaseModel):
    """A Sendspin server that LedFx can take its audio from."""

    model_config = _CLOSED

    id: str
    input_id: InputId
    name: str
    server_url: str = Field(
        description="Without a login, a query or a fragment, which can hold a "
        "token: secrets_set says whether the stored one has one. Sent back as it "
        "is, it keeps the stored one."
    )
    client_name: str
    secrets_set: list[Literal["server_url"]] = Field(
        description="server_url when the stored one has a login, a query or a fragment"
    )

    @classmethod
    def of(cls, server_id: str, server: SendspinServerConfig) -> Self:
        has_secret = ws_url_has_login_or_token(server.server_url)
        return cls(
            id=server_id,
            input_id=input_id_of("Sendspin", server_id),
            name=name_of(server_id, server),
            server_url=shown_url(server.server_url),
            client_name=server.client_name,
            secrets_set=["server_url"] if has_secret else [],
        )


def shown_url(url: str) -> str:
    """What v2 shows of a stored server_url."""
    return ws_url_without_login(url) if ws_url_has_login_or_token(url) else url


def sends_back_shown_url(sent: str, stored: str) -> bool:
    """Whether a client sent back the stored url as v2 shows it: also written
    as a browser would, with the scheme in capitals, an empty "?", or "/" for
    an empty path. Then the stored one stays, with its login or token."""
    if sent == shown_url(stored):
        return True
    if ws_url_has_login_or_token(sent) or not ws_url_has_login_or_token(stored):
        return False
    shown = ws_url_without_login(stored)
    return bool(shown) and _with_root(ws_url_without_login(sent)) == _with_root(shown)


def _with_root(url: str) -> str:
    """url with "/" for an empty path, as a browser writes it."""
    parsed = urllib.parse.urlsplit(url)
    return parsed._replace(path=parsed.path or "/").geturl()


class SendspinServerCreate(BaseModel):
    """A Sendspin server to add. Its id is made from its name."""

    model_config = _CLOSED

    name: ServerName
    server_url: ServerUrl
    client_name: ClientName = DEFAULT_CLIENT_NAME


class SendspinServerUpdate(BaseModel):
    """PATCH /sendspin-servers/{server_id}: any of these."""

    model_config = _CLOSED

    name: ServerName
    # A client that sends back what GET showed may send "".
    server_url: ShownServerUrl
    client_name: ClientName


class SendspinServerUpdateView(SendspinServerUpdate):
    """SendspinServerUpdate without the request bounds: what a PATCH is
    checked against for the settings it does not change."""

    name: str
    server_url: str
    client_name: str

    @classmethod
    def of(cls, server_id: str, server: SendspinServerConfig) -> Self:
        return cls(
            name=name_of(server_id, server),
            server_url=server.server_url,
            client_name=server.client_name,
        )
