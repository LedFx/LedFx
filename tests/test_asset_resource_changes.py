"""The asset library says which image changed."""

import io
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from ledfx.assets import Assets, AssetWork, list_assets
from ledfx.events import Event
from tests.test_utilities.blocking_calls import blocking_calls_on_the_loop
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.resource_changes import resource_changes


@pytest.fixture
def ledfx(tmp_path: Path) -> MagicMock:
    ledfx = fake_ledfx()
    ledfx.config_dir = str(tmp_path)
    ledfx.asset_work = AssetWork()
    return ledfx


@pytest.fixture
def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize(
    "path", ["icons/a.png", "./icons//a.png", "icons\\a.png", " icons/a.png\n"]
)
async def test_an_image_saved_or_replaced_changed(
    ledfx: MagicMock, png: bytes, path: str
) -> None:
    """Under the path the list gives it, however it was written."""
    assets = Assets(ledfx)
    for _ in range(2):
        assert (await assets.save(path, png))[0]
    [listed] = list_assets(ledfx.config_dir)
    assert resource_changes(ledfx) == [("asset", listed["path"], "changed")] * 2


async def test_a_deleted_image_is_removed(ledfx: MagicMock, png: bytes) -> None:
    assets = Assets(ledfx)
    await assets.save("icons/a.png", png)
    ledfx.events.fire_event.reset_mock()
    assert (await assets.delete("icons/a.png"))[0]
    assert resource_changes(ledfx) == [("asset", "icons/a.png", "removed")]


async def test_a_refused_change_says_nothing(ledfx: MagicMock, png: bytes) -> None:
    assets = Assets(ledfx)
    assert not (await assets.save("a.png", b"no image"))[0]
    assert not (await assets.save("../a.png", png))[0]
    assert not (await assets.delete("ghost.png"))[0]
    assert resource_changes(ledfx) == []


async def test_the_work_is_done_off_the_loop_and_told_on_it(
    ledfx: MagicMock, png: bytes
) -> None:
    threads: list[threading.Thread] = []

    def fire_event(event: Event) -> None:
        threads.append(threading.current_thread())

    ledfx.events.fire_event = fire_event
    assets = Assets(ledfx)
    with blocking_calls_on_the_loop() as calls:
        await assets.save("a.png", png)
        await assets.delete("a.png")
    assert calls == []
    assert threads == [threading.current_thread()] * 2


async def test_an_upload_is_checked_and_turned_on_the_threads_for_pictures(
    ledfx: MagicMock, png: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Which are two, for a decoded photo can take 100 MB."""
    threads: list[str] = []

    def upright(data: bytes, _max_size: int) -> bytes:
        threads.append(threading.current_thread().name)
        return data

    monkeypatch.setattr("ledfx.assets._upright", upright)
    assets = Assets(ledfx)
    await assets.save("a.png", png)
    await assets.store("b.png", png)
    assert [name.startswith("pictures") for name in threads] == [True, True]
