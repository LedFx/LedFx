"""v1 goldens for the images: the asset folder, the built-in pictures,
downloads, thumbnails, GIF frames and the image cache.

Recorded before their logic moved out of the handlers; every later change must
keep these bytes, except where a commit re-records a golden on purpose and says
so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

A picture is recorded as its content type, format, size and frame count: its
bytes change with Pillow's version. Times are replaced, for they differ in
every run.
"""

import base64
import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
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


FLAG = flag(60, 30, "red", "lime", "blue")
OTHER_FLAG = flag(30, 40, "yellow", "cyan", "magenta")
SKULL = (Path(LEDFX_ASSETS_PATH) / "gifs" / "skull.gif").read_bytes()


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


FLAG_IN_A_FOLDER = upload("icons/flag.png", "flag.png", FLAG)
ANIMATED = upload("skull.gif", "skull.gif", SKULL)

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
        ("DELETE", ASSETS, {"path": "skull.gif"}),
        ("GET", ASSETS, None),
    ],
    "upload_refused": [
        upload(None, "flag.png", FLAG),
        upload("flag.png", "", None),
        upload("flag.png", "empty.png", b""),
        upload("flag.txt", "flag.png", FLAG),
        upload("flag.gif", "flag.png", FLAG),
        upload("flag.png", "text.png", b"not a picture"),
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
    "thumbnail": [
        FLAG_IN_A_FOLDER,
        ANIMATED,
        thumbnail(path="icons/flag.png"),
        thumbnail(path="icons/flag.png", size="32"),
        thumbnail(path="icons/flag.png", size="32", dimension="height"),
        thumbnail(path="icons/flag.png", size="32", dimension="width"),
        thumbnail(path="skull.gif", size="32"),
        thumbnail(path="skull.gif", size="32", animated="false"),
        thumbnail(path="builtin://skull.gif", size="32"),
        thumbnail(path=FLAG_URL, size="32"),
        # The cached one, and a new one in its place.
        thumbnail(path="icons/flag.png", size="32"),
        thumbnail(path="icons/flag.png", size="32", force_refresh="true"),
        post(THUMBNAIL, {"path": "icons/flag.png", "size": 32}),
        post(THUMBNAIL, {"path": "skull.gif", "size": 32, "animated": False}),
        post(THUMBNAIL, {"path": "icons/flag.png", "size": "32"}),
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
        post(FRAMES, {"path_url": "skull.gif"}),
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


@pytest.mark.parametrize("name", SCENARIOS)
async def test_v1_images_golden(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_web(monkeypatch, {FLAG_URL: FLAG})
    init_image_cache(str(tmp_path))
    ledfx = MagicMock(config_dir=str(tmp_path), asset_work=AssetWork())
    ledfx.assets = Assets(ledfx)
    app = build_app(ledfx, ENDPOINTS)
    check("images", name, await replay(app, SCENARIOS[name], scrubber(tmp_path)))


async def test_v1_without_an_image_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_web(monkeypatch, {FLAG_URL: FLAG})
    monkeypatch.setattr("ledfx.utils._image_cache", None)
    ledfx = MagicMock(config_dir=str(tmp_path), asset_work=AssetWork())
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
    assert golden_names("images") == {*SCENARIOS, "no_cache"}
