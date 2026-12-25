"""Response encoding and response validation.

Response models use alias=, never serialization_alias= alone: validated
responses are round-tripped through their declared type.
"""

import json
import os
import re

from aiohttp import ETag, hdrs, web
from pydantic import TypeAdapter

from ledfx.api.v2.core.turns import in_turns
from ledfx.fsutil import HALF_AN_EMOJI_AS_JSON

_ETAGS = re.compile(r'(?:W/)?"([^"]*)"')
_REFUSED = re.compile(r"q=0(\.0*)?", re.IGNORECASE)
_FITS_ONE_PACKET = 1400  # bytes


def validate_responses_enabled() -> bool:
    """LEDFX_API_VALIDATE_RESPONSES=1 checks every v2 response against its
    declared type and status. The test suite sets it; it is independent of
    dev_mode."""
    return os.environ.get("LEDFX_API_VALIDATE_RESPONSES") == "1"


def encode(adapter: TypeAdapter[object], value: object) -> bytes:
    """JSON bytes for value."""
    return as_json(adapter.dump_python(value, mode="json", by_alias=True))


async def encode_in_turns(adapter: TypeAdapter[object], value: object) -> bytes:
    """encode, with turns for the rest of LedFx while a long list is encoded: 100
    scenes of 50 lights are 1.4 MB."""
    if not isinstance(value, list):
        return encode(adapter, value)
    items = [encode(adapter, [item])[1:-1] async for item in in_turns(value)]
    return b"[" + b",".join(items) + b"]"


def as_json(data: object) -> bytes:
    """JSON bytes for a dump. NaN and Infinity raise ValueError (a 500):
    dump_json would quietly send null for them, a value the declared type does
    not allow."""
    return json.dumps(
        data, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode(errors=HALF_AN_EMOJI_AS_JSON)


def check_body(adapter: TypeAdapter[object], body: bytes) -> None:
    """Raises ValidationError when body isn't JSON of the declared type.

    Pydantic's parser refuses half an emoji, which JSON allows and a stored
    name can hold. "?" stands for it here: as many characters, so a length
    limit counts the same."""
    text = json.dumps(json.loads(body), ensure_ascii=False)
    adapter.validate_json(text.encode(errors="replace"), strict=True)


def json_with_etag(request: web.Request, body: bytes, etag: str) -> web.Response:
    """The JSON body with its ETag, or a 304 when the client has it already.

    With gzip, if the client takes it. Only for texts that are the same for
    everybody: over HTTPS, the size of a compressed answer can give away a secret
    in it (BREACH)."""
    # The list may be split over header lines; aiohttp's if_none_match reads only
    # the first. RFC 9110 13.1.2: "*" matches any current representation.
    known = ", ".join(request.headers.getall(hdrs.IF_NONE_MATCH, ()))
    if known == "*" or etag in _ETAGS.findall(known):
        response = web.Response(status=304)
    else:
        response = web.Response(body=body, content_type="application/json")
        if len(body) > _FITS_ONE_PACKET and _takes_gzip(request):
            # Without an argument, aiohttp prefers deflate, and ignores q=0.
            response.enable_compression(web.ContentCoding.gzip)
    # Weak: the same text, but with gzip or without, so not the same bytes.
    response.etag = ETag(etag, is_weak=True)
    response.headers[hdrs.VARY] = hdrs.ACCEPT_ENCODING
    return response


def _takes_gzip(request: web.Request) -> bool:
    accepted = ",".join(request.headers.getall(hdrs.ACCEPT_ENCODING, ()))
    for coding in accepted.split(","):
        name, _, weight = coding.partition(";")
        if name.strip().lower() == "gzip":
            return not _REFUSED.fullmatch(weight.strip())
    return False
