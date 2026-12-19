"""/api/assets/download and /api/assets/thumbnail with remote URLs:
fetched once, validated, cached, and reused.

The endpoints run in-process (an aiohttp test server over a fake core), so
the fake web below stands in for the internet: no test here reaches the
network (#2034). The SSRF test keeps the real URL check.
"""

import io
import urllib.error
import urllib.request
from collections.abc import AsyncIterator
from pathlib import Path
from types import TracebackType
from typing import Self
from unittest.mock import MagicMock

import pytest
from aiohttp import ClientResponse, web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from ledfx.api import RestEndpoint
from ledfx.api.assets_download import AssetsDownloadEndpoint
from ledfx.api.assets_thumbnail import AssetsThumbnailEndpoint
from ledfx.api.cache_images import CacheImagesEndpoint
from ledfx.utils import init_image_cache

PNG_URL = "https://images.example.com/python.png"
OTHER_PNG_URL = "https://images.example.com/git.png"
MISSING_URL = "https://images.example.com/not_there.gif"
Client = TestClient[web.Request, web.Application]
ENDPOINTS: list[type[RestEndpoint]] = [
    AssetsDownloadEndpoint,
    AssetsThumbnailEndpoint,
    CacheImagesEndpoint,
]


def png_bytes(width: int, height: int) -> bytes:
    image = Image.new("RGB", (width, height), color=(255, 0, 0))
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


class FakeResponse:
    """What safe_urlopen returns: headers, a size-limited read, a context."""

    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Type": "image/png", "Content-Length": str(len(body))}
        self.body = io.BytesIO(body)

    def read(self, limit: int = -1) -> bytes:
        return self.body.read(limit)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.body.close()


class FakeWeb:
    """Stands in for the internet: serves the images it holds, refuses the
    rest, and records every URL fetched."""

    def __init__(self, images: dict[str, bytes]) -> None:
        self.images = images
        self.fetched: list[str] = []

    def urlopen(
        self,
        request: urllib.request.Request,
        timeout: float,
        allow_private: bool = False,
    ) -> FakeResponse:
        url = request.full_url
        self.fetched.append(url)
        if url not in self.images:
            raise urllib.error.URLError("Connection refused")
        return FakeResponse(self.images[url])


def public_url(url: str, allow_private: bool = False) -> tuple[bool, str]:
    """validate_url_safety for the fake web's hosts, which have no DNS."""
    return True, ""


@pytest.fixture
def web_images(monkeypatch: pytest.MonkeyPatch) -> FakeWeb:
    images = FakeWeb({PNG_URL: png_bytes(120, 80), OTHER_PNG_URL: png_bytes(40, 40)})
    monkeypatch.setattr("ledfx.utils.safe_urlopen", images.urlopen)
    monkeypatch.setattr("ledfx.utils.validate_url_safety", public_url)
    return images


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[Client]:
    init_image_cache(str(tmp_path))
    ledfx = MagicMock()
    ledfx.config_dir = str(tmp_path)
    app = web.Application()
    for endpoint in ENDPOINTS:
        app.router.add_route("*", endpoint.ENDPOINT_PATH, endpoint(ledfx).handler)
    async with TestClient(TestServer(app)) as test_client:
        yield test_client


async def failure_reason(response: ClientResponse) -> str:
    assert response.status == 200
    result = await response.json()
    assert result["status"] == "failed"
    return result["payload"]["reason"]


async def test_download_fetches_a_url_once_and_caches_it(
    client: Client, web_images: FakeWeb
) -> None:
    first = await client.get("/api/assets/download", params={"path": PNG_URL})
    assert first.status == 200
    assert first.headers["Content-Type"] == "image/png"
    body = await first.read()
    assert Image.open(io.BytesIO(body)).size == (120, 80)

    second = await client.post("/api/assets/download", json={"path": PNG_URL})
    assert second.status == 200
    assert await second.read() == body
    assert web_images.fetched == [PNG_URL]

    cache = await (await client.get("/api/cache/images")).json()
    (entry,) = [e for e in cache["entries"] if e["url"] == PNG_URL]
    assert (entry["width"], entry["height"], entry["format"]) == (120, 80, "PNG")


async def test_a_thumbnail_reuses_the_cached_original(
    client: Client, web_images: FakeWeb
) -> None:
    original = await client.get("/api/assets/download", params={"path": OTHER_PNG_URL})
    assert original.status == 200

    thumbnail = await client.post(
        "/api/assets/thumbnail",
        json={"path": OTHER_PNG_URL, "size": 20, "dimension": "max"},
    )
    assert thumbnail.status == 200
    assert max(Image.open(io.BytesIO(await thumbnail.read())).size) == 20
    assert web_images.fetched == [OTHER_PNG_URL]


async def test_a_thumbnail_of_an_uncached_url_fetches_it(
    client: Client, web_images: FakeWeb
) -> None:
    thumbnail = await client.post(
        "/api/assets/thumbnail", json={"path": PNG_URL, "size": 50}
    )
    assert thumbnail.status == 200
    assert max(Image.open(io.BytesIO(await thumbnail.read())).size) == 50
    assert web_images.fetched == [PNG_URL]


async def test_an_unreachable_url_fails_the_download(
    client: Client, web_images: FakeWeb
) -> None:
    by_get = await client.get("/api/assets/download", params={"path": MISSING_URL})
    by_post = await client.post("/api/assets/download", json={"path": MISSING_URL})

    expected = f"Failed to download or validate URL: {MISSING_URL}"
    assert await failure_reason(by_get) == expected
    assert await failure_reason(by_post) == expected
    assert web_images.fetched == [MISSING_URL, MISSING_URL]


async def test_an_unreachable_url_fails_the_thumbnail(
    client: Client, web_images: FakeWeb
) -> None:
    response = await client.post(
        "/api/assets/thumbnail", json={"path": MISSING_URL, "size": 64}
    )
    assert await failure_reason(response) == (
        f"Failed to download or validate URL: {MISSING_URL}"
    )
    assert web_images.fetched == [MISSING_URL]


async def test_asset_paths_that_are_not_urls_are_unaffected(
    client: Client, web_images: FakeWeb
) -> None:
    for path in ["nonexistent.gif", "builtin://nonexistent.gif"]:
        response = await client.get("/api/assets/download", params={"path": path})
        assert "not found" in (await failure_reason(response)).lower()
    assert web_images.fetched == []


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/test.gif",
        "http://localhost/test.gif",
        "http://10.0.0.1/test.gif",
        "http://172.16.0.1/test.gif",
        "http://169.254.169.254/latest/meta-data/",
    ],
)
async def test_private_urls_are_refused_before_any_fetch(
    client: Client, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    # The real URL check (no public_url): SSRF protection.
    nothing = FakeWeb({})
    monkeypatch.setattr("ledfx.utils.safe_urlopen", nothing.urlopen)
    response = await client.get("/api/assets/download", params={"path": url})
    assert await failure_reason(response) == (
        f"Failed to download or validate URL: {url}"
    )
    assert nothing.fetched == []
