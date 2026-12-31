"""The asset, thumbnail and image cache routes read, decode and write pictures
off the event loop: a folder of new pictures takes seconds, and the API,
scenes and MQTT would stand still for them."""

import asyncio
import contextlib
import io
import logging
import os
import tempfile
import threading
import time
import urllib.error
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NoReturn
from unittest.mock import MagicMock

import psutil
import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, UnidentifiedImageError

import ledfx.assets
import ledfx.images
from ledfx.api import RestEndpoint
from ledfx.api.assets import AssetsEndpoint
from ledfx.api.assets_download import AssetsDownloadEndpoint
from ledfx.api.assets_fixed import AssetsFixedEndpoint
from ledfx.api.assets_thumbnail import AssetsThumbnailEndpoint
from ledfx.api.cache_images import CacheImagesEndpoint
from ledfx.api.cache_images_refresh import CacheRefreshEndpoint
from ledfx.api.get_gif_frames import GetGifFramesEndpoint
from ledfx.libraries.cache import ImageCache
from ledfx.utils import init_image_cache
from tests.test_utilities.blocking_calls import blocking_calls_on_the_loop
from tests.test_utilities.fake_web import FakeWeb, fake_web
from tests.test_utilities.jpegs import jpeg_with_scans
from tests.test_utilities.logged import logged

Client = TestClient[web.Request, web.Application]
ENDPOINTS: list[type[RestEndpoint]] = [
    AssetsEndpoint,
    AssetsDownloadEndpoint,
    AssetsFixedEndpoint,
    AssetsThumbnailEndpoint,
    CacheImagesEndpoint,
    CacheRefreshEndpoint,
    GetGifFramesEndpoint,
]


def png(color: str = "red", size: int = 32) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (size, size), color).save(data, "PNG")
    return data.getvalue()


def gif() -> bytes:
    data = io.BytesIO()
    first, second = (Image.new("RGB", (32, 32), color) for color in ("red", "blue"))
    first.save(data, "GIF", save_all=True, append_images=[second], duration=100)
    return data.getvalue()


@pytest.fixture
def pictures(tmp_path: Path) -> Path:
    """The user's asset folder, with a still and an animated picture."""
    folder = tmp_path / "assets"
    folder.mkdir()
    (folder / "still.png").write_bytes(png())
    (folder / "moving.gif").write_bytes(gif())
    return folder


@pytest.fixture
async def client(
    tmp_path: Path, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Client]:
    built_in = tmp_path / "built_in"
    (built_in / "gifs").mkdir(parents=True)
    (built_in / "gifs" / "skull.gif").write_bytes(gif())
    monkeypatch.setattr("ledfx.assets.BUILTIN_ASSETS_DIRECTORY", str(built_in / "gifs"))
    init_image_cache(str(tmp_path))
    ledfx_core = MagicMock(
        config_dir=str(tmp_path),
        asset_work=ledfx.assets.AssetWork(),
        loop=asyncio.get_running_loop(),
    )
    ledfx_core.assets = ledfx.assets.Assets(ledfx_core)
    app = web.Application()
    for endpoint in ENDPOINTS:
        app.router.add_route("*", endpoint.ENDPOINT_PATH, endpoint(ledfx_core).handler)
    async with TestClient(TestServer(app)) as test_client:
        yield test_client


def upload(path: str) -> FormData:
    form = FormData()
    form.add_field("file", png(), filename="picture.png", content_type="image/png")
    form.add_field("path", path)
    return form


async def test_the_asset_routes_leave_the_loop_free(client: Client) -> None:
    with blocking_calls_on_the_loop() as calls:
        uploaded = await client.post("/api/assets", data=upload("new.png"))
        listed = await client.get("/api/assets")
        built_in = await client.get("/api/assets_fixed")
        # Not new.png: LedFx closes the file a moment after the client has it all, and
        # Windows deletes no open file.
        downloaded = await client.get("/api/assets/download?path=still.png")
        deleted = await client.delete("/api/assets?path=new.png")

    assert calls == []
    assert (await uploaded.json())["status"] == "success"
    assert [asset["path"] for asset in (await listed.json())["assets"]] == [
        "moving.gif",
        "new.png",
        "still.png",
    ]
    assert [asset["path"] for asset in (await built_in.json())["assets"]] == [
        "skull.gif"
    ]
    assert await downloaded.read() == png()
    assert (await deleted.json())["status"] == "success"


