"""v1 goldens for the images: the asset folder, the built-in pictures,
downloads, thumbnails, GIF frames and the image cache.

Recorded before their logic moved out of the handlers; every later change must
keep these bytes, except where a commit re-records a golden on purpose and says
so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

A picture is recorded as its content type, format and size, with the count and
the times of its frames: its bytes change with Pillow's version. Times are replaced, for they differ in
every run.
"""

import asyncio
import base64
import io
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from ledfx.api import RestEndpoint
from ledfx.api.assets import AssetsEndpoint
from ledfx.api.assets_download import AssetsDownloadEndpoint
from ledfx.api.assets_fixed import AssetsFixedEndpoint
from ledfx.api.assets_thumbnail import AssetsThumbnailEndpoint
from ledfx.api.cache_images import CacheImagesEndpoint
from ledfx.api.cache_images_refresh import CacheRefreshEndpoint
from ledfx.api.get_gif_frames import GetGifFramesEndpoint
from ledfx.assets import Assets, AssetWork
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.libraries.cache import ImageCache
from ledfx.utils import init_image_cache
from tests.test_utilities.fake_web import fake_web
from tests.v1_golden.harness import (
    Body,
    Form,
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    picture,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    AssetsEndpoint,
    AssetsDownloadEndpoint,
    AssetsFixedEndpoint,
    AssetsThumbnailEndpoint,
    CacheImagesEndpoint,
    CacheRefreshEndpoint,
    GetGifFramesEndpoint,
)

ASSETS = "/api/assets"
DOWNLOAD = "/api/assets/download"
THUMBNAIL = "/api/assets/thumbnail"
FRAMES = "/api/get_gif_frames"
CACHE = "/api/cache/images"
REFRESH = "/api/cache/images/refresh"
FLAG_URL = "https://images.example.com/flag.png"
GONE_URL = "https://images.example.com/gone.png"
HTTP_URL = "http://images.example.com/flag.png"
TEXT_URL = "https://images.example.com/flag.txt"
BROKEN_URL = "https://images.example.com/broken.png"
LARGE_URL = "https://images.example.com/large.png"  # more bytes than LedFx takes
WIDE_URL = "https://images.example.com/wide.png"  # more pixels than LedFx takes


def flag(width: int, height: int, *colors: str) -> bytes:
    """Bands of equal width. Without compression, for the same size with every
    zlib."""
    band = width // len(colors)
    image = Image.new("RGB", (width, height))
    for i, color in enumerate(colors):
        image.paste(color, (i * band, 0, (i + 1) * band, height))
    data = io.BytesIO()
    image.save(data, "PNG", compress_level=0)
    return data.getvalue()


def as_format(picture_format: str) -> bytes:
    data = io.BytesIO()
    with Image.open(io.BytesIO(FLAG)) as image:
        image.save(data, picture_format)
    return data.getvalue()


def animation(frames: int, durations: list[int] | None) -> bytes:
    """A GIF. Each frame has another color than the one before, or Pillow would
    make them one."""
    images = [
        Image.new("RGB", (2, 1), ("red", "lime", "blue")[i % 3]) for i in range(frames)
    ]
    timing = {} if durations is None else {"duration": durations}
    data = io.BytesIO()
    images[0].save(data, "GIF", save_all=True, append_images=images[1:], **timing)
    return data.getvalue()


FLAG = flag(60, 30, "red", "lime", "blue")
OTHER_FLAG = flag(30, 40, "yellow", "cyan", "magenta")
FLAME = (Path(LEDFX_ASSETS_PATH) / "gifs" / "flame.webp").read_bytes()
WEB = {
    FLAG_URL: FLAG,
    HTTP_URL: FLAG,
    TEXT_URL: FLAG,
    BROKEN_URL: b"not a picture",
    LARGE_URL: bytes(10 * 1024 * 1024 + 1),
}


def upload(path: str | None, file_name: str, file: bytes | None) -> Step:
    return ("POST", ASSETS, Form(path, file_name, file))


def thumbnail(**query: str) -> Step:
    return (
        "GET",
        THUMBNAIL + "?" + "&".join(f"{k}={v}" for k, v in query.items()),
        None,
    )


def post(path: str, body: Body) -> Step:
    return ("POST", path, body)


