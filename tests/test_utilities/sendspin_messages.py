"""Messages of a Sendspin server."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aiosendspin.models.core import StreamClearMessage


def clear_of(*roles: str) -> StreamClearMessage:
    """Tells the client to drop all it has buffered for these roles."""
    from aiosendspin.models.core import StreamClearMessage, StreamClearPayload

    return StreamClearMessage(StreamClearPayload(roles=list(roles)))