async def test_a_jpeg_that_takes_too_long_gets_no_thumbnail(
    client: Client, pictures: Path
) -> None:
    (pictures / "photo.jpg").write_bytes(jpeg_with_scans(31))
    answer = await client.get("/api/assets/thumbnail?path=photo.jpg")
    body = await answer.json()
    assert answer.status == 200
    assert (body["status"], body["payload"]["type"]) == ("failed", "error")


async def test_the_thumbnail_route_leaves_the_loop_free(client: Client) -> None:
    still = "/api/assets/thumbnail?path=still.png&size=16"
    with blocking_calls_on_the_loop() as calls:
        made = await client.get(still)
        cached = await client.get(still)
        made_again = await client.get(f"{still}&force_refresh=true")
        moving = await client.get("/api/assets/thumbnail?path=moving.gif&size=16")

    assert calls == []
    thumbnail = await made.read()
    assert Image.open(io.BytesIO(thumbnail)).size == (16, 16)
    assert await cached.read() == thumbnail
    assert await made_again.read() == thumbnail
    assert moving.headers["Content-Type"] == "image/webp"
    assert getattr(Image.open(io.BytesIO(await moving.read())), "n_frames", 1) == 2


async def test_the_image_cache_routes_leave_the_loop_free(client: Client) -> None:
    async def make_thumbnail() -> None:
        await client.get("/api/assets/thumbnail?path=still.png&size=16")

    asset = "asset://still.png"
    with blocking_calls_on_the_loop() as calls:
        await make_thumbnail()
        stats = await client.get("/api/cache/images")
        variants = await client.delete(
            f"/api/cache/images?url={asset}&all_variants=true"
        )
        one = await client.delete(f"/api/cache/images?url={asset}")
        await make_thumbnail()
        refreshed = await client.post(
            "/api/cache/images/refresh", json={"url": asset, "all_variants": True}
        )
        local = await client.post("/api/cache/images/refresh", json={"url": asset})
        await make_thumbnail()
        cleared = await client.delete("/api/cache/images")

    assert calls == []
    assert (await stats.json())["total_count"] == 1
    assert await variants.json() == {"cleared_count": 1}
    assert await one.json() == {"deleted": False, "cleared_count": 0}
    assert await refreshed.json() == {"cleared_count": 1}
    assert await local.json() == {"refreshed": False}
    assert (await cleared.json())["cleared_count"] == 1


@pytest.mark.parametrize(
    ("asked_as", "replaced_as"),
    [
        ("still.png", "./still.png"),
        ("./still.png", "still.png"),
        ("icons/../still.png", "./still.png"),
    ],
)
async def test_a_thumbnail_shows_the_replaced_picture_however_it_is_spelt(
    client: Client, tmp_path: Path, asked_as: str, replaced_as: str
) -> None:
    thumbnail = f"/api/assets/thumbnail?path={asked_as}&size=16"
    await client.get(thumbnail)
    ledfx.assets.save_asset(
        str(tmp_path), replaced_as, png("blue"), allow_overwrite=True
    )

    shown = Image.open(io.BytesIO(await (await client.get(thumbnail)).read()))

    assert shown.getpixel((0, 0)) == (0, 0, 255)


def test_a_built_in_picture_has_one_thumbnail_key_however_it_is_spelt() -> None:
    assert (
        ledfx.assets.thumbnail_key("builtin://./gifs/../gifs/x.gif")
        == ledfx.assets.thumbnail_key("builtin://gifs/x.gif")
        == "asset://builtin://gifs/x.gif"
    )


async def test_a_deleted_picture_has_no_thumbnail(client: Client) -> None:
    thumbnail = "/api/assets/thumbnail?path=still.png&size=16"
    await client.get(thumbnail)
    deleted = await client.delete("/api/assets?path=still.png")
    assert deleted.status == 200

    response = await client.get(thumbnail)

    assert response.headers["Content-Type"].startswith("application/json")


