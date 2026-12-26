"""/api/v2 assets, images and the image cache."""

import asyncio
import base64
import builtins
import io
import os
import struct
import threading
import time
import zlib
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import ParamSpec, TypeVar
from unittest.mock import MagicMock

import pytest
from aiohttp import FormData
from PIL import Image
from pydantic import TypeAdapter
from typing_extensions import override

import ledfx.assets
import ledfx.images
from ledfx.api.v2.core.problem import PROBLEM_PREFIX
from ledfx.api.v2.models.images import Asset, CachedPicture, ImageCacheState
from ledfx.errors import NotReady
from ledfx.libraries.cache import ImageCache
from ledfx.messages import Message
from ledfx.utilities.gradient_extraction import PictureGradients
from ledfx.utils import get_image_cache, init_image_cache
from tests.api_v2.conftest import Client
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import FakeWeb, fake_web
from tests.test_utilities.jpegs import jpeg_with_scans
from tests.test_utilities.resource_changes import resource_changes

V = "/api/v2"
WEB = "https://images.example.com/flag.png"
GONE = "https://images.example.com/gone.png?token=5ec2e7"
TOO_MANY_PIXELS = (
    "This picture has too many pixels. LedFx takes as many as 4096 × 4096: make it"
    " smaller."
)
TOO_MANY_SCANS = (
    "This JPEG takes very long to open, because of how it was saved. Save it again as"
    " a PNG or JPEG."
)


_ASSETS = TypeAdapter(list[Asset])
_P = ParamSpec("_P")
_R = TypeVar("_R")


def png(color: str = "red", width: int = 32, height: int = 32) -> bytes:
    """Not compressed, so that every color takes the same number of bytes. What
    a compressor makes of them differs from one system to the next."""
    data = io.BytesIO()
    Image.new("RGB", (width, height), color).save(data, "PNG", compress_level=0)
    return data.getvalue()


def png_that_says_its_size(width: int, height: int) -> bytes:
    """A small file, as only its header tells of so many pixels."""
    header = b"IHDR" + struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    start = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(header) - 4) + header
    return start + struct.pack(">I", zlib.crc32(header)) + png()[33:]


def jpeg() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(data, "JPEG")
    return data.getvalue()


def gif(*colors: str) -> bytes:
    data = io.BytesIO()
    first, *others = (Image.new("RGB", (32, 16), color) for color in colors)
    first.save(data, "GIF", save_all=True, append_images=others, duration=100)
    return data.getvalue()


@pytest.fixture
def pictures(tmp_path: Path) -> Path:
    """The user's asset folder."""
    folder = tmp_path / "assets"
    (folder / "icons").mkdir(parents=True)
    (folder / "icons" / "led.png").write_bytes(png())
    (folder / "moving.gif").write_bytes(gif("red", "blue", "lime"))
    return folder


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> FakeWeb:
    return fake_web(monkeypatch, {WEB: png("blue")})


@pytest.fixture
def v2_ledfx(
    tmp_path: Path, pictures: Path, web: FakeWeb, monkeypatch: pytest.MonkeyPatch
) -> MagicMock:
    built_in = tmp_path / "built_in"
    (built_in / "pixelart").mkdir(parents=True)
    (built_in / "pixelart" / "dj_bird.gif").write_bytes(gif("red", "blue"))
    monkeypatch.setattr("ledfx.assets.BUILTIN_ASSETS_DIRECTORY", str(built_in))
    init_image_cache(str(tmp_path))
    core = fake_ledfx()
    core.config_dir = str(tmp_path)
    core.assets = ledfx.assets.Assets(core)
    return core


def upload(path: str, file: bytes, **fields: str) -> FormData:
    form = FormData()
    form.add_field("path", path)
    form.add_field("file", file, filename="picture")
    for name, value in fields.items():
        form.add_field(name, value)
    return form


async def listed(client: Client, **query: str) -> list[Asset]:
    response = await client.get(f"{V}/assets", params=query)
    assert response.status == 200, await response.text()
    return _ASSETS.validate_json(await response.read())


async def expect_problem(
    client: Client, path: str, status: int, type_: str, **query: str
) -> str:
    """GET path is refused; returns the detail."""
    response = await client.get(V + path, params=query)
    problem = await response.json()
    assert (response.status, problem["type"]) == (status, PROBLEM_PREFIX + type_)
    return problem["detail"]


async def picture_of(client: Client, path: str, **query: str) -> Image.Image:
    response = await client.get(V + path, params=query)
    assert response.status == 200, await response.text()
    image = Image.open(io.BytesIO(await response.read()))
    assert response.content_type == image.get_format_mimetype()
    return image


async def download(client: Client, url: str = WEB) -> None:
    response = await client.post(f"{V}/image-cache/refresh", json={"url": url})
    assert response.status == 200, await response.text()


# --- assets --------------------------------------------------------------------


async def test_the_list_has_the_users_pictures_and_then_the_built_in_ones(
    v2_client: Client,
) -> None:
    assets = await listed(v2_client)
    assert [(a.source, a.path, a.src, a.name) for a in assets] == [
        ("user", "icons/led.png", "icons/led.png", "led.png"),
        ("user", "moving.gif", "moving.gif", "moving.gif"),
        (
            "builtin",
            "pixelart/dj_bird.gif",
            "builtin://pixelart/dj_bird.gif",
            "DJ bird",
        ),
    ]
    assert assets[1] == Asset(
        src="moving.gif",
        source="user",
        path="moving.gif",
        name="moving.gif",
        size_bytes=len(gif("red", "blue", "lime")),
        modified_at=assets[1].modified_at,
        width=32,
        height=16,
        format="GIF",
        frame_count=3,
        animated=True,
    )


