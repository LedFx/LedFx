"""JSON encoding for API/websocket payloads that may contain config models."""

import json

from pydantic import BaseModel

from ledfx.configuration.half_emoji import json_dump


def default(obj: object) -> object:
    """`json.dumps(default=...)` hook: models serialise as their JSON dump."""
    if isinstance(obj, BaseModel):
        return json_dump(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def dumps(obj: object) -> str:
    return json.dumps(obj, default=default)