async def test_an_upload_during_a_thumbnail_is_what_the_next_one_shows(
    client: Client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The upload drops the picture's cached thumbnails. One still being made
    of the old picture is not cached, not even for a moment."""
    make = ledfx.images._make_thumbnail

    def upload_meanwhile(
        picture: io.BytesIO, options: ledfx.images.ThumbnailOptions
    ) -> ledfx.images.PictureFile:
        ledfx.assets.save_asset(
            str(tmp_path), "still.png", png("blue"), allow_overwrite=True
        )
        return make(picture, options)

    stored = MagicMock()
    with monkeypatch.context() as during_an_upload:
        during_an_upload.setattr(ledfx.images, "_make_thumbnail", upload_meanwhile)
        during_an_upload.setattr(ImageCache, "put", stored)
        await client.get("/api/assets/thumbnail?path=still.png&size=16")
    stored.assert_not_called()

    thumbnail = await client.get("/api/assets/thumbnail?path=still.png&size=16")

    shown = Image.open(io.BytesIO(await thumbnail.read()))
    assert shown.getpixel((0, 0)) == (0, 0, 255)


async def test_two_lists_at_once_extract_each_picture_once(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Extracting a picture's gradients is what takes the time. The second
    list waits for the first one's metadata cache."""
    extract = MagicMock(wraps=ledfx.assets.extract_gradient_metadata)
    monkeypatch.setattr("ledfx.assets.extract_gradient_metadata", extract)
    load = ledfx.assets._load_asset_metadata_cache
    both_loaded = threading.Barrier(2)

    def load_and_wait_for_the_other(assets_dir: str) -> dict[str, object]:
        cache = load(assets_dir)
        # Two lists that don't take turns both go on with the empty cache.
        with contextlib.suppress(threading.BrokenBarrierError):
            both_loaded.wait(timeout=0.3)
        return cache

    monkeypatch.setattr(
        "ledfx.assets._load_asset_metadata_cache", load_and_wait_for_the_other
    )

    first, second = await asyncio.gather(
        client.get("/api/assets"), client.get("/api/assets")
    )

    assert await first.json() == await second.json()
    assert extract.call_count == 2, "each of the two pictures once"


@pytest.mark.parametrize("path", ["thumbnail?path=still.png&size=16", ""])
async def test_a_picture_is_not_held_open_while_it_is_worked_on(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Windows refuses to replace or delete a file that is open, so an upload
    would fail while a thumbnail or a gradient is made of the old picture."""
    open_pictures: list[str] = []

    def note_open_pictures(*args: object, **kwargs: object) -> None:
        open_pictures.extend(
            opened.path
            for opened in psutil.Process().open_files()
            if opened.path.startswith(str(pictures))
        )
        raise ValueError("no need to go on")

    monkeypatch.setattr(ledfx.images, "_shrink", note_open_pictures)
    monkeypatch.setattr(
        "ledfx.utilities.gradient_extraction._extract_gradient_metadata_from_image",
        note_open_pictures,
    )

    await client.get(f"/api/assets/{path}" if path else "/api/assets")

    assert open_pictures == []


async def test_a_gif_is_not_held_open_while_its_frames_are_made(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As above, for the frames of POST /api/get_gif_frames."""
    open_pictures: list[str] = []
    encoded: list[Image.Image] = []

    def note_open_pictures(picture: Image.Image) -> NoReturn:
        encoded.append(picture)
        with picture:
            open_pictures.extend(
                opened.path
                for opened in psutil.Process().open_files()
                if opened.path.startswith(str(pictures))
            )
        raise ValueError("no need to go on")

    monkeypatch.setattr("ledfx.api.get_gif_frames._base64_frames", note_open_pictures)

    with contextlib.suppress(Exception):
        await client.post("/api/get_gif_frames", json={"path_url": "moving.gif"})

    assert len(encoded) == 1
    assert open_pictures == []


async def test_an_upload_keeps_its_folder_while_the_last_picture_there_goes(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delete removes the folder it empties. It waits for an upload that is
    about to write there."""
    (pictures / "icons").mkdir()
    (pictures / "icons" / "old.png").write_bytes(png())
    writing, delete_is_done = threading.Event(), threading.Event()
    make_temp_file = tempfile.mkstemp

    def give_the_delete_time(suffix: str, dir: str, prefix: str) -> tuple[int, str]:
        writing.set()
        delete_is_done.wait(timeout=0.5)
        return make_temp_file(suffix=suffix, dir=dir, prefix=prefix)

    monkeypatch.setattr("ledfx.assets.tempfile.mkstemp", give_the_delete_time)

    uploading = asyncio.create_task(
        client.post("/api/assets", data=upload("icons/new.png"))
    )
    assert await asyncio.to_thread(writing.wait, 5)
    deleted = await client.delete("/api/assets?path=icons/old.png")
    delete_is_done.set()

    assert (await deleted.json())["status"] == "success"
    assert (await (await uploading).json())["status"] == "success"
    assert (pictures / "icons" / "new.png").exists()


async def test_lists_that_wait_leave_the_executor_to_others(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Config writes and device lookups use the same threads, and a list of new
    pictures takes seconds."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=2))
    extracting, let_the_first_end = threading.Event(), threading.Event()

    def extract_slowly(picture: io.BytesIO) -> dict[str, object]:
        extracting.set()
        let_the_first_end.wait(timeout=5)
        return {}

    monkeypatch.setattr("ledfx.assets.extract_gradient_metadata", extract_slowly)
    lists = [
        asyncio.create_task(client.get(f"/api/{path}"))
        for path in ("assets", "assets", "assets", "assets_fixed")
    ]
    lists.append(asyncio.create_task(client.delete("/api/assets?path=still.png")))
    async with asyncio.timeout(5):
        while not extracting.is_set():
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)  # the others arrive, and wait for their turn
    try:
        async with asyncio.timeout(2):
            await asyncio.to_thread(threading.get_ident)
    finally:
        let_the_first_end.set()
        answers = await asyncio.gather(*lists)
    assert [answer.status for answer in answers] == [200] * 5


@pytest.mark.parametrize(
    ("route", "src_name"),
    [
        ("assets/download", "path"),
        ("assets/thumbnail", "path"),
        ("get_gif_frames", "path_url"),
    ],
)
async def test_a_download_that_hangs_holds_up_no_other_picture(
    client: Client, monkeypatch: pytest.MonkeyPatch, route: str, src_name: str
) -> None:
    waiting: list[threading.Thread] = []
    server_gives_up = threading.Event()

    def hang(*request: object, **options: object) -> NoReturn:
        waiting.append(threading.current_thread())
        server_gives_up.wait(timeout=10)
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(FakeWeb, "urlopen", hang)
    fake_web(monkeypatch, {})
    downloads = [
        asyncio.create_task(
            client.post(
                f"/api/{route}",
                json={src_name: f"https://images.example.com/{i}.gif"},
            )
        )
        for i in range(ledfx.assets.AssetWork.THREADS)
    ]
    try:
        async with asyncio.timeout(5):
            while len(waiting) < len(downloads):
                await asyncio.sleep(0.01)
        async with asyncio.timeout(5):
            listed = await client.get("/api/assets")
            small = await client.get("/api/assets/thumbnail?path=still.png&size=16")
    finally:
        server_gives_up.set()
        await asyncio.gather(*downloads)
    assert (listed.status, small.status) == (200, 200)
    assert small.headers["Content-Type"] == "image/png"


async def test_at_most_two_thumbnails_are_made_at_once(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A decoded picture can take 100 MB."""
    make = ledfx.images._make_thumbnail
    lock = threading.Lock()
    running: list[int] = [0]
    most: list[int] = []
    two_at_work = threading.Barrier(2)

    def make_and_count(
        picture: io.BytesIO, options: ledfx.images.ThumbnailOptions
    ) -> ledfx.images.PictureFile:
        with lock:
            running[0] += 1
            most.append(running[0])
        with contextlib.suppress(threading.BrokenBarrierError):
            two_at_work.wait(timeout=5)
        time.sleep(0.05)  # time for a third, if it may
        try:
            return make(picture, options)
        finally:
            with lock:
                running[0] -= 1

    monkeypatch.setattr(ledfx.images, "_make_thumbnail", make_and_count)

    await asyncio.gather(
        *(
            client.get(f"/api/assets/thumbnail?path=still.png&size={size}")
            for size in range(16, 24)
        )
    )

    assert max(most) == 2


@pytest.mark.parametrize("ask", ["thumbnail", "delete"])
async def test_a_picture_deleted_meanwhile_is_not_found(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch, ask: str
) -> None:
    """It was there when the request began. Only its own name is told, not
    where LedFx keeps it."""
    path_exists = ledfx.assets.os.path.isfile

    def exists_then_goes(path: str) -> bool:
        exists = path_exists(path)
        (pictures / "still.png").unlink(missing_ok=True)
        return exists

    monkeypatch.setattr("ledfx.assets.os.path.isfile", exists_then_goes)

    if ask == "thumbnail":
        answer = await client.get("/api/assets/thumbnail?path=still.png&size=16")
    else:
        answer = await client.delete("/api/assets?path=still.png")

    assert answer.status == 200
    body = await answer.json()
    assert body["status"] == "failed"
    assert "still.png" in body["payload"]["reason"]
    assert str(pictures) not in body["payload"]["reason"]


async def test_an_upload_makes_its_folder_again(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delete removed the folder it emptied while the upload was checked."""
    check = ledfx.assets.validate_asset_content

    def check_while_the_folder_goes(
        data: bytes, path: str
    ) -> tuple[bool, str | None, Image.Image | None]:
        (pictures / "icons").rmdir()
        return check(data, path)

    monkeypatch.setattr(
        "ledfx.assets.validate_asset_content", check_while_the_folder_goes
    )

    answer = await client.post("/api/assets", data=upload("icons/new.png"))

    assert (await answer.json())["status"] == "success"
    assert (pictures / "icons" / "new.png").exists()


async def test_an_upload_makes_a_folder_in_one_that_a_delete_empties(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (pictures / "icons").mkdir()
    (pictures / "icons" / "old.png").write_bytes(png())
    delete = threading.Thread(
        target=ledfx.assets.delete_asset, args=(str(pictures.parent), "icons/old.png")
    )
    mkdir = os.mkdir

    def delete_then_mkdir(path: str, mode: int = 0o777) -> None:
        if Path(path).name == "new" and delete.ident is None:
            delete.start()
            delete.join(timeout=0.3)
        mkdir(path, mode)

    monkeypatch.setattr(os, "mkdir", delete_then_mkdir)

    answer = await client.post("/api/assets", data=upload("icons/new/a.png"))
    delete.join(timeout=5)

    assert (await answer.json())["status"] == "success"
    assert (pictures / "icons" / "new" / "a.png").exists()


async def test_a_delete_during_a_list_leaves_no_metadata(
    tmp_path: Path, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The list saves what it knows at its end, the deleted picture too. The
    delete waits for that before it forgets the picture."""
    (pictures / "moving.gif").unlink()  # the list may read either one first
    deletes: list[threading.Thread] = []

    def delete_meanwhile(picture: io.BytesIO) -> dict[str, object]:
        if not deletes:
            delete = threading.Thread(
                target=ledfx.assets.delete_asset, args=(str(tmp_path), "still.png")
            )
            deletes.append(delete)
            delete.start()
            while (pictures / "still.png").exists():
                time.sleep(0.01)
            delete.join(timeout=0.3)
        return {}

    monkeypatch.setattr("ledfx.assets.extract_gradient_metadata", delete_meanwhile)
    await asyncio.to_thread(ledfx.assets.list_assets, str(tmp_path))
    deletes[0].join(timeout=5)

    metadata = ledfx.assets._load_asset_metadata_cache(str(pictures))
    assert "still.png" not in metadata


class LockThatOthersGetNext:
    """A lock that whoever waits for it gets before its last holder can."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def __enter__(self) -> None:
        self._lock.acquire()

    def __exit__(self, *_exception: object) -> None:
        self._lock.release()
        time.sleep(0.1)


async def test_an_entry_of_a_list_describes_one_picture(
    client: Client, pictures: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upload waits to replace the picture while its size is read, and gets
    its turn as soon as it can."""
    monkeypatch.setattr("ledfx.assets.asset_files_lock", LockThatOthersGetNext())
    (pictures / "moving.gif").unlink()
    read_size = ledfx.assets.get_image_metadata

    def replace() -> None:  # as save_asset does
        with ledfx.assets.asset_files_lock:
            (pictures / "still.png").write_bytes(png(size=64))

    replacing = threading.Thread(target=replace)

    def read_size_then_replace(
        path: str,
    ) -> tuple[int, int, str | None, int, bool]:
        size = read_size(path)
        replacing.start()
        replacing.join(timeout=0.3)
        return size

    monkeypatch.setattr("ledfx.assets.get_image_metadata", read_size_then_replace)

    answer = await client.get("/api/assets")
    replacing.join(timeout=5)

    (entry,) = (await answer.json())["assets"]
    assert entry["gradients"]["metadata"]["image_size"] == [entry["width"]] * 2


def test_a_picture_is_not_replaced_while_it_is_read(pictures: Path) -> None:
    """Windows refuses to replace a file that is open."""
    config_dir = str(pictures.parent)
    new = png(size=64)
    staged = ledfx.assets.stage_asset(
        config_dir, "still.png", new, allow_overwrite=True
    )
    before = (pictures / "still.png").read_bytes()
    publishing = threading.Thread(target=staged.publish)

    with ledfx.assets.asset_files_lock:  # as whoever reads it does
        publishing.start()
        publishing.join(timeout=0.3)
        while_read = (pictures / "still.png").read_bytes()
    publishing.join(timeout=5)

    assert while_read == before
    assert (pictures / "still.png").read_bytes() == new


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_an_asset_that_cannot_be_saved_leaves_no_private_file(
    pictures: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def no_space(*_args: object) -> None:
        raise OSError("No space left on device")

    before = sorted(pictures.iterdir())
    monkeypatch.setattr(ledfx.assets.os, step, no_space)

    saved, path, error = ledfx.assets.save_asset(
        str(pictures.parent), "new.png", png("blue")
    )

    assert (saved, path) == (False, None)
    assert "No space left" in str(error)
    assert sorted(pictures.iterdir()) == before


async def test_the_thumbnail_of_a_file_that_is_no_picture_names_the_file(
    client: Client, pictures: Path
) -> None:
    (pictures / "notes.png").write_text("not a picture")

    answer = await client.get("/api/assets/thumbnail?path=notes.png&size=16")

    assert answer.status == 500
    reason = (await answer.json())["payload"]["reason"]
    assert "notes.png" in reason and str(pictures) not in reason


async def test_a_picture_that_cannot_be_read_is_listed_all_the_same(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ledfx.assets._read_file", MagicMock(side_effect=PermissionError("no"))
    )

    answer = await client.get("/api/assets")

    entries = (await answer.json())["assets"]
    assert [entry["path"] for entry in entries] == ["moving.gif", "still.png"]
    for entry in entries:
        assert entry["gradients"]["metadata"]["extracted_color_count"] == 0


async def test_a_replaced_picture_is_listed_with_its_own_colors(
    client: Client, pictures: Path
) -> None:
    (pictures / "moving.gif").unlink()
    still = pictures / "still.png"

    async def listed_colors() -> str:
        (entry,) = (await (await client.get("/api/assets")).json())["assets"]
        return entry["gradients"]["led_safe"]["gradient"]

    red = await listed_colors()
    still.write_bytes(png("blue"))
    os.utime(still, (1, 1))  # another time than the red one, whatever the clock

    assert await listed_colors() != red


@pytest.mark.parametrize(
    "error", [UnidentifiedImageError("no picture"), OSError("truncated")]
)
async def test_the_thumbnail_route_logs_no_token(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    caplog.set_level(logging.DEBUG, logger="ledfx")
    url = "https://images.example.com/a.png?token=5ec2e7"
    fake_web(monkeypatch, {url: png()})
    thumbnail = {"path": url, "size": "32"}
    for _ in range(2):  # made, then from the cache
        assert (await client.get("/api/assets/thumbnail", params=thumbnail)).ok
    monkeypatch.setattr(ledfx.images, "_make_thumbnail", MagicMock(side_effect=error))

    answer = await client.get(
        "/api/assets/thumbnail", params=thumbnail | {"size": "64"}
    )

    assert answer.status == 500
    [from_the_cache] = logged(caplog, "ledfx.images", logging.DEBUG)
    [failed] = logged(caplog, "ledfx.api.assets_thumbnail")
    for line in (from_the_cache, failed):
        assert "a.png" in line.getMessage()
    assert "5ec2e7" not in caplog.text
