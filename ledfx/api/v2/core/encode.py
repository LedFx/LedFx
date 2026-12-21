"""Response encoding and response validation.

Response models use alias=, never serialization_alias= alone: validated
responses are round-tripped through their declared type.
"""

import json
import os
import re

from aiohttp import hdrs, web
from pydantic import TypeAdapter

_ETAGS = re.compile(r'(?:W/)?"([^"]*)"')


def validate_responses_enabled() -> bool:
    """LEDFX_API_VALIDATE_RESPONSES=1 checks every v2 response against its
    declared type and status. The test suite sets it; it is independent of
    dev_mode."""
    return os.environ.get("LEDFX_API_VALIDATE_RESPONSES") == "1"


def encode(adapter: TypeAdapter[object], value: object) -> bytes:
    """JSON bytes for value. NaN and Infinity raise ValueError (a 500): dump_json
    would quietly send null for them, a value the declared type does not allow."""
    data = adapter.dump_python(value, mode="json", by_alias=True)
    return json.dumps(
        data, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode()


def json_with_etag(request: web.Request, body: bytes, etag: str) -> web.Response:
    """The JSON body with its ETag, or a 304 when the client has it already."""
    # The list may be split over header lines; aiohttp's if_none_match reads only
    # the first. RFC 9110 13.1.2: "*" matches any current representation.
    known = ", ".join(request.headers.getall(hdrs.IF_NONE_MATCH, ()))
    if known == "*" or etag in _ETAGS.findall(known):
        response = web.Response(status=304)
    else:
        response = web.Response(body=body, content_type="application/json")
    response.etag = etag
    return response
