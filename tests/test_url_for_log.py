"""The address of an image or server goes to the log without its token or login."""

import errno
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
from ledfx.errors import LedFxError
from ledfx.libraries.cache import ImageCache
from ledfx.nowplaying.service import NowPlayingService
from ledfx.utilities.security_utils import (
    error_for_log,
    host_for_people,
    url_for_log,
    without_url_secrets,
)

SECRET = "5ec2e7"


@pytest.mark.parametrize(
    ("address", "host"),
    [
        ("192.0.2.7", "192.0.2.7"),
        (" broker.local ", "broker.local"),
        ("k\u00fcche_1.local:1883", "k\u00fcche_1.local"),
        ("::1", "::1"),
        ("mqtt://broker.local:1883/x", "broker.local"),
        (f"mqtt://me:{SECRET}@broker", "broker"),
        (f"me:{SECRET}@broker:1883", "broker"),
        (f"mqtt:me:{SECRET}@broker", "broker"),
        (f"{SECRET}@broker", "broker"),
        (f"mqtt://me:{SECRET}@{SECRET}@broker", "broker"),
        (f"broker?token={SECRET}", "broker"),
        (f"mqtt://me:{SECRET}@[2001:db8::1]:1883", "2001:db8::1"),
        ("[::1]", "::1"),
        # The host can't be told from the login.
        (f"mqtt://{SECRET}/{SECRET}@broker", None),
        (f"{SECRET}#{SECRET}@broker", None),
        (f"{SECRET}?{SECRET}@broker", None),
        (f"mqtt:/me:{SECRET}@broker", None),
        (f"broker;{SECRET}", None),
        (f"broker {SECRET}", None),
        (f"mqtt://me:{SECRET}@", None),
        (f"me:{SECRET}", None),
        (f"mqtt://me:{SECRET}/x", None),
        ("mqtt:broker", None),
        (f"mqtt://[{SECRET}", None),
        (f"me:[{SECRET}]", None),
        ("fe80::1%eth0", "fe80::1%eth0"),
        (f"fe80::1%eth0?token={SECRET}", None),
        (f"[fe80::1%me:{SECRET}]", None),
        (f"[::1]{SECRET}", None),
        ("", None),
    ],
)
def test_only_the_host_is_told_to_people(address: str, host: str | None) -> None:
    assert host_for_people(address) == host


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
        # Part of a path, or a password: 12 may be the port or its start.
        (f"http://me:12/{SECRET}@ha.local/a.png", "http://<...>ha.local/a.png"),
        (f"ws://me:12/{SECRET}@ha.local/sendspin", "ws://<...>ha.local/sendspin"),
        # The path of a Sendspin server can hold a key too, unless it is the usual one.
        ("ws://ha.local:8927/sendspin/", "ws://ha.local:8927/sendspin/"),
        ("wss://ha.local", "wss://ha.local"),
        ("ws://ha.local/", "ws://ha.local/"),
        (f"ws://ha.local:8927/{SECRET}", "ws://ha.local:8927/<...>"),
        (f"WSS://me:x@ha.local/{SECRET}/sendspin?a", "wss://ha.local/<...>"),
        (f"ws://ha.local/sendspin/{SECRET}", "ws://ha.local/<...>"),
        (f"ws://me:12/x@ha.local/{SECRET}", "ws://<...>ha.local/<...>"),
        (f"ws%3A%2F%2Fha.local%2F{SECRET}", "ws://ha.local/<...>"),
        (f"http://proxy/http://me:{SECRET}@h/a.png?{SECRET}", "http://<...>h/a.png"),
        (f"asset://HTTP://me:{SECRET}@h/a.png", "asset://<...>h/a.png"),
        # What follows the @ may be a host, or the end of a token.
        (f"http://me:12?{SECRET}@ha.local/a.png", "<url>"),
        (f"http://ha.local/a.png?token=x@{SECRET}", "<url>"),
        (f"http://me:12;{SECRET}@ha.local/a.png", "http://ha.local/a.png"),
        (f"http://me:12/;{SECRET}@ha.local/a.png", "<url>"),
        (f"http://ha.local/a.png;token={SECRET}", "http://ha.local/a.png"),
        # Mistyped.
        (f"me:{SECRET}@ha.local/a.png", "<...>ha.local/a.png"),
        (f"{SECRET}:me@ha.local/a.png", "<...>ha.local/a.png"),
        (f"http:/me:{SECRET}@ha.local/a.png", "<...>ha.local/a.png"),
        # Not a URL: a path is logged as it is.
        ("C:\\me@home\\a.gif", "C:\\me@home\\a.gif"),
        ("pictures/me@home.gif", "pictures/me@home.gif"),
        ("builtin://skull.gif", "builtin://skull.gif"),
        ("pictures/what?.gif", "pictures/what?.gif"),
        ("/pictures/me@home/a.gif", "/pictures/me@home/a.gif"),
        (f"https://ha.local;t={SECRET}", "https://ha.local"),
        (f"https://ha.local:80;t={SECRET}/a.png", "<url>"),
        # Percent-encoded, whole or in part, once or twice.
        (f"http%3A%2F%2Fme%3A{SECRET}%40ha.local%2Fa.gif", "http://ha.local/a.gif"),
        (f"me%3A{SECRET}%40ha.local%2Fa.gif", "<...>ha.local/a.gif"),
        (f"http://me%3A{SECRET}%40ha.local/a.gif", "http://ha.local/a.gif"),
        (f"http%253A%252F%252Fme%253A{SECRET}%2540h%252Fa", "http://h/a"),
        (f"http://ha.local/a.gif%3Ftoken={SECRET}", "http://ha.local/a.gif"),
        (f"http://me:%23{SECRET}@ha.local/a%20b.gif", "http://ha.local/a%20b.gif"),
        ("pictures/a%20b.gif", "pictures/a%20b.gif"),
        # A URL without its scheme.
        (f"ha.local/a.png?token={SECRET}", "ha.local/a.png"),
        (f"{SECRET}@ha.local/a.png", "<...>ha.local/a.png"),
        (f"{SECRET}@ha.local/a.png?token={SECRET}", "<...>ha.local/a.png"),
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
            f"401, message='No', url='ws://h:1/sendspin?token={SECRET}', attempt=2",
            "401, message='No', url='ws://h:1/sendspin', attempt=2",
        ),
        (
            f"401, message='No', url='ws://h:1/{SECRET}/sendspin', attempt=2",
            "401, message='No', url='ws://h:1/<...>', attempt=2",
        ),
        (f"(url=URL('http://h/a.png#{SECRET}'))", "(url=URL('http://h/a.png'))"),
        (f"at ws://me:{SECRET}@h/ and HTTP://{SECRET}@h", "at ws://h/ and HTTP://h"),
        # A path of a WebSocket server that isn't the usual one.
        (f"at WSS://h/{SECRET}?t={SECRET} now", "at WSS://h/<...> now"),
        (f"(ws://h:1/{SECRET}).", "(ws://h:1/<...>)."),
        (f"at ws://h:1//{SECRET}", "at ws://h:1/<...>"),
        (f"'ws://h/ma//{SECRET}/sendspin', x", "'ws://h/<...>', x"),
        (f"ws://me:12//{SECRET}@h/sendspin and", "ws://<...>h/sendspin and"),
        # Where such a path ends can't be told from its quotes, only from a space.
        (f"'ws://h/{SECRET}','ws://i/{SECRET}'", "'ws://h/<...>'"),
        ("ws://h:1, ws://h/<...> and ws://h/sendspin.", None),
        # Where a query ends can't be told from its quotes, only from a space.
        (f'"http://h/a?t={SECRET}","next" and', '"http://h/a" and'),
        (f"http://h/a?l=',&t={SECRET}", "http://h/a"),
        (f'http://h/a?l=",&t={SECRET} and', "http://h/a and"),
        (f"http://h/a?l=>)&t={SECRET}).", "http://h/a)."),
        (f"<R(http://h/a?t={SECRET}) [500]>", "<R(http://h/a) [500]>"),
        (f'http://h/a"b?t={SECRET}', 'http://h/a"b'),
        (f"http://h/a;token={SECRET}, and", "http://h/a, and"),
        # A URL in a URL.
        (f"http://proxy/http://me:{SECRET}@h/x", "http://proxy/http://h/x"),
        (f"asset://HTTP://me:{SECRET}@h/x", "asset://HTTP://h/x"),
        (f"'http://h/a','http://me:{SECRET}@h/b'", "'http://h/a','http://h/b'"),
        (f"http:///me:{SECRET}@h/x", "http:///h/x"),
        # A / in a login.
        (f"at ws://me:12/{SECRET}@h/{SECRET} now", "at ws://<...>h/<...> now"),
        (f"http://proxy/http://me:12/{SECRET}@h", "http://proxy/http://<...>h"),
        (f"http://h/a;token=x//{SECRET}", "http://h/a"),
        # What follows the @ may be a host, or the end of a token.
        (f"http://h?t=x@{SECRET}", "http://<...>"),
        (f"http://h/a?t=it's{SECRET}&u='{SECRET}", "http://h/a"),
        (f"http://me:a'?#{SECRET}@h/a", "http://<...>"),
        (f"unknown url type: '//me:{SECRET}@h/a'", "unknown url type: '//h/a'"),
        # Not in a URL.
        ("mail me@h? (#5) 7 // 2 a/b?c http://h/@me//b", None),
    ],
)
def test_a_text_is_written_without_what_could_be_secret_in_its_urls(
    text: str, written: str | None
) -> None:
    assert without_url_secrets(text) == (text if written is None else written)


