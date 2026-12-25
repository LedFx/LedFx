"""The node that shows a picture: which ones it takes, how they are read and drawn."""

import asyncio
import io
import logging
import os
import re
import weakref
from collections.abc import Iterator, Sequence
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image as PilImage
from pydantic import ValidationError, create_model

from ledfx import assets
from ledfx.configuration.fields import X_PICTURE, VirtualId
from ledfx.effect_builder import pictures
from ledfx.effect_builder.description import DescriptionRefused, read_description
from ledfx.effect_builder.dials import dial_fields
from ledfx.effect_builder.drawing import PictureDrawer
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.frame import DARK, Floats, Grid, Image, Moment
from ledfx.effect_builder.node_types import PictureParams
from ledfx.effect_builder.pictures import Picture, decode_picture
from ledfx.effect_builder.version import Version, version_of
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import running_core

Json = dict[str, object]
Rgba = tuple[int, int, int, int]
RED, GREEN, BLUE = (255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)
WHITE, CLEAR = (255, 255, 255, 255), (0, 0, 0, 0)


def _file(
    *frames: PilImage.Image, kind: str = "PNG", duration: int | list[int] = 100
) -> io.BytesIO:
    data = io.BytesIO()
    if len(frames) == 1:
        frames[0].save(data, kind)
    else:
        frames[0].save(
            data,
            kind,
            save_all=True,
            append_images=frames[1:],
            duration=duration,
            loop=0,
            disposal=2,
        )
    data.seek(0)
    return data


def _of(rows: Sequence[Sequence[Rgba]]) -> PilImage.Image:
    return PilImage.fromarray(np.array(rows, np.uint8), "RGBA")


def _plain(color: Rgba, columns: int = 4, rows: int = 4) -> PilImage.Image:
    return PilImage.new("RGBA", (columns, rows), color)


def _draw(
    picture: Picture,
    grid: Grid,
    *,
    drawer: PictureDrawer | None = None,
    passed: float = 0,
    **settings: object,
) -> Image:
    return _draw_with(picture, grid, settings, drawer=drawer, passed=passed)


def _draw_with(
    picture: Picture,
    grid: Grid,
    settings: Json,
    *,
    drawer: PictureDrawer | None = None,
    passed: float = 0,
) -> Image:
    params = PictureParams.model_validate({"image": "a.png", **settings})
    silence = np.zeros(24, np.float32)
    moment = Moment(grid, passed, frozenset(), silence, {}, {}, {"a.png": picture})
    return (drawer or PictureDrawer()).draw(params, moment, {})


def _covers(image: Image, grid: Grid) -> Floats:
    covers = np.float32(1) if image.covers is None else image.covers
    return np.broadcast_to(covers, (grid.rows, grid.columns))


# ---- the pictures that are taken


@pytest.mark.parametrize(
    "src", ["", "led.png", "icons/led 2.png", "builtin://skull.gif", "\u5149.png"]
)
def test_a_picture_that_ledfx_has(src: str) -> None:
    assert PictureParams.model_validate({"image": src}).image == src


@pytest.mark.parametrize(
    "src",
    [
        "https://example.com/a.png",
        "HTTP://example.com/a.png",
        " https://example.com/a.png",
        "builtin://https://example.com/a.png",
    ],
)
def test_one_from_the_web_has_to_be_uploaded_first(src: str) -> None:
    with pytest.raises(ValidationError) as refused:
        PictureParams.model_validate({"image": src})
    [error] = refused.value.errors()
    assert error["loc"] == ("image",)
    assert error["type"] == "picture_from_the_web"
    assert "Upload it first" in error["msg"]


@pytest.mark.parametrize(
    "src",
    [
        "file:///etc/a.png",
        "data:image/png;base64,AAAA",
        "/etc/a.png",
        "\\\\host\\a.png",
        "C:\\a.png",
        "../a.png",
        "icons/../../a.png",
        "builtin://../a.png",
        "a" * 2049,
        5,
        None,
    ],
)
def test_what_is_no_picture_of_ledfx_is_refused(src: object) -> None:
    with pytest.raises(ValidationError):
        PictureParams.model_validate({"image": src})