def download(path: str) -> Step:
    return ("GET", f"{DOWNLOAD}?path={path}", None)


FLAG_IN_A_FOLDER = upload("icons/flag.png", "flag.png", FLAG)
ANIMATED = upload("flame.webp", "flame.webp", FLAME)

SCENARIOS: dict[str, list[Step]] = {
    "assets": [
        ("GET", ASSETS, None),
        FLAG_IN_A_FOLDER,
        ANIMATED,
        ("GET", ASSETS, None),
        # The same path again replaces the picture, without a word.
        upload("icons/flag.png", "other_flag.png", OTHER_FLAG),
        ("GET", ASSETS, None),
        ("DELETE", f"{ASSETS}?path=icons/flag.png", None),
        ("DELETE", ASSETS, {"path": "flame.webp"}),
        ("GET", ASSETS, None),
    ],
    "upload_refused": [
        upload(None, "flag.png", FLAG),
        upload("flag.png", "", None),
        upload("flag.png", "empty.png", b""),
        upload("flag.txt", "flag.png", FLAG),
        upload("flag.gif", "flag.png", FLAG),
        upload("flag.png", "text.png", b"not a picture"),
        upload("flag.png", "large.png", bytes(10 * 1024 * 1024 + 1)),
        upload("../flag.png", "flag.png", FLAG),
        upload("/flag.png", "flag.png", FLAG),
        upload("builtin://flag.png", "flag.png", FLAG),
        post(ASSETS, {"path": "flag.png"}),
        ("GET", ASSETS, None),
    ],
    "delete_refused": [
        FLAG_IN_A_FOLDER,
        ("DELETE", ASSETS, None),
        ("DELETE", ASSETS, {"path": 5}),
        ("DELETE", ASSETS, Raw("{not json")),
        ("DELETE", f"{ASSETS}?path=gone.png", None),
        ("DELETE", f"{ASSETS}?path=icons", None),
        ("DELETE", f"{ASSETS}?path=../config.json", None),
        ("DELETE", f"{ASSETS}?path=builtin://skull.gif", None),
        ("GET", ASSETS, None),
    ],
    "builtin": [("GET", "/api/assets_fixed", None)],
    "download": [
        FLAG_IN_A_FOLDER,
        ("GET", f"{DOWNLOAD}?path=icons/flag.png", None),
        ("GET", f"{DOWNLOAD}?path=builtin://skull.gif", None),
        ("GET", f"{DOWNLOAD}?path=builtin://pixelart/dj_bird.gif", None),
        ("GET", f"{DOWNLOAD}?path={FLAG_URL}", None),
        post(DOWNLOAD, {"path": "icons/flag.png"}),
        ("GET", DOWNLOAD, None),
        ("GET", f"{DOWNLOAD}?path=gone.png", None),
        ("GET", f"{DOWNLOAD}?path=icons", None),
        ("GET", f"{DOWNLOAD}?path=builtin://gone.gif", None),
        ("GET", f"{DOWNLOAD}?path=../config.json", None),
        ("GET", f"{DOWNLOAD}?path={GONE_URL}", None),
        post(DOWNLOAD, {}),
        post(DOWNLOAD, {"path": 5}),
        post(DOWNLOAD, Raw("{not json")),
    ],
    "content_types": [
        step
        for name, picture_format in (
            ("flag.jpg", "JPEG"),
            ("flag.jpeg", "JPEG"),
            ("flag.webp", "WEBP"),
            ("flag.bmp", "BMP"),
            ("flag.tiff", "TIFF"),
            ("flag.tif", "TIFF"),
            ("LARGE.PNG", "PNG"),
        )
        for step in (upload(name, name, as_format(picture_format)), download(name))
    ],
    "http": [
        download(HTTP_URL),
        thumbnail(path=HTTP_URL, size="32"),
        post(THUMBNAIL, {"path": HTTP_URL, "size": 16}),
        post(FRAMES, {"path_url": HTTP_URL}),
        post(REFRESH, {"url": HTTP_URL}),
        ("GET", CACHE, None),
        ("DELETE", f"{CACHE}?url={HTTP_URL}&all_variants=TRUE", None),
    ],
    "url_refused": [
        step
        for url in (TEXT_URL, BROKEN_URL, LARGE_URL, WIDE_URL)
        for step in (
            download(url),
            thumbnail(path=url),
            post(FRAMES, {"path_url": url}),
            post(REFRESH, {"url": url}),
        )
    ],
    "thumbnail_sizes": [
        FLAG_IN_A_FOLDER,
        upload("tall.png", "tall.png", OTHER_FLAG),
        upload("square.png", "square.png", flag(30, 30, "red", "blue")),
        upload("line.png", "line.png", flag(90, 1, "red", "blue")),
        upload("post.png", "post.png", flag(1, 90, "red")),
        thumbnail(path="icons/flag.png", size="16"),
        thumbnail(path="icons/flag.png", size="512"),
        thumbnail(path="tall.png"),
        thumbnail(path="tall.png", size="32", dimension="max"),
        thumbnail(path="tall.png", size="32", dimension="width"),
        thumbnail(path="tall.png", size="32", dimension="height"),
        thumbnail(path="square.png", size="32"),
        # Never less than one pixel.
        thumbnail(path="line.png", size="16"),
        thumbnail(path="line.png", size="16", dimension="width"),
        thumbnail(path="post.png", size="16"),
        thumbnail(path="post.png", size="16", dimension="height"),
        post(THUMBNAIL, {"path": "tall.png"}),
        post(THUMBNAIL, {"path": "tall.png", "size": 16, "dimension": "width"}),
        post(THUMBNAIL, {"path": "tall.png", "size": 512, "dimension": "height"}),
        post(THUMBNAIL, {"path": "tall.png", "size": 15}),
        post(THUMBNAIL, {"path": "tall.png", "size": 32.5}),
        post(THUMBNAIL, {"path": "tall.png", "size": True}),
        post(THUMBNAIL, {"path": 5}),
        thumbnail(path="tall.png", size="32.5"),
    ],
    "thumbnail": [
        FLAG_IN_A_FOLDER,
        ANIMATED,
        thumbnail(path="icons/flag.png"),
        thumbnail(path="icons/flag.png", size="32"),
        thumbnail(path="icons/flag.png", size="32", dimension="height"),
        thumbnail(path="icons/flag.png", size="32", dimension="width"),
        thumbnail(path="flame.webp", size="32"),
        thumbnail(path="flame.webp", size="32", animated="false"),
        thumbnail(path="builtin://skull.gif", size="32"),
        thumbnail(path=FLAG_URL, size="32"),
        # The cached one, and a new one in its place.
        thumbnail(path="icons/flag.png", size="32"),
        thumbnail(path="icons/flag.png", size="32", force_refresh="true"),
        post(THUMBNAIL, {"path": "icons/flag.png", "size": 32}),
        post(THUMBNAIL, {"path": "flame.webp", "size": 32, "animated": False}),
        post(THUMBNAIL, {"path": "icons/flag.png", "size": "32"}),
        thumbnail(path="flame.webp", size="16", animated="TRUE"),
        thumbnail(path="flame.webp", size="16", animated="yes"),
        post(THUMBNAIL, {"path": "flame.webp", "size": 32}),
    ],
    "thumbnail_refused": [
        FLAG_IN_A_FOLDER,
        thumbnail(size="32"),
        thumbnail(path="gone.png"),
        thumbnail(path="builtin://gone.gif"),
        thumbnail(path="../config.json"),
        thumbnail(path=GONE_URL),
        thumbnail(path="icons/flag.png", size="15"),
        thumbnail(path="icons/flag.png", size="513"),
        thumbnail(path="icons/flag.png", size="big"),
        thumbnail(path="icons/flag.png", dimension="depth"),
        post(THUMBNAIL, {}),
        post(THUMBNAIL, {"path": "icons/flag.png", "size": 513}),
        post(THUMBNAIL, {"path": "icons/flag.png", "size": None}),
        post(THUMBNAIL, {"path": "icons/flag.png", "dimension": "depth"}),
        post(THUMBNAIL, {"path": "icons/flag.png", "animated": "true"}),
        post(THUMBNAIL, {"path": "icons/flag.png", "force_refresh": 1}),
        post(THUMBNAIL, Raw("{not json")),
    ],
    "frames": [
        FLAG_IN_A_FOLDER,
        ANIMATED,
        post(FRAMES, {"path_url": "flame.webp"}),
        post(FRAMES, {"path_url": "builtin://skull.gif"}),
        post(FRAMES, {"path_url": "icons/flag.png"}),
        post(FRAMES, {"path_url": FLAG_URL}),
        post(FRAMES, {"path_url": "gone.gif"}),
        post(FRAMES, {"path_url": GONE_URL}),
        post(FRAMES, {"path_url": "../config.json"}),
        post(FRAMES, {"path_url": "file:///etc/passwd"}),
        post(FRAMES, {"path_url": ""}),
        post(FRAMES, {"path_url": 5}),
        post(FRAMES, {}),
        post(FRAMES, Raw("{not json")),
    ],
    "cache": [
        ("GET", CACHE, None),
        ("GET", f"{DOWNLOAD}?path={FLAG_URL}", None),
        thumbnail(path=FLAG_URL, size="32"),
        # A thumbnail counts in the totals, but isn't listed.
        ("GET", CACHE, None),
        post(REFRESH, {"url": FLAG_URL}),
        ("GET", CACHE, None),
        ("DELETE", f"{CACHE}?url={FLAG_URL}", None),
        ("DELETE", f"{CACHE}?url={FLAG_URL}", None),
        ("DELETE", f"{CACHE}?url={FLAG_URL}&all_variants=true", None),
        ("GET", CACHE, None),
        ("GET", f"{DOWNLOAD}?path={FLAG_URL}", None),
        ("DELETE", CACHE, None),
        ("GET", CACHE, None),
    ],
    "refresh": [
        FLAG_IN_A_FOLDER,
        thumbnail(path="icons/flag.png", size="32"),
        # Without all_variants, a picture of one's own keeps its thumbnails.
        post(REFRESH, {"url": "asset://icons/flag.png"}),
        post(REFRESH, {"url": "asset://icons/flag.png", "all_variants": True}),
        post(REFRESH, {"url": "asset://icons/flag.png", "all_variants": True}),
        post(REFRESH, {"url": GONE_URL}),
        post(REFRESH, {}),
        post(REFRESH, {"url": FLAG_URL, "all_variants": "true"}),
        post(REFRESH, Raw("{not json")),
        ("GET", CACHE, None),
    ],
}