def test_a_long_text_is_searched_in_a_moment() -> None:
    for text in (
        "a" * 10**6,
        "//" * 10**5,
        "//a@" * 10**5,
        "http://h?'" * 10**5,
        "http://h?" + "'" * 10**6 + "a",
    ):
        started = time.perf_counter()
        without_url_secrets(text)
        assert time.perf_counter() - started < 2


def test_a_long_encoded_path_is_logged_in_a_moment() -> None:
    path = "%25" * 10**5
    started = time.perf_counter()
    assert url_for_log(path) == path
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


@pytest.mark.parametrize("opener", [utils.open_image, utils.open_gif])
@pytest.mark.parametrize(
    "location",
    [
        f"me:{SECRET}@192.0.2.1/a.png",
        f"{SECRET}:me@192.0.2.1/a.png",
        f"http:/me:{SECRET}@192.0.2.1/a.png",
        f"HTTP://me:12/{SECRET}@192.0.2.1/a.png",
        f"http://me:{SECRET}/x@192.0.2.1/a.png",
        f"{SECRET}:me@192.0.2.1/{'a' * 300}.png",  # too long for a file
        f"{SECRET}:me@192.0.2.1/\0.png",
    ],
)
@pytest.mark.parametrize("started_in", ["the config directory", "another"])
def test_a_mistyped_image_address_is_logged_without_its_secrets(
    opener: Callable[..., object],
    location: str,
    started_in: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    # What is no URL is looked up as a file, where LedFx was started.
    monkeypatch.chdir(config_dir if started_in == "the config directory" else tmp_path)
    monkeypatch.setattr(utils, "_config_dir", str(config_dir))
    caplog.set_level(logging.DEBUG)

    assert opener(location) is None
    assert opener(location, config_dir=str(config_dir)) is None
    assert caplog.text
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
    assert "http://192.0.2.1/a.png" in caplog.text
    assert "InvalidURL" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("url", UNUSABLE_URLS)
def test_artwork_that_cannot_be_downloaded_is_logged_without_its_secrets(
    url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(LedFxError):
        NowPlayingService(MagicMock())._download_image(url)
    assert "http://192.0.2.1/a.png" in caplog.text
    assert "InvalidURL" in caplog.text
    assert SECRET not in caplog.text


def test_only_an_error_that_quotes_a_part_of_a_url_loses_its_text() -> None:
    assert error_for_log(http.client.InvalidURL(SECRET)) == "InvalidURL"
    assert error_for_log(OSError("disk full")) == "disk full"
    named = OSError(errno.ENAMETOOLONG, "File name too long", f"me:{SECRET}@h/a.png")
    assert error_for_log(named) == "File name too long"