def _description(*pictures: str, dials: Sequence[Json] = ()) -> Json:
    nodes = [
        {"id": f"p{number}", "type": "picture", "params": {"image": src}}
        for number, src in enumerate(pictures)
    ]
    return {"version": 1, "nodes": nodes, "output": "p0", "dials": list(dials)}


def test_a_client_sees_in_the_schema_that_it_takes_a_picture_of_ledfx() -> None:
    """In the node and in a dial, with the mark that every such setting has."""
    dial: Json = {"id": "logo", "node": "p0", "param": "image"}
    description = read_description(_description("a.png", dials=[dial]))
    _annotation, field = dial_fields(description)["logo"]
    dials = create_model("Dials", logo=(str, field))
    for schema in (
        PictureParams.model_json_schema()["properties"]["image"],
        dials.model_json_schema()["properties"]["logo"],
    ):
        assert schema[X_PICTURE] is True
        takes = re.compile(schema["pattern"])
        for src in ("", "a.png", "icons/a b.png", "builtin://skull.gif"):
            assert takes.search(src), src
        for src in ("https://a.b/c.png", "file:///a.png", "data:image/png,", "/a.png"):
            assert not takes.search(src), src


def test_an_effect_has_four_pictures_at_most() -> None:
    read_description(_description(*["a.png"] * 4))
    with pytest.raises(DescriptionRefused) as refused:
        read_description(_description(*["a.png"] * 5))
    [problem] = refused.value.problems
    assert problem.loc == ("nodes", 4, "type")
    assert "4 pictures" in problem.message


# ---- reading them


def test_a_picture_as_it_is_read() -> None:
    picture = decode_picture(_file(_of([[RED, CLEAR], [(200, 100, 0, 128), WHITE]])))
    assert (picture.rows, picture.columns, len(picture.ends)) == (2, 2, 1)
    [pixels] = picture.sizes[0].frames
    # Dimmed by how much they cover.
    assert pixels.tolist() == [
        [[255, 0, 0, 255], [0, 0, 0, 0]],
        [[100, 50, 0, 128], [255, 255, 255, 255]],
    ]
    with pytest.raises(ValueError, match="read-only"):
        picture.sizes[0].frames[0] = 0


def test_the_color_of_what_is_see_through_leaves_no_fringe() -> None:
    green_unseen = (0, 255, 0, 0)
    picture = decode_picture(_file(_of([[RED, green_unseen]] * 2)))
    [[[half]]] = picture.sizes[1].frames.tolist()
    assert half == [128, 0, 0, 128]


@pytest.mark.parametrize("kind", ["GIF", "WEBP"])
def test_each_frame_shows_for_its_own_time(kind: str) -> None:
    frames = [_plain(color) for color in (RED, GREEN, BLUE)]
    picture = decode_picture(_file(*frames, kind=kind, duration=[200, 50, 1000]))
    np.testing.assert_allclose(picture.ends, [0.2, 0.25, 1.25])
    shown = [picture.frame_at(at) for at in (0, 0.19, 0.2, 0.249, 0.25, 1.2, 1.25)]
    assert shown == [0, 0, 1, 1, 2, 2, 2]


def test_a_frame_without_a_time_shows_as_long_as_in_a_browser() -> None:
    frames = [_plain(RED), _plain(GREEN)]
    picture = decode_picture(_file(*frames, kind="GIF", duration=[0, 10]))
    np.testing.assert_allclose(picture.ends, [0.1, 0.2])


def test_a_large_picture_is_kept_coarser_and_no_frame_is_lost() -> None:
    wide = decode_picture(_file(_plain(RED, 3000, 1000)))
    assert (wide.columns, wide.rows) == (3000, 1000)
    assert wide.sizes[0].frames.shape == (1, 170, 512, 4)

    colors = [RED, GREEN, BLUE] * 20
    long = decode_picture(_file(*[_plain(c, 500, 500) for c in colors], kind="WEBP"))
    taken = sum(size.frames.nbytes + size.on_a_strip.nbytes for size in long.sizes)
    assert 20 * 2**20 < taken < 34 * 2**20
    assert len(long.sizes[0].frames) == 60


@pytest.mark.parametrize("columns, rows", [(1, 1), (1, 9), (7, 3), (512, 1)])
def test_a_picture_of_any_shape(columns: int, rows: int) -> None:
    picture = decode_picture(_file(_plain((90, 90, 90, 255), columns, rows)))
    assert picture.sizes[-1].frames.shape == (1, 1, 1, 4)
    for size in picture.sizes:
        assert np.unique(size.frames[..., :3]).tolist() == [90]