def test_each_built_in_picture_has_a_name_of_its_own() -> None:
    names = ledfx.assets.BUILTIN_NAMES
    folder = Path(ledfx.assets.BUILTIN_ASSETS_DIRECTORY)
    files = {p.relative_to(folder).as_posix() for p in folder.rglob("*.*")}
    assert names.keys() == {path for path in files if not path.endswith(".txt")}
    assert len(set(names.values())) == len(names)


@pytest.mark.parametrize("source", ["user", "builtin"])
async def test_the_list_can_have_one_source(v2_client: Client, source: str) -> None:
    assets = await listed(v2_client, source=source)
    assert {a.source for a in assets} == {source}


async def test_a_picture_that_cannot_be_read_is_listed_without_a_size(
    v2_client: Client, pictures: Path
) -> None:
    (pictures / "broken.png").write_bytes(b"no picture")
    broken = (await listed(v2_client, source="user"))[0]
    assert broken.path == "broken.png"
    assert (broken.width, broken.height, broken.format) == (None, None, None)


async def test_the_list_works_out_no_colors(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    extract = MagicMock()
    monkeypatch.setattr("ledfx.assets.extract_gradient_metadata", extract)
    await listed(v2_client)
    extract.assert_not_called()


async def test_an_upload_answers_with_the_listed_picture(
    v2_client: Client, pictures: Path
) -> None:
    file = png("lime", 20, 10)
    response = await v2_client.post(
        f"{V}/assets", data=upload("new/./deep\\lime.png", file)
    )
    assert response.status == 201, await response.text()
    stored = Asset.model_validate_json(await response.read())
    assert stored in await listed(v2_client, source="user")
    assert (stored.src, stored.width) == ("new/deep/lime.png", 20)
    assert (pictures / "new" / "deep" / "lime.png").read_bytes() == file


@pytest.mark.parametrize("path", ["/images/content", "/images/thumbnail"])
async def test_a_version_makes_an_address_that_a_browser_has_not_seen(
    v2_client: Client, path: str
) -> None:
    query = {"src": "icons/led.png", "version": "2026-12-26T08:00:00Z"}
    await picture_of(v2_client, path, **query)
    too_long = await v2_client.get(V + path, params=query | {"version": "x" * 129})
    assert too_long.status == 422


async def test_a_free_name_has_no_thumbnail_of_an_earlier_picture(
    v2_client: Client, pictures: Path
) -> None:
    """Which stays when somebody deletes the file by hand."""
    for color, shown in (("lime", (0, 255, 0)), ("blue", (0, 0, 255))):
        response = await v2_client.post(
            f"{V}/assets", data=upload("icons/led.png", png(color))
        )
        src = (await response.json())["src"]
        assert src == "icons/led (2).png"
        thumbnail = await picture_of(v2_client, "/images/thumbnail", src=src)
        assert thumbnail.getpixel((0, 0)) == shown
        (pictures / src).unlink()


@pytest.mark.parametrize("overwrite", ["false", "true"])
async def test_a_bad_file_is_refused_as_that_also_when_its_name_is_taken(
    v2_client: Client, pictures: Path, overwrite: str
) -> None:
    """Nobody is asked about the name of a file that LedFx doesn't take."""
    form = upload("icons/led.png", b"no picture", overwrite=overwrite)
    response = await v2_client.post(f"{V}/assets", data=form)
    assert response.status == 422, await response.text()
    [error] = (await response.json())["errors"]
    assert error["loc"] == ["body", "file"]
    assert [each.name for each in (pictures / "icons").iterdir()] == ["led.png"]
    assert (pictures / "icons" / "led.png").read_bytes() == png()


async def test_an_upload_answers_also_when_the_picture_is_deleted_at_once(
    v2_client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = ledfx.assets.StagedAsset.publish

    def publish_then_delete(staged: ledfx.assets.StagedAsset) -> str:
        path = publish(staged)
        Path(path).unlink()
        return path

    monkeypatch.setattr(ledfx.assets.StagedAsset, "publish", publish_then_delete)
    response = await v2_client.post(f"{V}/assets", data=upload("new.png", png()))
    assert response.status == 201, await response.text()
    assert (await response.json())["path"] == "new.png"
    assert not (pictures / "new.png").exists()


async def test_an_upload_replaces_a_picture_only_when_told(
    v2_client: Client, pictures: Path
) -> None:
    response = await v2_client.post(
        f"{V}/assets", data=upload("icons/led.png", png("lime"))
    )
    assert response.status == 201
    stored = Asset.model_validate_json(await response.read())
    assert (stored.src, stored.path) == ("icons/led (2).png",) * 2
    assert stored in await listed(v2_client, source="user")
    assert (pictures / "icons" / "led.png").read_bytes() == png()
    assert (pictures / "icons" / "led (2).png").read_bytes() == png("lime")

    response = await v2_client.post(
        f"{V}/assets", data=upload("icons/led.png", png("blue"), overwrite="true")
    )
    assert response.status == 201
    assert (await response.json())["path"] == "icons/led.png"
    assert (pictures / "icons" / "led.png").read_bytes() == png("blue")


async def test_the_cover_of_the_track_is_not_one_of_the_users_pictures(
    v2_client: Client, v2_ledfx: MagicMock, pictures: Path
) -> None:
    """LedFx replaces and deletes it, so nobody can put a picture there either.
    What effects show is still found by its path."""
    (pictures / "now_playing").mkdir()
    cover = pictures / "now_playing" / "now_playing.png"
    cover.write_bytes(png())
    (pictures / "now_playing" / "mine.png").write_bytes(png())

    listed_paths = [asset.path for asset in await listed(v2_client, source="user")]
    assert listed_paths == ["icons/led.png", "moving.gif", "now_playing/mine.png"]
    await picture_of(v2_client, "/images/content", src="now_playing/now_playing.png")

    for path in ("now_playing/now_playing.png", "./Now_Playing\\now_playing.JPG"):
        for overwrite in ("false", "true"):
            form = upload(path, png("lime"), overwrite=overwrite)
            response = await v2_client.post(f"{V}/assets", data=form)
            assert response.status == 422, await response.text()
            [error] = (await response.json())["errors"]
            assert error["loc"] == ["body", "path"]
    assert cover.read_bytes() == png()
    assert resource_changes(v2_ledfx) == []


async def test_a_client_can_ask_what_an_upload_may_be(v2_client: Client) -> None:
    response = await v2_client.get(f"{V}/assets/accepted-types")
    assert response.status == 200
    assert await response.json() == {
        "extensions": [
            ".bmp",
            ".gif",
            ".ico",
            ".jpeg",
            ".jpg",
            ".png",
            ".tif",
            ".tiff",
            ".webp",
        ],
        "max_size_bytes": 10 * 1024**2,
    }


@pytest.mark.parametrize("uploaded_as", ["icons/led.png", "./icons//led.png"])
async def test_a_replaced_picture_has_a_new_thumbnail_and_new_colors(
    v2_client: Client, uploaded_as: str
) -> None:
    async def shown() -> tuple[object, str]:
        # Another way to write the path of the same picture
        thumbnail = await picture_of(
            v2_client, "/images/thumbnail", src="icons/./led.png"
        )
        response = await v2_client.get(
            f"{V}/images/gradients", params={"src": "icons/led.png"}
        )
        return thumbnail.getpixel((0, 0)), (await response.json())["background_color"]

    assert await shown() == ((255, 0, 0), "#ff0000")
    response = await v2_client.post(
        f"{V}/assets", data=upload(uploaded_as, png("blue"), overwrite="true")
    )
    assert response.status == 201
    assert await shown() == ((0, 0, 255), "#0000ff")


async def main_color_in_v2(client: Client, _config_dir: str) -> str | None:
    response = await client.get(
        f"{V}/images/gradients", params={"src": "icons/led.png"}
    )
    return (await response.json())["background_color"]


async def main_color_in_v1(_client: Client, config_dir: str) -> str | None:
    listed_in_v1 = await asyncio.to_thread(ledfx.assets.list_assets, config_dir)
    [gradients] = [
        asset["gradients"] for asset in listed_in_v1 if asset["path"] == "icons/led.png"
    ]
    assert gradients is not None
    return gradients["metadata"]["background_color"]


def write_at_the_same_time(picture: Path, data: bytes | None = None) -> None:
    """As within one tick of the clock, which is 16 ms on Windows. Without data
    the picture stays as it is."""
    if data is not None:
        picture.write_bytes(data)
    os.utime(picture, (1_700_000_000, 1_700_000_000))


@pytest.mark.parametrize("main_color", [main_color_in_v1, main_color_in_v2])
async def test_a_picture_replaced_within_a_tick_of_the_clock_has_new_colors(
    v2_client: Client,
    v2_ledfx: MagicMock,
    pictures: Path,
    main_color: Callable[[Client, str], Awaitable[str | None]],
) -> None:
    """Of the same size, too."""
    old, new = png("lime"), png("blue")
    assert len(old) == len(new)
    picture = pictures / "icons" / "led.png"
    write_at_the_same_time(picture, old)
    assert await main_color(v2_client, v2_ledfx.config_dir) == "#00ff00"

    await v2_ledfx.assets.store("icons/led.png", new, allow_overwrite=True)
    write_at_the_same_time(picture)

    assert await main_color(v2_client, v2_ledfx.config_dir) == "#0000ff"


async def test_colors_worked_out_during_an_upload_are_not_kept_for_the_new_picture(
    v2_client: Client,
    v2_ledfx: MagicMock,
    pictures: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = pictures / "icons" / "led.png"
    write_at_the_same_time(picture, png("lime"))
    extract = ledfx.assets.extract_gradient_metadata

    def upload_meanwhile(old: io.BytesIO) -> PictureGradients:
        ledfx.assets.store_asset(
            v2_ledfx.config_dir, "icons/led.png", png("blue"), allow_overwrite=True
        )
        write_at_the_same_time(picture)
        return extract(old)

    with monkeypatch.context() as during_an_upload:
        during_an_upload.setattr(
            "ledfx.assets.extract_gradient_metadata", upload_meanwhile
        )
        assert await main_color_in_v2(v2_client, v2_ledfx.config_dir) == "#00ff00"

    assert await main_color_in_v2(v2_client, v2_ledfx.config_dir) == "#0000ff"


async def test_a_deleted_picture_leaves_no_colors_however_its_path_is_written(
    v2_client: Client, v2_ledfx: MagicMock, pictures: Path
) -> None:
    await v2_client.get(f"{V}/images/gradients", params={"src": "icons/led.png"})
    kept = ledfx.assets._load_asset_metadata_cache(str(pictures))
    assert "icons/led.png" in kept

    ledfx.assets.remove_asset(v2_ledfx.config_dir, "./icons//led.png")

    assert ledfx.assets._load_asset_metadata_cache(str(pictures)) == {}


@pytest.mark.parametrize(
    ("path", "file", "field"),
    [
        ("../led.png", png(), "path"),
        ("icons/../led.png", png(), "path"),
        ("/etc/led.png", png(), "path"),
        ("builtin://led.png", png(), "path"),
        ("led.txt", png(), "path"),
        ("a\0b.png", png(), "path"),
        ("ä" * 256 + ".png", png(), "path"),
        ("a:b.png", png(), "path"),
        (".asset_led.png", png(), "path"),
        ("ä" * 256 + "/led.png", png(), "path"),
        ("icons/led.png/led.png", png(), "path"),
        ("led.png", b"no picture", "file"),
        ("led.gif", png(), "file"),
        ("led.png", b"", "file"),
    ],
)
async def test_a_refused_upload_names_the_part(
    v2_client: Client, path: str, file: bytes, field: str, tmp_path: Path
) -> None:
    before = await listed(v2_client)
    response = await v2_client.post(f"{V}/assets", data=upload(path, file))
    assert response.status == 422, await response.text()
    problem = await response.json()
    assert [error["loc"] for error in problem["errors"]] == [["body", field]]
    assert str(tmp_path) not in problem["detail"]
    assert await listed(v2_client) == before


@pytest.mark.parametrize(
    ("path", "file", "detail"),
    [
        (
            "led.png",
            jpeg(),
            "This is a JPEG with the ending .png: rename it to .jpg.",
        ),
        ("led.jpg", png(), "This is a PNG with the ending .jpg: rename it to .png."),
        (
            "led.png",
            b"no picture",
            (
                "LedFx can't read this file as a picture. It is damaged, or another"
                " kind of file."
            ),
        ),
        (
            "led.png",
            png_that_says_its_size(20_000, 20_000),
            TOO_MANY_PIXELS,
        ),
        (
            "led.png",
            png_that_says_its_size(5_000, 5_000),
            TOO_MANY_PIXELS,
        ),
        pytest.param(
            "photo.jpg", jpeg_with_scans(31), TOO_MANY_SCANS, id="too many scans"
        ),
        (
            "photo.heic",
            png(),
            "LedFx doesn't take .heic files. Save the picture as a PNG or JPEG.",
        ),
        ("led", png(), "The name of a picture needs an ending, such as .png."),
        (
            "ä" * 256 + ".png",
            png(),
            "LedFx can't store a picture with this name: give it another one.",
        ),
    ],
)
async def test_a_refused_upload_says_what_helps(
    v2_client: Client, path: str, file: bytes, detail: str
) -> None:
    response = await v2_client.post(f"{V}/assets", data=upload(path, file))
    assert response.status == 422
    problem = await response.json()
    assert problem["detail"] == detail
    assert [error["msg"] for error in problem["errors"]] == [detail]


async def test_an_animation_that_is_too_long_is_refused_with_what_helps(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.utilities.security_utils.MAX_IMAGE_FRAMES", 1)
    response = await v2_client.post(
        f"{V}/assets", data=upload("moves.gif", gif("red", "blue"))
    )
    assert (await response.json())["detail"] == (
        "This animation has too many frames, or too large ones: make it shorter or"
        " smaller."
    )


async def test_a_picture_that_is_gone_is_called_a_picture(v2_client: Client) -> None:
    for src, detail in (
        ("moves.gif", "Picture 'moves.gif' not found"),
        ("builtin://moves.gif", "Built-in picture 'moves.gif' not found"),
    ):
        assert (
            await expect_problem(
                v2_client, "/images/thumbnail", 404, "not-found", src=src
            )
            == detail
        )


async def test_a_picture_cannot_take_the_place_of_a_folder(
    v2_client: Client, pictures: Path
) -> None:
    (pictures / "folder.png").mkdir()
    response = await v2_client.post(
        f"{V}/assets", data=upload("folder.png", png(), overwrite="true")
    )
    assert response.status == 422


async def test_an_upload_over_10_mb_is_413(v2_client: Client) -> None:
    response = await v2_client.post(
        f"{V}/assets", data=upload("large.png", bytes(10 * 1024**2 + 1))
    )
    assert response.status == 413
    assert (await response.json())["detail"] == "This picture is larger than 10 MB."


async def test_the_other_pages_hear_of_a_change(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    """Under the path the list gives the picture, and not of a refused change."""

    async def send(path: str, file: bytes, **fields: str) -> int:
        form = upload(path, file, **fields)
        return (await v2_client.post(f"{V}/assets", data=form)).status

    async def delete(path: str) -> int:
        return (await v2_client.delete(f"{V}/assets", params={"path": path})).status

    assert await send("new/./deep\\lime.png", png("lime")) == 201
    assert await send("icons/led.png", png("lime")) == 201
    assert await send("icons/led.png", b"no picture", overwrite="true") == 422
    assert await send("icons/led.png", png("lime"), overwrite="true") == 201
    assert await delete("./icons//led.png") == 204
    assert await delete("icons/led.png") == 404
    assert resource_changes(v2_ledfx) == [
        ("asset", "new/deep/lime.png", "changed"),
        ("asset", "icons/led (2).png", "changed"),
        ("asset", "icons/led.png", "changed"),
        ("asset", "icons/led.png", "removed"),
    ]


async def test_a_picture_is_deleted(v2_client: Client, pictures: Path) -> None:
    for status in (204, 404):
        response = await v2_client.delete(
            f"{V}/assets", params={"path": "icons/led.png"}
        )
        assert response.status == status
    assert not (pictures / "icons").exists()  # it was the last one there


@pytest.mark.parametrize(
    "path",
    [
        "../config.json",
        "icons/../led.png",
        "builtin://pixelart/dj_bird.gif",
        "notes.txt",
        "./notes.txt ",
        ".asset_metadata_cache.json",
    ],
)
async def test_only_the_users_pictures_can_be_deleted(
    v2_client: Client, v2_ledfx: MagicMock, pictures: Path, path: str
) -> None:
    for name in ("notes.txt", ".asset_metadata_cache.json"):
        (pictures / name).write_text("{}")
    response = await v2_client.delete(f"{V}/assets", params={"path": path})
    assert response.status == 422
    assert len(await listed(v2_client)) == 3
    assert (pictures / "notes.txt").exists()
    assert (pictures / ".asset_metadata_cache.json").exists()
    assert resource_changes(v2_ledfx) == []


async def test_a_picture_with_a_long_path_can_be_deleted(
    v2_client: Client, pictures: Path
) -> None:
    folder = pictures / "/".join(["f" * 90] * 3)
    folder.mkdir(parents=True)
    (folder / "led.png").write_bytes(png())
    [long] = [asset.path for asset in await listed(v2_client) if asset.path[:2] == "ff"]
    response = await v2_client.delete(f"{V}/assets", params={"path": long})
    assert response.status == 204, await response.text()


# --- images --------------------------------------------------------------------

MADE_OF_A_PICTURE = [
    "/images/content",
    "/images/thumbnail",
    "/images/frames",
    "/images/gradients",
]


async def test_the_content_is_the_stored_picture(
    v2_client: Client, pictures: Path
) -> None:
    await download(v2_client)
    for src, type_, data in (
        ("icons/led.png", "image/png", png()),
        ("builtin://pixelart/dj_bird.gif", "image/gif", gif("red", "blue")),
        (WEB, "image/png", png("blue")),
    ):
        response = await v2_client.get(f"{V}/images/content", params={"src": src})
        assert (response.status, response.content_type) == (200, type_)
        assert await response.read() == data


@pytest.mark.parametrize(
    ("query", "size", "format_"),
    [
        ({}, (128, 64), "WEBP"),
        ({"size_px": "20"}, (20, 10), "WEBP"),
        ({"size_px": "20", "dimension": "height"}, (40, 20), "WEBP"),
        ({"size_px": "20", "animated": "false"}, (20, 10), "PNG"),
    ],
)
async def test_a_thumbnail_has_the_asked_size(
    v2_client: Client, query: dict[str, str], size: tuple[int, int], format_: str
) -> None:
    for _ in range(2):  # made, then from the cache
        thumbnail = await picture_of(
            v2_client, "/images/thumbnail", src="moving.gif", **query
        )
        assert (thumbnail.size, thumbnail.format) == (size, format_)


async def test_frames_are_counted_and_made_smaller(
    v2_client: Client, pictures: Path
) -> None:
    response = await v2_client.get(
        f"{V}/images/frames",
        params={"src": "moving.gif", "size_px": "16", "max_frames": "2"},
    )
    assert response.status == 200, await response.text()
    answer = await response.json()
    assert answer["frame_count"] == 3
    frames = [
        Image.open(io.BytesIO(base64.b64decode(frame))) for frame in answer["frames"]
    ]
    assert [(frame.format, frame.size) for frame in frames] == [("JPEG", (16, 8))] * 2


async def test_frames_are_made_on_the_threads_for_pictures(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[str] = []
    make = ledfx.images.jpeg_frames

    def make_and_note(image: Image.Image, max_size_px: int) -> Iterator[bytes]:
        threads.append(threading.current_thread().name)
        return make(image, max_size_px)

    monkeypatch.setattr("ledfx.images.jpeg_frames", make_and_note)
    await v2_client.get(f"{V}/images/frames", params={"src": "moving.gif"})
    [thread] = threads
    assert thread.startswith("pictures")


@pytest.mark.parametrize("path", ["/images/thumbnail", "/images/frames"])
async def test_an_animation_that_is_too_long_is_refused(
    v2_client: Client, pictures: Path, path: str
) -> None:
    """Someone put it in the folder: an upload of it is refused."""
    (pictures / "long.gif").write_bytes(gif(*["red", "blue"] * 500, "red"))
    detail = await expect_problem(v2_client, path, 422, "validation", src="long.gif")
    assert detail == "The picture has too many frames, or too large ones"


@pytest.mark.parametrize(
    "path", ["/images/thumbnail", "/images/frames", "/images/gradients"]
)
async def test_a_jpeg_that_takes_too_long_is_refused_with_what_helps(
    v2_client: Client, pictures: Path, path: str
) -> None:
    """Someone put it in the folder, or uploaded it to an earlier LedFx."""
    (pictures / "photo.jpg").write_bytes(jpeg_with_scans(31))
    detail = await expect_problem(v2_client, path, 422, "validation", src="photo.jpg")
    assert detail == TOO_MANY_SCANS


async def test_that_a_jpeg_takes_too_long_has_a_key(
    v2_client: Client, pictures: Path, web: FakeWeb
) -> None:
    (pictures / "photo.jpg").write_bytes(jpeg_with_scans(31))
    web.images[WEB] = jpeg_with_scans(31)
    for refused in (
        await v2_client.post(
            f"{V}/assets", data=upload("new.jpg", jpeg_with_scans(31))
        ),
        await v2_client.get(f"{V}/images/thumbnail", params={"src": "photo.jpg"}),
        await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB}),
    ):
        message = (await refused.json())["message"]
        assert message == {"key": "picture_too_slow_to_open", "params": {}}


async def test_a_jpeg_from_the_web_that_takes_too_long_is_not_kept(
    v2_client: Client, web: FakeWeb
) -> None:
    web.images[WEB] = jpeg_with_scans(31)
    web.stated_lengths[WEB] = None  # such a picture is decoded to see if it is whole
    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})
    assert response.status == 422
    assert (await response.json())["detail"] == TOO_MANY_SCANS
    assert (await cached(v2_client)).pictures == []


async def test_small_frames_keep_their_size(v2_client: Client) -> None:
    response = await v2_client.get(f"{V}/images/frames", params={"src": "moving.gif"})
    frames = (await response.json())["frames"]
    assert len(frames) == 3
    assert Image.open(io.BytesIO(base64.b64decode(frames[0]))).size == (32, 16)


@pytest.mark.parametrize(
    "src", ["icons/led.png", "builtin://pixelart/dj_bird.gif", WEB]
)
async def test_a_picture_has_gradients(v2_client: Client, src: str) -> None:
    await download(v2_client)
    response = await v2_client.get(f"{V}/images/gradients", params={"src": src})
    assert response.status == 200, await response.text()
    colors = await response.json()
    assert colors.keys() == {"led_safe", "led_punchy", "led_max", "background_color"}
    assert colors["led_safe"].startswith("linear-gradient(90deg, rgb(")


async def test_colors_are_worked_out_once_and_shared_with_v1(
    v2_client: Client, v2_ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    extract = MagicMock(side_effect=ledfx.assets.extract_gradient_metadata)
    monkeypatch.setattr("ledfx.assets.extract_gradient_metadata", extract)
    for _ in range(2):
        await v2_client.get(f"{V}/images/gradients", params={"src": "icons/led.png"})
    assert extract.call_count == 1

    v1 = await asyncio.to_thread(ledfx.assets.list_assets, v2_ledfx.config_dir)
    assert [asset["path"] for asset in v1] == ["icons/led.png", "moving.gif"]
    assert extract.call_count == 2  # moving.gif


async def test_the_colors_of_a_picture_from_the_web_are_kept_with_it(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    extract = MagicMock()
    monkeypatch.setattr("ledfx.images.extract_gradient_metadata", extract)
    await download(v2_client)
    response = await v2_client.get(f"{V}/images/gradients", params={"src": WEB})
    assert (await response.json())["background_color"] == "#0000ff"
    extract.assert_not_called()


async def test_colors_do_not_wait_for_a_list_of_v1(v2_client: Client) -> None:
    """It can hold the metadata cache for longer than a client waits."""
    with ledfx.assets._metadata_cache_lock:
        response = await v2_client.get(
            f"{V}/images/gradients", params={"src": "icons/led.png"}
        )
    assert response.status == 200


async def test_the_content_type_is_that_of_the_picture(
    v2_client: Client, web: FakeWeb, pictures: Path
) -> None:
    """Not what the server says, or the name of the file."""
    icon = io.BytesIO()
    Image.new("RGB", (16, 16)).save(icon, "ICO")
    pixmap = io.BytesIO()
    Image.new("RGB", (16, 16)).save(pixmap, "PPM")
    (pictures / "really_a.jpg").write_bytes(png())
    (pictures / "broken.gif").write_bytes(b"no picture")
    for name, type_, data in (
        ("untyped", "image/png", png()),
        ("icon", "image/x-icon", icon.getvalue()),
        ("pixmap", "image/x-portable-anymap", pixmap.getvalue()),
    ):
        url = f"https://images.example.com/{name}"
        web.images[url] = data
        web.content_types[url] = "text/html"
        await download(v2_client, url)
        response = await v2_client.get(f"{V}/images/content", params={"src": url})
        assert (response.status, response.content_type) == (200, type_)
        [listed_as] = [p for p in (await cached(v2_client)).pictures if p.url == url]
        assert listed_as.content_type == type_
    for src, type_ in (("really_a.jpg", "image/png"), ("broken.gif", "image/gif")):
        response = await v2_client.get(f"{V}/images/content", params={"src": src})
        assert (response.status, response.content_type) == (200, type_)


@pytest.mark.parametrize("path", MADE_OF_A_PICTURE)
async def test_a_scheme_may_be_in_capitals(
    v2_client: Client, web: FakeWeb, path: str
) -> None:
    await download(v2_client)
    for src in (WEB.replace("https", "HTTPS"), WEB, "Builtin://pixelart/dj_bird.gif"):
        response = await v2_client.get(V + path, params={"src": src})
        assert response.status == 200, await response.text()
    assert web.fetched == [WEB]


@pytest.mark.parametrize("path", MADE_OF_A_PICTURE)
async def test_a_src_that_names_no_picture(
    v2_client: Client, pictures: Path, path: str, caplog: pytest.LogCaptureFixture
) -> None:
    (pictures / "notes.txt").write_text("not for clients")
    for src in ("ghost.png", "builtin://ghost.png"):
        await expect_problem(v2_client, path, 404, "not-found", src=src)
    for src in (
        "../config.json",
        "icons/../ghost.png",
        "builtin://gifs/../skull.gif",
        "/etc/passwd",
        "file:///etc/passwd",
        "notes.txt",
    ):
        await expect_problem(v2_client, path, 422, "validation", src=src)
    detail = await expect_problem(v2_client, path, 404, "not-found", src=GONE)
    assert detail == "LedFx has no copy of 'https://images.example.com/gone.png'"
    assert "5ec2e7" not in caplog.text


@pytest.mark.parametrize("path", MADE_OF_A_PICTURE)
async def test_looking_at_a_picture_from_the_web_downloads_nothing(
    v2_client: Client, web: FakeWeb, path: str
) -> None:
    await expect_problem(v2_client, path, 404, "not-found", src=WEB)
    assert web.fetched == []
    await download(v2_client)
    assert (await v2_client.get(V + path, params={"src": WEB})).status == 200
    await v2_client.delete(f"{V}/image-cache", params={"url": WEB})
    await expect_problem(v2_client, path, 404, "not-found", src=WEB)
    assert web.fetched == [WEB]


async def refused_download(client: Client, status: int, type_: str, url: str) -> str:
    """The detail of the refusal."""
    response = await client.post(f"{V}/image-cache/refresh", json={"url": url})
    problem = await response.json()
    assert (response.status, problem["type"]) == (status, PROBLEM_PREFIX + type_)
    return problem["detail"]


async def test_a_picture_that_is_gone_from_the_web(
    v2_client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    detail = await refused_download(v2_client, 503, "unavailable", GONE)
    assert detail == "LedFx can't reach https://images.example.com/gone.png"
    assert "5ec2e7" not in caplog.text


async def test_a_blocked_address_is_not_opened(
    v2_client: Client, web: FakeWeb, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse = MagicMock(return_value=(False, "10.0.0.1 is private"))
    monkeypatch.setattr("ledfx.utils.validate_url_safety", refuse)
    detail = await refused_download(v2_client, 422, "validation", WEB)
    assert "10.0.0.1" not in detail
    assert web.fetched == []


@pytest.mark.parametrize("path", MADE_OF_A_PICTURE[1:])
@pytest.mark.parametrize("content", [b"no picture", png()[:60]])
async def test_a_broken_picture_is_refused(
    v2_client: Client, pictures: Path, path: str, content: bytes
) -> None:
    (pictures / "broken.png").write_bytes(content)
    detail = await expect_problem(v2_client, path, 422, "validation", src="broken.png")
    assert detail == "LedFx can't read this picture: broken.png"


@pytest.mark.parametrize("path", MADE_OF_A_PICTURE)
async def test_a_picture_deleted_since_it_was_found_is_404(
    v2_client: Client, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def find_then_delete(config_dir: str, src: str) -> str:
        found = ledfx.assets.find_asset(config_dir, src)
        Path(found).unlink()
        return found

    monkeypatch.setattr("ledfx.images.find_picture", find_then_delete)
    await expect_problem(v2_client, path, 404, "not-found", src="icons/led.png")


@pytest.mark.parametrize(
    ("size", "stated"),
    [(10 * 1024**2 + 1, None), (10 * 1024**2 + 1, 100), (100, 10 * 1024**2 + 1)],
)
async def test_a_picture_from_the_web_over_10_mb_is_refused(
    v2_client: Client, web: FakeWeb, size: int, stated: int | None
) -> None:
    """Also when the server states no length, or a wrong one."""
    web.images[WEB], web.stated_lengths[WEB] = bytes(size), stated
    detail = await refused_download(v2_client, 422, "validation", WEB)
    assert detail == f"The picture is larger than 10 MB: {WEB}"


async def test_a_download_ends_when_its_client_gives_up(
    v2_client: Client, web: FakeWeb
) -> None:
    """Or the thread would go on for the 30 seconds of the other downloads."""
    await download(v2_client)
    assert web.time_limits == [ledfx.images.TIME_LIMIT_S]


async def test_a_slow_server_is_not_waited_for(
    v2_client: Client, web: FakeWeb, monkeypatch: pytest.MonkeyPatch
) -> None:
    end = threading.Event()
    fetch = web.urlopen

    def fetch_slowly(*args: object, **kwargs: object) -> object:
        end.wait(5)
        return fetch(*args, **kwargs)  # pyrefly: ignore[bad-argument-type]

    monkeypatch.setattr("ledfx.utils.safe_urlopen_within", fetch_slowly)
    monkeypatch.setattr("ledfx.images.TIME_LIMIT_S", 0.2)
    detail = await refused_download(v2_client, 503, "unavailable", WEB)
    end.set()
    assert detail == f"{WEB} took longer than 0.2 seconds"


@pytest.mark.parametrize("path", ["/assets", "/image-cache", *MADE_OF_A_PICTURE])
async def test_files_are_read_off_the_loop(
    v2_client: Client, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: set[int] = set()
    open_file, open_picture = builtins.open, Image.open

    def note(work: Callable[_P, _R]) -> Callable[_P, _R]:
        def noted(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            threads.add(threading.get_ident())
            return work(*args, **kwargs)

        return noted

    query = {} if path in ("/assets", "/image-cache") else {"src": "icons/led.png"}
    with monkeypatch.context() as patched:
        patched.setattr(builtins, "open", note(open_file))
        patched.setattr(Image, "open", note(open_picture))
        response = await v2_client.get(V + path, params=query)
    assert response.status == 200
    assert threading.get_ident() not in threads
    if query:
        assert threads


# --- the cache -----------------------------------------------------------------


async def cached(client: Client) -> ImageCacheState:
    response = await client.get(f"{V}/image-cache")
    assert response.status == 200, await response.text()
    return ImageCacheState.model_validate_json(await response.read())


async def test_the_cache_lists_pictures_from_the_web(v2_client: Client) -> None:
    assert (await cached(v2_client)).pictures == []
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    await picture_of(v2_client, "/images/thumbnail", src="icons/led.png")

    state = await cached(v2_client)
    [picture] = state.pictures
    assert picture == CachedPicture(
        url=WEB,
        cached_at=picture.cached_at,
        last_used_at=picture.last_used_at,
        use_count=picture.use_count,
        size_bytes=len(png("blue")),
        content_type="image/png",
        width=32,
        height=32,
        format="PNG",
        frame_count=1,
        animated=False,
    )
    assert state.count == 3  # with the thumbnails


async def test_a_picture_or_everything_can_be_dropped(v2_client: Client) -> None:
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    await picture_of(v2_client, "/images/thumbnail", src="icons/led.png")

    for _ in range(2):  # the second time it isn't there
        response = await v2_client.delete(f"{V}/image-cache", params={"url": WEB})
        assert response.status == 204
    assert (await cached(v2_client)).count == 1

    assert (await v2_client.delete(f"{V}/image-cache")).status == 204
    assert (await cached(v2_client)).count == 0


async def test_a_refresh_shows_the_new_picture_everywhere(
    v2_client: Client, web: FakeWeb
) -> None:
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    web.images[WEB] = png("lime", 40, 20)

    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})

    assert response.status == 200, await response.text()
    refreshed = CachedPicture.model_validate_json(await response.read())
    assert (refreshed.url, refreshed.width) == (WEB, 40)
    thumbnail = await picture_of(v2_client, "/images/thumbnail", src=WEB)
    assert (thumbnail.size, thumbnail.getpixel((0, 0))) == ((128, 64), (0, 255, 0))
    assert len(web.fetched) == 2


async def test_a_refresh_drops_a_thumbnail_that_is_made_meanwhile(
    v2_client: Client, web: FakeWeb
) -> None:
    """One of the old picture, which is stored under this lock."""
    await download(v2_client)
    with ledfx.assets.asset_files_lock:
        refresh = asyncio.create_task(
            v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})
        )
        async with asyncio.timeout(5):
            while len(web.fetched) < 2:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)  # time to drop them too early
        cache = get_image_cache()
        assert cache is not None
        cache.put(WEB, png("blue"), "image/png", params={"size": 128})
    assert (await refresh).status == 200
    assert (await cached(v2_client)).count == 1


async def test_a_failed_refresh_keeps_the_picture(
    v2_client: Client, web: FakeWeb
) -> None:
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    before = (await cached(v2_client)).count
    del web.images[WEB]
    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})
    assert response.status == 503
    assert (await cached(v2_client)).count == before


async def test_a_refresh_that_the_cache_cannot_store_keeps_the_picture(
    v2_client: Client, web: FakeWeb, monkeypatch: pytest.MonkeyPatch
) -> None:
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    web.images[WEB] = png("lime")

    def cannot_store(*_args: object, **_kwargs: object) -> bool:
        """What ImageCache.put does when it can't write: it logs, and says so."""
        return False

    monkeypatch.setattr(ImageCache, "put", cannot_store)
    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})
    assert response.status == 503, await response.text()
    thumbnail = await picture_of(v2_client, "/images/thumbnail", src=WEB)
    assert thumbnail.getpixel((0, 0)) == (0, 0, 255)