_TIMES = re.compile(
    r'"(modified|cached_at|last_accessed|extracted_at)": "[^"]*"'
    r'|"(processing_time_ms)": \d+'
)


def scrubber(config_dir: Path) -> Callable[[str], str]:
    in_json = json.dumps(str(config_dir))[1:-1]

    def scrub(text: str) -> str:
        text = _TIMES.sub(lambda m: f'"{m[1] or m[2]}": "<time>"', text)
        text = text.replace(in_json, "<config>")
        if '"frames": [' not in text:
            return text
        answer = json.loads(text)
        frames = [picture(base64.b64decode(frame)) for frame in answer["frames"]]
        return json.dumps(answer | {"frames": frames})

    return scrub


class V1:
    """v1's image routes, over a config folder and a fake web."""

    def __init__(self, config_dir: Path) -> None:
        self.assets = config_dir / "assets"
        self.cache = config_dir / "cache" / "images"
        self._config_dir = config_dir

    def app(self) -> web.Application:
        ledfx = MagicMock(
            config_dir=str(self._config_dir),
            asset_work=AssetWork(),
            loop=asyncio.get_running_loop(),
        )
        ledfx.assets = Assets(ledfx)
        return build_app(ledfx, ENDPOINTS)

    async def replay(self, *steps: Step) -> list[object]:
        return await replay(self.app(), steps, scrubber(self._config_dir))