def test_too_large_a_picture_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pictures, "validate_pil_image", MagicMock(return_value=False))
    with pytest.raises(ValueError, match="too large"):
        decode_picture(_file(_plain(RED)))


# ---- drawing them


def test_a_picture_as_large_as_the_light_is_sharp() -> None:
    random = np.random.default_rng(1)
    pixels = random.integers(0, 256, (16, 24, 4), np.uint8)
    pixels[..., 3] = 255
    picture = decode_picture(_file(PilImage.fromarray(pixels, "RGBA")))
    grid = Grid(16, 24)
    image = _draw(picture, grid)
    np.testing.assert_allclose(image.color, pixels[..., :3] / 255, atol=1e-6)
    assert _covers(image, grid).min() == pytest.approx(1)


def _box(image: Image, grid: Grid) -> tuple[int, int, int, int]:
    """The first and last row and column with a picture."""
    lit = _covers(image, grid) > 0.5
    rows, columns = np.flatnonzero(lit.any(axis=1)), np.flatnonzero(lit.any(axis=0))
    return int(rows[0]), int(rows[-1]), int(columns[0]), int(columns[-1])


@pytest.mark.parametrize(
    ("settings", "box"),
    [
        ({"fit": "whole"}, (0, 9, 10, 29)),
        ({"fit": "fill"}, (0, 9, 0, 39)),
        ({"fit": "stretch"}, (0, 9, 0, 39)),
        ({"zoom": 0.5}, (2, 6, 15, 24)),
        ({"x": 0.0}, (0, 9, 0, 9)),
        ({"x": 1.0, "zoom": 0.5}, (2, 6, 35, 39)),
        ({"y": 1.0}, (5, 9, 10, 29)),
    ],
)
def test_where_a_picture_is(settings: Json, box: tuple[int, int, int, int]) -> None:
    """One of 20 to 10 on 10 rows of 40."""
    picture = decode_picture(_file(_plain(WHITE, 20, 10)))
    grid = Grid(10, 40)
    assert _box(_draw_with(picture, grid, settings), grid) == box


def test_fill_cuts_off_what_stretch_squeezes_in() -> None:
    rows = [[RED] * 8] * 4 + [[GREEN] * 8] * 8 + [[BLUE] * 8] * 4
    picture = decode_picture(_file(_of(rows)))
    grid = Grid(8, 16)
    filled = _draw(picture, grid, fit="fill").color
    assert filled[0].argmax(axis=-1).tolist() == [1] * 16  # green alone is left
    assert filled[-1].argmax(axis=-1).tolist() == [1] * 16
    stretched = _draw(picture, grid, fit="stretch").color
    assert stretched[0].argmax(axis=-1).tolist() == [0] * 16
    assert stretched[-1].argmax(axis=-1).tolist() == [2] * 16


def test_an_enlarged_picture_is_lit_up_to_its_edge() -> None:
    picture = decode_picture(_file(_plain(WHITE, 2, 2)))
    grid = Grid(16, 16)
    np.testing.assert_allclose(_covers(_draw(picture, grid), grid), 1, atol=1e-6)


def test_a_picture_that_moves_does_not_flicker() -> None:
    """Its light stays the same, though it has thirty times the pixels."""
    lines = np.tile(np.arange(480) % 16 < 3, (480, 1)) * 255
    pixels = np.stack([lines, lines, lines, np.full_like(lines, 255)], axis=-1)
    picture = decode_picture(_file(PilImage.fromarray(pixels.astype(np.uint8), "RGBA")))
    grid = Grid(16, 64)
    light = [_light_at(picture, grid, x) for x in np.linspace(0.4, 0.6, 21)]
    assert max(light) / min(light) < 1.01


def _light_at(picture: Picture, grid: Grid, x: float) -> float:
    """The light of a picture whose middle moves, so that it's on no whole pixel."""
    params = PictureParams.model_validate({"image": "a.png", "x": {"formula": "t"}})
    silence = np.zeros(24, np.float32)
    worked_out = {id(params.x): np.float32(x)}
    moment = Moment(grid, 0, frozenset(), silence, worked_out, {}, {"a.png": picture})
    return float(PictureDrawer().draw(params, moment, {}).color.sum())