@pytest.mark.usefixtures("v2_ledfx")  # makes the cache
async def test_a_picture_that_is_not_stored_is_told_without_its_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://me:secret@pictures.test/a.png"
    monkeypatch.setattr(ledfx.images, "image_from_url", MagicMock())
    with pytest.raises(NotReady) as refused:
        ledfx.images.find_or_download_picture("", url)
    assert refused.value.message == Message(
        "picture_not_stored",
        "LedFx could not store {address}",
        address="https://pictures.test/a.png",
    )


async def test_a_refresh_of_a_picture_over_the_caches_limit_says_so(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cache stores it, and drops it at once."""
    monkeypatch.setattr(ledfx.images.image_cache(), "max_size_bytes", 0)
    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})
    assert response.status == 503, await response.text()
    assert "could not store" in (await response.json())["detail"]


async def test_a_refresh_works_where_the_clock_stands_still(
    v2_client: Client, web: FakeWeb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows before Python 3.13 the clock moves in steps of 15.6 ms, so
    the new picture can have the time of the old one."""
    stopped = datetime(2026, 1, 1, tzinfo=UTC)

    class StoppedClock(datetime):
        @classmethod
        @override
        def now(cls, tz: tzinfo | None = None) -> "StoppedClock":
            return cls.fromtimestamp(stopped.timestamp(), tz)

    monkeypatch.setattr("ledfx.libraries.cache.datetime", StoppedClock)
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    web.images[WEB] = png("lime")

    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})

    assert response.status == 200, await response.text()
    thumbnail = await picture_of(v2_client, "/images/thumbnail", src=WEB)
    assert thumbnail.getpixel((0, 0)) == (0, 255, 0)