@pytest.fixture
def v1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> V1:
    fake_web(monkeypatch, WEB | {WIDE_URL: wide_picture()})
    init_image_cache(str(tmp_path))
    v1 = V1(tmp_path)
    v1.assets.mkdir()
    return v1


def wide_picture() -> bytes:
    data = io.BytesIO()
    Image.new("1", (4097, 4096)).save(data, "PNG")
    return data.getvalue()


@pytest.mark.parametrize("name", SCENARIOS)
async def test_v1_images_golden(name: str, v1: V1) -> None:
    check("images", name, await v1.replay(*SCENARIOS[name]))


async def test_v1_keeps_a_thumbnail_until_it_is_told_to_make_it_again(v1: V1) -> None:
    """The file changes here behind LedFx's back: an upload drops the
    thumbnails made of it."""
    small = thumbnail(path="flag.png", size="32")
    again = thumbnail(path="flag.png", size="32", force_refresh="TRUE")
    not_again = thumbnail(path="flag.png", size="32", force_refresh="yes")
    (v1.assets / "flag.png").write_bytes(FLAG)
    records = await v1.replay(small)
    (v1.assets / "flag.png").write_bytes(OTHER_FLAG)
    records += await v1.replay(small, not_again, again, small)
    (v1.assets / "flag.png").write_bytes(FLAG)
    asked = {"path": "flag.png", "size": 32}
    records += await v1.replay(
        post(THUMBNAIL, asked),
        post(THUMBNAIL, asked | {"force_refresh": False}),
        post(THUMBNAIL, asked | {"force_refresh": True}),
    )
    # The cached one is lost: it is made again.
    (v1.assets / "flag.png").write_bytes(OTHER_FLAG)
    for file in v1.cache.glob("*.png"):
        file.unlink()
    records += await v1.replay(small)
    check("images", "kept_thumbnail", records)