@pytest.mark.parametrize("grid", [Grid(1, 1), Grid(1, 90), Grid(7, 1), Grid(16, 33)])
@pytest.mark.parametrize("zoom", [0.1, 1.0, 3.3, 10.0])
@pytest.mark.parametrize("x", [-0.5, 0.31, 1.5])
def test_no_pixel_is_brighter_than_it_covers(grid: Grid, zoom: float, x: float) -> None:
    random = np.random.default_rng(2)
    pixels = random.integers(0, 256, (31, 45, 4), np.uint8)
    picture = decode_picture(_file(PilImage.fromarray(pixels, "RGBA")))
    image = _draw(picture, grid, zoom=zoom, x=x)
    covers = _covers(image, grid)
    assert covers.min() >= 0
    assert covers.max() <= 1 + 1e-6
    assert (image.color <= covers[..., np.newaxis] + 1e-6).all()


@pytest.mark.parametrize("zoom", [0.7, 1.7, 3.3, 9.1])
def test_white_is_never_more_than_white(zoom: float) -> None:
    picture = decode_picture(_file(_plain(WHITE, 37, 23)))
    for grid in (Grid(1, 91), Grid(61, 47)):
        assert _draw(picture, grid, zoom=zoom).color.max() <= 1


def test_what_is_see_through_shows_what_is_below() -> None:
    picture = decode_picture(_file(_of([[RED, CLEAR], [CLEAR, RED]])))
    grid = Grid(2, 2)
    np.testing.assert_allclose(_covers(_draw(picture, grid), grid), [[1, 0], [0, 1]])


def test_brightness_darkens_the_picture_and_still_covers() -> None:
    grid = Grid(4, 4)
    image = _draw(decode_picture(_file(_plain(WHITE))), grid, brightness=0.25)
    np.testing.assert_allclose(image.color, 0.25, atol=1e-6)
    np.testing.assert_allclose(_covers(image, grid), 1, atol=1e-6)


def test_a_strip_shows_the_mean_of_each_column() -> None:
    picture = decode_picture(_file(_of([[RED, CLEAR]] * 2 + [[BLUE, CLEAR]] * 2)))
    grid = Grid(1, 2)
    image = _draw(picture, grid)
    np.testing.assert_allclose(image.color, [[[0.5, 0, 0.5], [0, 0, 0]]], atol=1e-6)
    np.testing.assert_allclose(_covers(image, grid), [[1, 0]], atol=1e-6)


def _moving() -> Picture:
    """Red, green and blue, for a second each."""
    frames = [_plain(color) for color in (RED, GREEN, BLUE)]
    return decode_picture(_file(*frames, kind="GIF", duration=1000))


def _shown(picture: Picture, speed: float, steps: int) -> str:
    drawer, grid = PictureDrawer(), Grid(4, 4)
    images = [
        _draw(picture, grid, drawer=drawer, passed=0.5, speed=speed)
        for _ in range(steps)
    ]
    return "".join("rgb"[int(image.color[0, 0].argmax())] for image in images)


@pytest.mark.parametrize(
    ("speed", "shown"),
    [(1, "rggbbrrg"), (2, "gbrgbrgb"), (0, "rrrrrrrr"), (-1, "bbggrrbb")],
)
def test_a_picture_moves_at_its_speed(speed: float, shown: str) -> None:
    assert _shown(_moving(), speed, 8) == shown


def test_another_picture_starts_from_its_beginning() -> None:
    drawer, grid = PictureDrawer(), Grid(4, 4)
    moving = _moving()
    _draw(moving, grid, drawer=drawer, passed=2.5)
    params = PictureParams.model_validate({"image": "b.png"})
    silence = np.zeros(24, np.float32)
    moment = Moment(grid, 0.1, frozenset(), silence, {}, {}, {"b.png": moving})
    assert drawer.draw(params, moment, {}).color[0, 0].argmax() == 0


@pytest.mark.parametrize("found", [{}, {"a.png": None}])
def test_without_its_picture_a_node_draws_nothing(
    found: dict[str, Picture | None],
) -> None:
    params = PictureParams.model_validate({"image": "a.png"})
    silence = np.zeros(24, np.float32)
    moment = Moment(Grid(4, 4), 0.1, frozenset(), silence, {}, {}, found)
    assert PictureDrawer().draw(params, moment, {}) is DARK