async def test_the_url_of_a_refresh_may_be_in_capitals(v2_client: Client) -> None:
    url = WEB.replace("https", "HTTPS")
    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": url})
    assert response.status == 200, await response.text()
    assert (await response.json())["url"] == WEB


async def test_a_refresh_that_breaks_off_keeps_the_picture(
    v2_client: Client, web: FakeWeb
) -> None:
    await download(v2_client)
    await picture_of(v2_client, "/images/thumbnail", src=WEB)
    whole = png("lime")
    web.images[WEB], web.stated_lengths[WEB] = whole[:-20], len(whole)
    response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": WEB})
    assert response.status == 503, await response.text()
    thumbnail = await picture_of(v2_client, "/images/thumbnail", src=WEB)
    assert thumbnail.getpixel((0, 0)) == (0, 0, 255)


async def test_a_refresh_takes_only_urls(v2_client: Client) -> None:
    for url in ("icons/led.png", "builtin://a.gif", "file:///a.png"):
        response = await v2_client.post(f"{V}/image-cache/refresh", json={"url": url})
        assert response.status == 422


async def test_without_a_cache_the_users_pictures_still_show(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.utils._image_cache", None)
    assert get_image_cache() is None
    for path in MADE_OF_A_PICTURE:
        response = await v2_client.get(V + path, params={"src": "icons/led.png"})
        assert response.status == 200, path
        detail = await expect_problem(v2_client, path, 503, "unavailable", src=WEB)
        assert detail == "LedFx can't use its copies of pictures from the web now."
    await expect_problem(v2_client, "/image-cache", 503, "unavailable")


async def test_a_delete_does_not_wait_long_for_a_list_of_v1(
    v2_client: Client,
    v2_ledfx: MagicMock,
    pictures: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.images.TIME_LIMIT_S", 0.1)
    async with v2_ledfx.asset_work.metadata:
        started = time.monotonic()
        response = await v2_client.delete(
            f"{V}/assets", params={"path": "icons/led.png"}
        )
    assert response.status == 503
    assert time.monotonic() - started < 5
    assert (pictures / "icons" / "led.png").exists()