async def test_v1_with_files_that_no_upload_would_take(v1: V1) -> None:
    """Someone put them in the folder."""
    for name, data in {
        "text.png": b"not a picture",
        "flag.svg": b"<svg/>",
        "flag.ico": as_format("ICO"),
        "flag": FLAG,
        "two.gif": animation(2, [100, 100]),
        "timed.gif": animation(3, [100, 200, 300]),
        "untimed.gif": animation(3, None),
        "longest.gif": animation(1000, [20] * 1000),
        "too_long.gif": animation(1001, [20] * 1001),
    }.items():
        (v1.assets / name).write_bytes(data)
    records = await v1.replay(
        download("text.png"),
        thumbnail(path="text.png"),
        post(FRAMES, {"path_url": "text.png"}),
        download("flag.svg"),
        download("flag.ico"),
        thumbnail(path="flag.ico", size="16"),
        download("flag"),
        thumbnail(path="flag", size="16"),
        thumbnail(path="two.gif", size="16"),
        thumbnail(path="timed.gif", size="16"),
        thumbnail(path="untimed.gif", size="16"),
        thumbnail(path="longest.gif", size="16"),
        thumbnail(path="too_long.gif", size="16"),
        thumbnail(path="too_long.gif", size="16", animated="false"),
    )
    check("images", "odd_files", records)


async def test_v1_lists_only_the_users_pictures(v1: V1) -> None:
    for name in (
        "flag.png",
        "Thumbs.db",
        ".DS_Store",
        "desktop.ini",
        "readme.txt",
        "flag.tmp",
        "flag.png.tmp",
        ".asset_flag.png",  # named as an upload that isn't finished
        ".asset_flag.tmp",
    ):
        (v1.assets / name).write_bytes(FLAG)
    # The second time beside the file in which LedFx keeps what it found.
    check("images", "other_files", await v1.replay(*[("GET", ASSETS, None)] * 2))


async def test_v1_lists_a_changed_picture(v1: V1) -> None:
    """LedFx keeps the colors of each picture with the file's time. A picture
    that is put in place of another one may be older, and may even have the same
    time: then the list still shows the colors of the one before."""
    show: Step = ("GET", ASSETS, None)
    flag_png = v1.assets / "flag.png"

    def put(data: bytes, time: int) -> None:
        flag_png.write_bytes(data)
        os.utime(flag_png, (time, time))

    put(FLAG, 2000)
    records = await v1.replay(show)
    put(OTHER_FLAG, 1000)
    records += await v1.replay(show)
    put(FLAG, 1000)
    records += await v1.replay(show, ("DELETE", f"{ASSETS}?path=flag.png", None), show)
    # Nothing is left of the deleted one, whatever the time of the next.
    put(FLAG, 1000)
    records += await v1.replay(show)
    check("images", "changed_picture", records)


