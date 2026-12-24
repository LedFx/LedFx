"""A stand-in for the internet, for code that fetches pictures from URLs."""

import io
import urllib.error
import urllib.request
from types import TracebackType
from typing import Self

import pytest
from PIL import Image


def png_bytes(width: int, height: int) -> bytes:
    image = Image.new("RGB", (width, height), color=(255, 0, 0))
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


class FakeResponse:
    """What safe_urlopen_within gives: headers, a size-limited read, a context."""

    def __init__(self, body: bytes, content_type: str, length: int | None) -> None:
        self.headers = {"Content-Type": content_type}
        if length is not None:
            self.headers["Content-Length"] = str(length)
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
        self.content_types: dict[str, str] = {}  # image/png for the others
        # For servers that state no length or a wrong one: the true one for others
        self.stated_lengths: dict[str, int | None] = {}
        self.fetched: list[str] = []
        self.time_limits: list[float] = []  # of each one fetched

    def urlopen(
        self,
        seconds: float,
        request: urllib.request.Request,
        allow_private: bool = False,
        own_server: tuple[str, int] | None = None,
    ) -> FakeResponse:
        url = request.full_url
        self.fetched.append(url)
        self.time_limits.append(seconds)
        if url not in self.images:
            raise urllib.error.URLError("Connection refused")
        body = self.images[url]
        return FakeResponse(
            body,
            self.content_types.get(url, "image/png"),
            self.stated_lengths.get(url, len(body)),
        )


def public_url(
    url: str, allow_private: bool = False, own_server: tuple[str, int] | None = None
) -> tuple[bool, str]:
    """validate_url_safety for the fake web's hosts, which have no DNS."""
    return True, ""


def fake_web(monkeypatch: pytest.MonkeyPatch, images: dict[str, bytes]) -> FakeWeb:
    """The only web LedFx reaches from here on: these images, by URL."""
    web = FakeWeb(images)
    monkeypatch.setattr("ledfx.utils.safe_urlopen_within", web.urlopen)
    monkeypatch.setattr("ledfx.utils.validate_url_safety", public_url)
    return web
