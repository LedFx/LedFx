"""The address of an image or server goes to the log without its token or login."""

import http.client
import io
import logging
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from ledfx import utils
from ledfx.libraries.cache import ImageCache
from ledfx.nowplaying.service import NowPlayingService
from ledfx.utilities.security_utils import (
    error_for_log,
    url_for_log,
    without_url_secrets,
)

SECRET = "5ec2e7"


@pytest.mark.parametrize(
    ("location", "logged"),
    [
        (f"http://ha.local:8123/a.png?token={SECRET}#x", "http://ha.local:8123/a.png"),
        (f"https://me:{SECRET}@ha.local/a.png", "https://ha.local/a.png"),
        (f"ws://me:{SECRET}@[::1]:8927/sendspin", "ws://[::1]:8927/sendspin"),
        (f"http://me:{SECRET}@host:notaport/", "<url>"),
        # However it is written, it can be fetched.
        (
            f"HTTPS://me:{SECRET}@ha.local/a.exe?token={SECRET}",
            "https://ha.local/a.exe",
        ),
        (f" \thttp://ha.local/a.png?token={SECRET}", "http://ha.local/a.png"),
        (f"\u00a0http://ha.local/a.png?token={SECRET}", "http://ha.local/a.png"),
        (f"ht\ntp://ha.local/a.png?token={SECRET}", "http://ha.local/a.png"),
        (f"http:/ha.local/a.png?token={SECRET}", "http:///ha.local/a.png"),
        (f"ftp://me:{SECRET}@ha.local/a.png", "ftp://ha.local/a.png"),
        (f"//me:{SECRET}@ha.local/a.png", "//ha.local/a.png"),
        # Not a URL: a path is logged as it is.
        ("builtin://skull.gif", "builtin://skull.gif"),
        ("pictures/what?.gif", "pictures/what?.gif"),
        ("C:\\pictures\\a.gif", "C:\\pictures\\a.gif"),
    ],
)
def test_a_url_is_logged_without_what_could_be_secret(
    location: str, logged: str
) -> None:
    assert url_for_log(location) == logged


@pytest.mark.parametrize(
    ("text", "written"),
    [
        (
            f"401, message='No', url='ws://h:1/s?token={SECRET}', attempt=2",
            "401, message='No', url='ws://h:1/s', attempt=2",
        ),
        (f"(url=URL('http://h/a.png#{SECRET}'))", "(url=URL('http://h/a.png'))"),
        (f"at ws://me:{SECRET}@h/s and HTTP://{SECRET}@h", "at ws://h/s and HTTP://h"),
        (f'"http://h/a?t={SECRET}","next"', '"http://h/a","next"'),
        (f"http://h/a?t=it's{SECRET}&u='{SECRET}", "http://h/a"),
        (f"http://me:a'?#{SECRET}@h/a", "http://h/a"),
        (f"unknown url type: '//me:{SECRET}@h/a'", "unknown url type: '//h/a'"),
        # Not in a URL.
        ("mail me@h? (#5) 7 // 2 a/b?c http://h/@me", None),
    ],
)
def test_a_text_is_written_without_what_could_be_secret_in_its_urls(
    text: str, written: str | None
) -> None:
    assert without_url_secrets(text) == (text if written is None else written)


def test_a_long_text_is_searched_in_a_moment() -> None:
    for text in ("a" * 10**6, "//" * 10**5, "//a@" * 10**5, "http://h?'" * 10**5):
        started = time.perf_counter()
        without_url_secrets(text)
        assert time.perf_counter() - started < 2


def png() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (2, 2)).save(data, "PNG")
    return data.getvalue()


def test_the_image_cache_logs_no_token(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    cache = ImageCache(str(tmp_path), max_items=1)
    url = f"http://127.0.0.1/a.png?token={SECRET}"

    cache.get(url)
    cache.put(url, png(), "image/png")
    cache.get(url)
    cache.put(url + "2", png(), "image/png")  # evicts the first
    cache.delete(url + "2")
    cache.delete_all_for_url(url)

    assert "http://127.0.0.1/a.png" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("opener", [utils.open_image, utils.open_gif])
@pytest.mark.parametrize("name", ["a.png", "a.exe"])
def test_an_image_that_does_not_open_logs_no_token(
    opener: Callable[[str], object], name: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    # A loopback address is refused, so nothing is fetched.
    assert opener(f"http://127.0.0.1/{name}?token={SECRET}") is None
    assert f"http://127.0.0.1/{name}" in caplog.text
    assert SECRET not in caplog.text


# urllib's error for each quotes a part of the URL, which nothing can tell from
# other text.
UNUSABLE_URLS = [
    f"http://me:{SECRET}@192.0.2.1/a.png",
    f"http://192.0.2.1/a.png?token={SECRET} {SECRET}",
]


@pytest.mark.parametrize("opener", [utils.open_image, utils.open_gif])
@pytest.mark.parametrize("url", UNUSABLE_URLS)
def test_an_image_url_that_cannot_be_used_is_logged_without_its_secrets(
    opener: Callable[[str], object], url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    assert opener(url) is None
    assert "http://192.0.2.1/a.png : InvalidURL" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("url", UNUSABLE_URLS)
def test_artwork_that_cannot_be_downloaded_is_logged_without_its_secrets(
    url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    assert NowPlayingService(MagicMock())._download_image(url) == (None, None)
    assert "http://192.0.2.1/a.png: InvalidURL" in caplog.text
    assert SECRET not in caplog.text


def test_only_an_error_that_quotes_a_part_of_a_url_loses_its_text() -> None:
    assert error_for_log(http.client.InvalidURL(SECRET)) == "InvalidURL"
    assert error_for_log(OSError("disk full")) == "disk full"