async def test_v1_when_a_picture_is_deleted_while_it_is_read(
    v1: V1, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deleted(path: str) -> io.BytesIO:
        raise FileNotFoundError(path)

    monkeypatch.setattr("ledfx.assets.read_picture", deleted)
    records = await v1.replay(FLAG_IN_A_FOLDER, thumbnail(path="icons/flag.png"))
    check("images", "deleted_meanwhile", records)


async def test_v1_when_something_unexpected_goes_wrong(
    v1: V1, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_access(*args: object, **options: object) -> NoReturn:
        raise PermissionError("no access")

    (v1.assets / "flag.png").write_bytes(FLAG)
    with monkeypatch.context() as patched:
        patched.setattr("ledfx.assets.read_picture", no_access)
        records = await v1.replay(thumbnail(path="flag.png"))
    monkeypatch.setattr("ledfx.utils.validate_url_safety", no_access)
    monkeypatch.setattr("ledfx.assets.get_assets_directory", no_access)
    records += await v1.replay(
        ("GET", ASSETS, None),
        FLAG_IN_A_FOLDER,
        ("DELETE", f"{ASSETS}?path=flag.png", None),
        download("flag.png"),
        thumbnail(path="flag.png"),
        download(FLAG_URL),
        thumbnail(path=FLAG_URL),
        post(REFRESH, {"url": FLAG_URL}),
    )
    check("images", "no_access", records)


async def test_v1_when_a_download_cannot_be_stored(
    v1: V1, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk, say: the cache logs that, and has no picture."""

    def not_stored(*args: object, **options: object) -> None:
        pass

    monkeypatch.setattr(ImageCache, "put", not_stored)
    records = await v1.replay(
        download(FLAG_URL),
        thumbnail(path=FLAG_URL),
        post(FRAMES, {"path_url": FLAG_URL}),
        post(REFRESH, {"url": FLAG_URL}),
        FLAG_IN_A_FOLDER,
        thumbnail(path="icons/flag.png"),
    )
    check("images", "not_stored", records)


async def test_v1_shows_the_first_frame_when_it_may_not_move(v1: V1) -> None:
    (v1.assets / "colors.gif").write_bytes(animation(3, None))
    _, path, _ = thumbnail(path="colors.gif", size="16", animated="false")
    async with TestClient(TestServer(v1.app())) as client:
        answer = await (await client.get(path)).read()
    with Image.open(io.BytesIO(answer)) as image:
        assert image.getpixel((8, 4)) == (255, 0, 0)


@pytest.mark.parametrize(
    ("mode", "shown_mode"), [("L", "L"), ("RGBA", "RGB"), ("P", "RGB")]
)
async def test_v1_keeps_the_thumbnail_of_a_grey_picture_grey(
    v1: V1, mode: str, shown_mode: str
) -> None:
    with Image.open(io.BytesIO(FLAG)) as image:
        image.convert(mode).save(v1.assets / "flag.png")
    _, path, _ = thumbnail(path="flag.png", size="16")
    async with TestClient(TestServer(v1.app())) as client:
        answer = await (await client.get(path)).read()
    with Image.open(io.BytesIO(answer)) as image:
        assert image.mode == shown_mode


async def test_v1_without_an_image_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_web(monkeypatch, {FLAG_URL: FLAG})
    monkeypatch.setattr("ledfx.utils._image_cache", None)
    ledfx = MagicMock(
        config_dir=str(tmp_path),
        asset_work=AssetWork(),
        loop=asyncio.get_running_loop(),
    )
    ledfx.assets = Assets(ledfx)
    app = build_app(ledfx, ENDPOINTS)
    steps: list[Step] = [
        FLAG_IN_A_FOLDER,
        thumbnail(path="icons/flag.png", size="32"),
        ("GET", CACHE, None),
        ("DELETE", CACHE, None),
        post(REFRESH, {"url": FLAG_URL}),
        ("GET", f"{DOWNLOAD}?path={FLAG_URL}", None),
        thumbnail(path=FLAG_URL),
    ]
    check("images", "no_cache", await replay(app, steps, scrubber(tmp_path)))


@pytest.mark.skipif(updating(), reason="recording")
def test_every_images_golden_has_a_scenario() -> None:
    assert golden_names("images") == {
        *SCENARIOS,
        "changed_picture",
        "deleted_meanwhile",
        "kept_thumbnail",
        "no_access",
        "no_cache",
        "not_stored",
        "odd_files",
        "other_files",
    }