# ---- on a light


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[MagicMock]:
    (tmp_path / "assets").mkdir()
    for core in running_core(monkeypatch):
        core.config_dir = str(tmp_path)
        yield core
        core.asset_work.shut_down()


@pytest.fixture
async def on_the_loop(core: MagicMock) -> MagicMock:
    core.loop = asyncio.get_running_loop()
    return core


def _upload(core: MagicMock, name: str, *frames: PilImage.Image) -> None:
    kind = "GIF" if len(frames) > 1 else "PNG"
    path = Path(core.config_dir, "assets", name)
    path.with_suffix(".new").write_bytes(_file(*frames, kind=kind).getvalue())
    path.with_suffix(".new").replace(path)


def _version(core: MagicMock, *srcs: str) -> Version:
    return version_of(read_description(_description(*srcs)), core.palette)


def _run(core: MagicMock, version: Version, light: str = "matrix") -> BuiltEffect:
    effect = BuiltEffect(core, {}, version)
    virtual: Virtual = core.virtuals.get_or_raise(VirtualId(light))
    virtual.set_effect(effect, transition=False)
    return effect


def _frame(core: MagicMock, light: str = "matrix") -> NDArray[np.floating]:
    virtual: Virtual = core.virtuals.get_or_raise(VirtualId(light))
    with virtual.lock:
        frame = virtual.assemble_frame()
    assert frame is not None
    return frame


async def _until_lit(core: MagicMock, light: str = "matrix") -> NDArray[np.floating]:
    async with asyncio.timeout(5):
        while not (frame := _frame(core, light)).any():
            await asyncio.sleep(0.005)
    return frame


async def _until_read(effect: BuiltEffect, src: str) -> None:
    async with asyncio.timeout(5):
        while src not in effect.pictures:
            await asyncio.sleep(0.005)


async def test_a_light_reads_its_picture_when_it_is_drawn(
    on_the_loop: MagicMock,
) -> None:
    core = on_the_loop
    _upload(core, "a.png", _plain(RED))
    effect = _run(core, _version(core, "a.png"))
    await asyncio.sleep(0.02)
    assert not effect.pictures  # one that is only stored reads nothing
    assert not _frame(core).any()
    lit = await _until_lit(core)
    assert lit[:, 0].max() == pytest.approx(255)
    assert effect.failure is None


async def test_a_picture_is_asked_for_once(on_the_loop: MagicMock) -> None:
    """Also while it takes many frames to read."""
    core = on_the_loop
    go_on = asyncio.Event()

    async def load(srcs: frozenset[str]) -> dict[str, Picture | None]:
        await go_on.wait()
        return dict.fromkeys(srcs)

    core.pictures = MagicMock(load=MagicMock(side_effect=load))
    effect = _run(core, _version(core, "a.png"))
    for _ in range(5):
        _frame(core)
        await asyncio.sleep(0)
    go_on.set()
    await _until_read(effect, "a.png")
    _frame(core)
    core.pictures.load.assert_called_once_with({"a.png"})


