"""The API describing itself: the OpenAPI and AsyncAPI documents, and the offline
docs page."""

from pathlib import Path

from aiohttp import hdrs, web

from ledfx.api.v2.core.app import ASYNCAPI_KEY, OPENAPI_KEY
from ledfx.api.v2.core.encode import json_with_etag
from ledfx.api.v2.core.problem import ProblemError
from ledfx.api.v2.core.router import Binary, Router
from ledfx.messages import Message

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
CSP = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
NOSNIFF = {"X-Content-Type-Options": "nosniff"}

router = Router(tag="meta")


def _bundled(name: str) -> Path:
    """A docs file, or a Problem. FileResponse stats its file after the error
    middleware has returned, so a missing file would be an empty 404."""
    path = DOCS_DIR / name
    if not path.is_file():
        raise ProblemError(
            500,
            "internal",
            Message(
                "api_reference_not_installed",
                "the API reference is not installed",
            ),
        )
    return path


@router.get(
    "/openapi.json",
    responses={200: Binary("application/json"), 304: Binary("application/json")},
)
async def get_openapi(request: web.Request) -> web.Response:
    """The OpenAPI 3.2 document for this API.

    The ETag is the sha256 of the body. Send it back in If-None-Match to get
    a 304 while the API is unchanged.
    """
    doc = request.app[OPENAPI_KEY]
    return json_with_etag(request, doc.body, doc.digest)


@router.get(
    "/asyncapi.json",
    responses={200: Binary("application/json"), 304: Binary("application/json")},
)
async def get_asyncapi(request: web.Request) -> web.Response:
    """The AsyncAPI 3.1 document for the websocket, GET /api/v2/websocket.

    The ETag is the sha256 of the body. Send it back in If-None-Match to get
    a 304 while the API is unchanged.
    """
    doc = request.app[ASYNCAPI_KEY]
    return json_with_etag(request, doc.body, doc.digest)


# The page and its bundle are served, not part of the contract: renaming them
# is not an API break, so they stay out of the OpenAPI document.
@router.get(
    "/docs",
    responses={200: Binary("text/html"), 304: Binary("text/html")},
    in_schema=False,
)
async def get_docs() -> web.FileResponse:
    """The interactive API reference (Scalar), served without outside requests."""
    return web.FileResponse(
        _bundled("docs.html"),
        headers={
            hdrs.CONTENT_TYPE: "text/html; charset=utf-8",
            hdrs.CACHE_CONTROL: "no-cache",  # the ETag makes revalidating cheap
            "Content-Security-Policy": CSP,
            **NOSNIFF,
        },
    )


@router.get(
    "/docs/scalar.standalone.js",
    responses={200: Binary("text/javascript"), 304: Binary("text/javascript")},
    in_schema=False,
)
async def get_docs_script() -> web.FileResponse:
    """The vendored Scalar bundle the docs page loads."""
    return web.FileResponse(
        _bundled("scalar.standalone.js"),
        headers={
            hdrs.CONTENT_TYPE: "text/javascript; charset=utf-8",
            hdrs.CACHE_CONTROL: "public, max-age=31536000, immutable",
            **NOSNIFF,
        },
    )


@router.get("/docs/", status=308, responses={308: Binary("text/html")}, in_schema=False)
async def get_docs_slash() -> web.StreamResponse:
    """The page's relative URLs only work without the trailing slash."""
    # Relative: LedFx may be in a folder of another server.
    return web.HTTPPermanentRedirect("../docs")