async def test_a_file_that_is_too_large_is_not_read(
    on_the_loop: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody can put one into the folder by hand."""
    core = on_the_loop
    _upload(core, "a.png", _plain(RED))
    monkeypatch.setattr(assets, "DEFAULT_MAX_ASSET_SIZE_BYTES", 20)
    assert await core.pictures.load({"a.png"}) == {"a.png": None}


async def test_a_picture_that_is_gone_is_told_once_and_the_rest_goes_on(
    on_the_loop: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    core = on_the_loop
    document: Json = {
        "version": 1,
        "nodes": [
            {"id": "a", "type": "picture", "params": {"image": "gone.png"}},
            {"id": "b", "type": "solid"},
            {"id": "c", "type": "layer", "inputs": {"image": "a", "below": "b"}},
        ],
        "output": "c",
    }
    with caplog.at_level(logging.WARNING):
        version = version_of(read_description(document), core.palette)
        effect = _run(core, version)
        _frame(core)
        await _until_read(effect, "gone.png")
        for _ in range(5):
            assert _frame(core).min() == 255
            await asyncio.sleep(0.005)
        # A turn of a dial tries again, and finds the same.
        effect.show(version)
        _frame(core)
        await _until_read(effect, "gone.png")
    told = [record for record in caplog.records if "gone.png" in record.getMessage()]
    assert len(told) == 1
    assert effect.failure is None


async def test_a_picture_that_came_shows_with_the_next_change(
    on_the_loop: MagicMock,
) -> None:
    core = on_the_loop
    effect = _run(core, _version(core, "a.png"))
    _frame(core)
    await _until_read(effect, "a.png")
    _upload(core, "a.png", _plain(RED))
    effect.show(_version(core, "a.png"))
    await _until_lit(core)


@pytest.mark.parametrize("content", [b"", b"no picture", b"GIF89a\x01\x00\x01\x00"])
async def test_a_broken_file_costs_the_light_nothing(
    on_the_loop: MagicMock, content: bytes
) -> None:
    core = on_the_loop
    Path(core.config_dir, "assets", "a.gif").write_bytes(content)
    effect = _run(core, _version(core, "a.gif"))
    _frame(core)
    await _until_read(effect, "a.gif")
    assert effect.pictures["a.gif"] is None
    assert not _frame(core).any()
    assert effect.failure is None


async def test_lights_share_a_picture_and_it_goes_with_the_last(
    on_the_loop: MagicMock,
) -> None:
    core = on_the_loop
    _upload(core, "a.png", _plain(RED))
    first, second = await asyncio.gather(
        core.pictures.load({"a.png"}), core.pictures.load({"a.png"})
    )
    assert first["a.png"] is second["a.png"]
    third = await core.pictures.load({"a.png"})
    assert third["a.png"] is first["a.png"]
    held = weakref.ref(third["a.png"])
    del first, second, third
    # The thread that read it lets go of it a moment after it has handed it over.
    async with asyncio.timeout(5):
        while held() is not None:
            await asyncio.sleep(0.005)


async def test_a_replaced_file_is_another_picture(on_the_loop: MagicMock) -> None:
    core = on_the_loop
    _upload(core, "a.png", _plain(RED))
    before = (await core.pictures.load({"a.png"}))["a.png"]
    _upload(core, "a.png", _plain(GREEN, 5, 5))
    after = (await core.pictures.load({"a.png"}))["a.png"]
    assert before.sizes[0].frames[0, 0, 0].tolist() == [255, 0, 0, 255]
    assert after.sizes[0].frames[0, 0, 0].tolist() == [0, 255, 0, 255]


async def test_a_file_replaced_within_a_tick_of_the_clock_is_another_picture(
    on_the_loop: MagicMock,
) -> None:
    """Of the same size, too. A tick is 16 ms on Windows."""
    core = on_the_loop
    path = Path(core.config_dir, "assets", "a.png")
    shown = []
    for color in (RED, GREEN):
        data = _file(_plain(color)).getvalue().ljust(500, b"\0")
        path.with_suffix(".new").write_bytes(data)
        path.with_suffix(".new").replace(path)
        os.utime(path, (1_700_000_000, 1_700_000_000))
        shown.append((await core.pictures.load({"a.png"}))["a.png"])
    colors = [picture.sizes[0].frames[0, 0, 0].tolist() for picture in shown]
    assert colors == [[255, 0, 0, 255], [0, 255, 0, 255]]


async def test_an_effect_that_starts_afresh_keeps_its_picture(
    on_the_loop: MagicMock,
) -> None:
    core = on_the_loop
    _upload(core, "a.png", _plain(RED))
    effect = _run(core, _version(core, "a.png"))
    await _until_lit(core)
    assert effect._memory.afresh().pictures == effect.pictures
    assert effect._memory.copy().pictures == effect.pictures


async def test_another_version_lets_go_of_what_it_does_not_show(
    on_the_loop: MagicMock,
) -> None:
    core = on_the_loop
    _upload(core, "a.png", _plain(RED))
    _upload(core, "b.png", _plain(GREEN))
    effect = _run(core, _version(core, "a.png"))
    await _until_lit(core)
    effect.show(_version(core, "b.png"))
    assert set(effect.pictures) == {"a.png"}  # to go back to
    await _until_lit(core)
    effect.show(_version(core, "b.png"))
    assert set(effect.pictures) == {"b.png"}
