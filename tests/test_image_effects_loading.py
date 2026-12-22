"""Matrix effects load their image in the executor, never on the render
thread or the loop, and draw nothing (or their previous image) until it
arrives (#2185). What they then draw keeps to the matrix, whatever the audio
did and however the matrix changed."""

import io
import os
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image, ImageEnhance, ImageFile

import ledfx.utils
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.gifplayer import GifPlayer
from ledfx.effects.imagespin import Imagespin
from ledfx.effects.keybeat2d import Keybeat2d
from ledfx.effects.utils import image_asset
from ledfx.effects.utils.image_asset import FrameRecipe, LoadedImage, load_image
from ledfx.utils import init_image_cache
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source
from tests.test_utilities.fake_web import fake_web
from tests.test_utilities.loop_in_thread import (
    LoopInThread,
    loop_running_in_another_thread,
)
from tests.test_utilities.matrix import MatrixVirtual

RED = (255, 0, 0)
BLUE = (0, 0, 255)
SLATE = (12, 34, 56)

ImageEffect = GifPlayer | Imagespin | Keybeat2d


class ImageOpens:
    """Records the thread each image file is opened on, and can hold an
    open until the test releases it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.threads: list[int] = []
        self.release = threading.Event()
        self.release.set()
        open_image_file = ledfx.utils._validate_and_open_image

        def record_and_open(
            resolved_path: str, original_path: str, check_size: bool = True
        ) -> Image.Image | None:
            self.threads.append(threading.get_ident())
            assert self.release.wait(timeout=5), "the test never released the open"
            return open_image_file(resolved_path, original_path, check_size=check_size)

        monkeypatch.setattr(ledfx.utils, "_validate_and_open_image", record_and_open)


class Loads:
    """The image loads the effects start, each held while the test holds
    its location."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started: list[str] = []
        self.finished: list[tuple[str, LoadedImage]] = []
        self._held: dict[str, threading.Event] = {}
        load = image_asset.load_image

        def load_once_let_through(
            location: str,
            fallback_path: str,
            config_dir: str,
            frame_recipe: FrameRecipe | None = None,
        ) -> LoadedImage:
            self.started.append(location)
            held = self._held.get(location)
            if held is not None:
                assert held.wait(timeout=5), "the test never let the load through"
            loaded = load(location, fallback_path, config_dir, frame_recipe)
            self.finished.append((location, loaded))
            return loaded

        monkeypatch.setattr(image_asset, "load_image", load_once_let_through)

    def hold(self, location: str) -> None:
        self._held[location] = threading.Event()

    def let_through(self, location: str) -> None:
        self._held[location].set()

    def finished_load_of(self, location: str) -> LoadedImage:
        for _ in range(500):
            for finished_location, loaded in self.finished:
                if finished_location == location:
                    return loaded
            threading.Event().wait(0.01)
        raise AssertionError(f"{location} never finished loading")


def _wait_until(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        threading.Event().wait(0.01)
    raise AssertionError("the condition never held")


def _is_closed(image: Image.Image) -> bool:
    try:
        image.getpixel((0, 0))
    except ValueError:  # "Operation on closed image"
        return True
    return False


class Rendering:
    """A core whose loop runs on another thread, and the effect under test,
    rendered on this thread as a virtual's render thread would."""

    def __init__(self, running: LoopInThread, config_dir: Path) -> None:
        self.running = running
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.ledfx = fake_ledfx()
        self.ledfx.loop = running.loop
        running.loop.set_default_executor(self.executor)
        self.ledfx.config_dir = str(config_dir)
        # A stand-in source: audio effects must not open a real stream.
        give_audio_source(self.ledfx, MagicMock(spec=AudioAnalysisSource))
        self.started: list[ImageEffect] = []

    def start(self, make: Callable[[MagicMock], ImageEffect]) -> ImageEffect:
        effect = make(self.ledfx)
        effect.activate(MatrixVirtual(rows=8, columns=8))
        self.started.append(effect)
        return effect

    def change_matrix(self, effect: ImageEffect, **changes: int) -> None:
        """Change the virtual's rows or rotation, as its settings do."""
        matrix = effect._virtual
        assert isinstance(matrix, MatrixVirtual)
        matrix.config = matrix.config.model_copy(update=changes)
        effect.set_init()

    def stop(self) -> None:
        """Deactivate the effects started, while the loop still runs, as
        their virtual would. One left active is deactivated when a later
        garbage collection finds it, and logs into whichever test runs then."""
        for effect in self.started:
            if effect.is_active:
                effect._deactivate()

    def frame(self, effect: ImageEffect) -> np.ndarray:
        effect._render()
        assert effect.pixels is not None
        return effect.pixels.copy()

    def frame_once_it_draws(self, effect: ImageEffect) -> np.ndarray:
        for _ in range(500):
            frame = self.frame(effect)
            if frame.any():
                return frame
            threading.Event().wait(0.01)
        raise AssertionError("the effect never drew anything")

    def frame_once_it_shows(
        self, effect: ImageEffect, colour: tuple[int, int, int]
    ) -> np.ndarray:
        for _ in range(500):
            frame = self.frame(effect)
            if _shows(frame, colour):
                return frame
            threading.Event().wait(0.01)
        raise AssertionError(f"the effect never showed {colour}")


def _shows(frame: np.ndarray, colour: tuple[int, int, int]) -> bool:
    return bool(np.any(np.all(frame == colour, axis=1)))


def _gifplayer(location: str) -> Callable[[MagicMock], ImageEffect]:
    def make(ledfx: MagicMock) -> ImageEffect:
        return GifPlayer(ledfx, {"image_location": location})

    return make


def _imagespin(location: str) -> Callable[[MagicMock], ImageEffect]:
    def make(ledfx: MagicMock) -> ImageEffect:
        return Imagespin(ledfx, {"image_source": location, "min_size": 1.0})

    return make


class Remakes:
    """The frames the effects have made again from an image they already
    hold, each held back until the test releases them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.release = threading.Event()
        remake = image_asset.remake_frames

        def remake_once_released(
            encoded: bytes, is_fallback: bool, frame_recipe: FrameRecipe | None
        ) -> LoadedImage:
            assert self.release.wait(timeout=5), "the test never released the frames"
            return remake(encoded, is_fallback, frame_recipe)

        monkeypatch.setattr(image_asset, "remake_frames", remake_once_released)


def _keybeat2d(
    location: str, brightness: float = 1.0
) -> Callable[[MagicMock], ImageEffect]:
    def make(ledfx: MagicMock) -> ImageEffect:
        return Keybeat2d(
            ledfx,
            {
                "image_location": location,
                "force_fit": True,
                "image_brightness": brightness,
            },
        )

    return make


EFFECTS = {"gifplayer": _gifplayer, "imagespin": _imagespin, "keybeat2d": _keybeat2d}
LOCATION_KEYS = {
    "gifplayer": "image_location",
    "imagespin": "image_source",
    "keybeat2d": "image_location",
}


# A change to each effect's config that keeps its image.
OTHER_CHANGES: dict[str, dict[str, bool]] = {
    "gifplayer": {"bounce": True},
    "imagespin": {"spin": True},
    "keybeat2d": {"ping_pong": True},
}


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    assets = tmp_path / "assets"
    assets.mkdir()
    Image.new("RGB", (4, 4), RED).save(assets / "red.gif", format="GIF")
    Image.new("RGB", (4, 4), BLUE).save(assets / "blue.gif", format="GIF")
    return tmp_path


@pytest.fixture
def rendering(config_dir: Path) -> Iterator[Rendering]:
    with loop_running_in_another_thread() as running:
        rendering = Rendering(running, config_dir)
        try:
            yield rendering
        finally:
            rendering.stop()
            rendering.executor.shutdown()


@pytest.mark.parametrize("kind", EFFECTS)
def test_the_image_is_opened_in_the_executor(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    opens = ImageOpens(monkeypatch)
    effect = rendering.start(EFFECTS[kind]("red.gif"))

    rendering.frame_once_it_shows(effect, RED)

    assert opens.threads
    render_thread = threading.get_ident()
    loop_thread = rendering.running.thread.ident
    for opened_on in opens.threads:
        assert opened_on not in (render_thread, loop_thread)


@pytest.mark.parametrize("kind", ["gifplayer", "keybeat2d"])
def test_see_through_pixels_are_black(
    kind: str, rendering: Rendering, config_dir: Path
) -> None:
    """And not in the colour that they have in the palette."""
    half_see_through = Image.new("P", (4, 4), 0)
    half_see_through.putpalette([*BLUE, *RED])
    half_see_through.paste(1, (2, 0, 4, 4))
    half_see_through.save(config_dir / "assets" / "half.gif", transparency=0)
    effect = rendering.start(EFFECTS[kind]("half.gif"))

    frame = rendering.frame_once_it_shows(effect, RED).reshape(8, 8, 3)

    assert not frame[:, 0].any()


@pytest.mark.parametrize("kind", EFFECTS)
def test_the_effect_draws_nothing_until_its_image_arrives(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    opens = ImageOpens(monkeypatch)
    opens.release.clear()  # the download is slow
    effect = rendering.start(EFFECTS[kind]("red.gif"))

    assert not rendering.frame(effect).any()

    opens.release.set()
    rendering.frame_once_it_shows(effect, RED)


@pytest.mark.parametrize("kind", EFFECTS)
def test_the_previous_image_stays_until_the_new_one_arrives(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    opens = ImageOpens(monkeypatch)
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)

    opens.release.clear()  # the new image is slow to come
    effect.update_config({LOCATION_KEYS[kind]: "blue.gif"})

    assert _shows(rendering.frame(effect), RED)

    opens.release.set()
    rendering.frame_once_it_shows(effect, BLUE)


def _three_frame_gif(path: Path) -> None:
    frames = [Image.new("RGB", (4, 4), colour) for colour in (RED, BLUE, RED)]
    frames[0].save(path, save_all=True, append_images=frames[1:], format="GIF")


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows cannot delete a file that is open"
)
def test_an_image_deleted_once_open_still_loads(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The image cache can evict a file just after it was opened: the
    image is read from what was opened, not opened again by name."""
    _three_frame_gif(config_dir / "assets" / "frames.gif")
    open_image_file = ledfx.utils._validate_and_open_image

    def open_then_evict(
        resolved_path: str, original_path: str, check_size: bool = True
    ) -> Image.Image | None:
        opened = open_image_file(resolved_path, original_path, check_size=check_size)
        os.remove(resolved_path)
        return opened

    monkeypatch.setattr(ledfx.utils, "_validate_and_open_image", open_then_evict)

    loaded = load_image("frames.gif", "unused-fallback.gif", str(config_dir))

    assert not loaded.is_fallback
    assert getattr(loaded.image, "n_frames") == 3  # noqa: B009 - set by the GIF plugin
    loaded.close()


def test_an_image_that_cannot_be_read_once_open_falls_back(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fallback = config_dir / "fallback.gif"
    Image.new("RGB", (4, 4), BLUE).save(fallback, format="GIF")
    open_image_file = ledfx.utils._validate_and_open_image

    def open_then_lose_the_file(
        resolved_path: str, original_path: str, check_size: bool = True
    ) -> Image.Image | None:
        opened = open_image_file(resolved_path, original_path, check_size=check_size)
        assert opened is not None and opened.fp is not None
        opened.fp.close()
        opened.fp = None  # as an image closed by another thread
        return opened

    monkeypatch.setattr(
        ledfx.utils, "_validate_and_open_image", open_then_lose_the_file
    )

    loaded = load_image("red.gif", str(fallback), str(config_dir))

    assert loaded.is_fallback
    assert loaded.image.convert("RGB").getpixel((0, 0)) == BLUE
    loaded.close()


def test_an_image_that_fails_validation_is_closed(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Image.Image] = []
    open_image = Image.open

    def record_open(path: str) -> ImageFile.ImageFile:
        image = open_image(path)
        opened.append(image)
        return image

    monkeypatch.setattr(ledfx.utils.Image, "open", record_open)

    def reject(image: Image.Image) -> bool:
        return False

    monkeypatch.setattr(ledfx.utils, "validate_pil_image", reject)
    resolved = str(config_dir / "assets" / "red.gif")

    assert ledfx.utils._validate_and_open_image(resolved, "red.gif") is None

    assert opened
    for image in opened:
        assert getattr(image, "fp", None) is None  # its file is closed


@pytest.mark.parametrize("kind", EFFECTS)
def test_an_effect_loads_its_image_when_it_first_renders(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup makes an effect for every stored virtual, paused or not:
    only one that renders fetches its image."""
    loads = Loads(monkeypatch)
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    threading.Event().wait(0.1)  # the loop would have started a load by now

    assert loads.started == []

    rendering.frame_once_it_shows(effect, RED)
    assert loads.started == ["red.gif"]


@pytest.mark.parametrize("kind", EFFECTS)
def test_a_superseded_load_is_dropped_and_closed(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    loads = Loads(monkeypatch)
    loads.hold("red.gif")
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame(effect)  # asks for red.gif, which is slow to come
    effect.update_config({LOCATION_KEYS[kind]: "blue.gif"})
    rendering.frame_once_it_shows(effect, BLUE)

    loads.let_through("red.gif")  # the older load finishes last
    superseded = loads.finished_load_of("red.gif")
    _wait_until(lambda: _is_closed(superseded.image))

    frame = rendering.frame(effect)
    assert _shows(frame, BLUE)
    assert not _shows(frame, RED)


@pytest.mark.parametrize("kind", EFFECTS)
def test_an_unchanged_location_loads_nothing(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    loads = Loads(monkeypatch)
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)

    effect.update_config(OTHER_CHANGES[kind])
    rendering.frame(effect)
    threading.Event().wait(0.1)  # the loop would have started a load by now

    assert loads.started == ["red.gif"]


@pytest.mark.parametrize("kind", EFFECTS)
def test_a_location_that_cannot_be_opened_shows_the_default(
    kind: str, rendering: Rendering
) -> None:
    effect = rendering.start(EFFECTS[kind]("missing.gif"))

    rendering.frame_once_it_draws(effect)

    assert effect.loaded is not None
    assert effect.loaded.is_fallback


@pytest.mark.parametrize("kind", EFFECTS)
def test_a_location_that_could_not_be_opened_is_tried_again(
    kind: str, rendering: Rendering, config_dir: Path
) -> None:
    effect = rendering.start(EFFECTS[kind]("late.gif"))
    rendering.frame_once_it_draws(effect)  # the default, for now
    Image.new("RGB", (4, 4), SLATE).save(
        config_dir / "assets" / "late.gif", format="GIF"
    )

    effect.update_config(OTHER_CHANGES[kind])

    rendering.frame_once_it_shows(effect, SLATE)


def test_keybeat2d_fits_the_default_image_to_the_matrix(
    rendering: Rendering,
) -> None:
    def make(ledfx: MagicMock) -> ImageEffect:
        return Keybeat2d(ledfx, {"image_location": "missing.gif", "force_fit": False})

    effect = rendering.start(make)
    assert isinstance(effect, Keybeat2d)

    rendering.frame_once_it_draws(effect)

    assert effect.frames
    for frame in effect.frames:
        assert frame.size == (effect.r_width, effect.r_height)


def test_keybeat2d_brightens_its_frames_in_the_executor(
    rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    brightened_on: list[int] = []
    enhance = ImageEnhance.Brightness.enhance

    def record_and_enhance(self: ImageEnhance.Brightness, factor: float) -> Image.Image:
        brightened_on.append(threading.get_ident())
        return enhance(self, factor)

    monkeypatch.setattr(ImageEnhance.Brightness, "enhance", record_and_enhance)
    effect = rendering.start(_keybeat2d("red.gif"))

    rendering.frame_once_it_shows(effect, RED)

    _assert_in_the_executor(brightened_on, rendering)


def _assert_in_the_executor(threads: list[int], rendering: Rendering) -> None:
    assert threads
    render_thread = threading.get_ident()
    loop_thread = rendering.running.thread.ident
    for thread in threads:
        assert thread not in (render_thread, loop_thread)


def _frames_after_new_rows(rendering: Rendering, effect: ImageEffect) -> np.ndarray:
    """What the effect draws on a matrix of other rows, once it has the
    frames for it."""
    before = effect.loaded
    rendering.change_matrix(effect, rows=4)
    rendering.frame(effect)  # asks for them
    _wait_until(lambda: effect.loaded is not before)
    return rendering.frame(effect)


@pytest.mark.parametrize("kind", EFFECTS)
def test_the_image_is_decoded_in_the_executor(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoded_on: list[int] = []
    decode = ImageFile.ImageFile.load

    def record_and_decode(self: ImageFile.ImageFile) -> object:
        decoded_on.append(threading.get_ident())
        return decode(self)

    monkeypatch.setattr(ImageFile.ImageFile, "load", record_and_decode)
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)

    assert _shows(_frames_after_new_rows(rendering, effect), RED)

    _assert_in_the_executor(decoded_on, rendering)


@pytest.mark.parametrize("kind", ["gifplayer", "keybeat2d"])
def test_a_gif_is_resized_in_the_executor(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    resized_on: list[int] = []
    resize = Image.Image.resize

    def record_and_resize(
        self: Image.Image,
        size: tuple[int, int],
        resample: int | None = None,
        box: tuple[float, float, float, float] | None = None,
        reducing_gap: float | None = None,
    ) -> Image.Image:
        resized_on.append(threading.get_ident())
        return resize(self, size, resample, box, reducing_gap)

    monkeypatch.setattr(Image.Image, "resize", record_and_resize)
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)

    assert np.all(_frames_after_new_rows(rendering, effect) == RED)

    _assert_in_the_executor(resized_on, rendering)


@pytest.mark.parametrize("kind", EFFECTS)
def test_the_last_frames_stay_until_a_new_matrix_has_its_own(
    kind: str, rendering: Rendering, monkeypatch: pytest.MonkeyPatch
) -> None:
    opens = ImageOpens(monkeypatch)
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)
    before = effect.loaded
    remakes = Remakes(monkeypatch)

    rendering.change_matrix(effect, rows=4)

    assert _shows(rendering.frame(effect), RED)
    assert effect.loaded is before
    remakes.release.set()
    _wait_until(lambda: effect.loaded is not before)
    assert _shows(rendering.frame(effect), RED)
    assert len(opens.threads) == 1  # from the image it had: nothing read again


@pytest.mark.parametrize("kind", ["gifplayer", "keybeat2d"])
def test_a_gif_keeps_playing_through_a_change_of_another_setting(
    kind: str, rendering: Rendering
) -> None:
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)
    assert effect.loaded is not None
    frames = effect.loaded.frames

    effect.update_config(OTHER_CHANGES[kind])

    assert _shows(rendering.frame(effect), RED)
    assert effect.loaded.frames is frames


# Red as PIL's brightness enhancer leaves it at half and a quarter.
RED_AT_HALF_BRIGHTNESS = (127, 0, 0)
RED_AT_QUARTER_BRIGHTNESS = (63, 0, 0)


def test_keybeat2d_shows_its_frames_at_the_configured_brightness(
    rendering: Rendering,
) -> None:
    effect = rendering.start(_keybeat2d("red.gif", brightness=0.5))

    rendering.frame_once_it_shows(effect, RED_AT_HALF_BRIGHTNESS)
    assert not _shows(rendering.frame(effect), RED)

    # A new brightness loads the frames again, at that brightness.
    effect.update_config({"image_brightness": 0.25})

    rendering.frame_once_it_shows(effect, RED_AT_QUARTER_BRIGHTNESS)


@pytest.mark.parametrize(
    ("rotate", "lit_rows"), [(0, [4, 5]), (1, [2, 3]), (3, [4, 5])]
)
def test_keybeat2d_stretches_and_moves_along_the_matrix_however_it_is_turned(
    rendering: Rendering, rotate: int, lit_rows: list[int]
) -> None:
    """The 4x4 GIF, twice as wide and half as high, a little off the middle.
    A quarter turn turns the picture with it, so what is below ends up above."""

    def make(ledfx: MagicMock) -> ImageEffect:
        settings = {
            "image_location": "red.gif",
            "stretch_horizontal": 200,
            "stretch_vertical": 50,
            "center_vertical": 13,
        }
        return Keybeat2d(ledfx, settings)

    effect = rendering.start(make)
    rendering.change_matrix(effect, rotate=rotate)

    picture = rendering.frame_once_it_shows(effect, RED).reshape(8, 8, 3)

    lit = picture.any(axis=2)
    assert np.flatnonzero(lit.any(axis=1)).tolist() == lit_rows
    assert lit[lit_rows].all()


def test_keybeat2d_centres_what_it_fits_to_the_matrix(rendering: Rendering) -> None:
    def make(ledfx: MagicMock) -> ImageEffect:
        settings = {
            "image_location": "red.gif",
            "force_fit": True,
            "center_horizontal": 50,
            "center_vertical": 50,
        }
        return Keybeat2d(ledfx, settings)

    effect = rendering.start(make)

    assert np.all(rendering.frame_once_it_shows(effect, RED) == RED)


@pytest.mark.parametrize("kind", EFFECTS)
def test_the_frames_for_the_last_matrix_are_closed(
    kind: str, rendering: Rendering
) -> None:
    effect = rendering.start(EFFECTS[kind]("red.gif"))
    rendering.frame_once_it_shows(effect, RED)
    before = effect.loaded
    assert before is not None and before.frames

    _frames_after_new_rows(rendering, effect)

    assert [_is_closed(frame) for frame in before.frames] == [True]


def _hear_lows(effect: Imagespin, power: float) -> None:
    effect.audio_data_updated(SimpleNamespace(lows_power=lambda: power))


def test_image_comes_back_to_full_size_after_a_quiet_spell(
    rendering: Rendering, config_dir: Path
) -> None:
    Image.new("RGB", (32, 32), RED).save(config_dir / "assets" / "large.png")

    def make(ledfx: MagicMock) -> ImageEffect:
        return Imagespin(ledfx, {"image_source": "large.png"})

    effect = rendering.start(make)
    assert isinstance(effect, Imagespin)
    rendering.frame_once_it_shows(effect, RED)
    _hear_lows(effect, 0.7)  # with the smallest size of 0.3: the whole matrix
    loud = rendering.frame(effect)
    assert np.all(loud == RED)

    _hear_lows(effect, 0.0)
    quiet = rendering.frame(effect)
    assert np.count_nonzero(quiet[:, 0]) < np.count_nonzero(loud[:, 0])

    _hear_lows(effect, 0.7)
    np.testing.assert_array_equal(rendering.frame(effect), loud)


@pytest.mark.parametrize("kind", ["gifplayer", "keybeat2d"])
def test_a_gif_fits_its_frames_to_a_matrix_with_new_rows(
    kind: str, rendering: Rendering, config_dir: Path
) -> None:
    _three_frame_gif(config_dir / "assets" / "frames.gif")
    effect = rendering.start(EFFECTS[kind]("frames.gif"))
    assert isinstance(effect, GifPlayer | Keybeat2d)
    rendering.frame_once_it_shows(effect, RED)

    rendering.change_matrix(effect, rows=4)

    _wait_until(lambda: np.all(rendering.frame(effect) == RED).item())
    assert [frame.size for frame in effect.frames] == [(16, 4)] * 3


def test_keybeat2d_keeps_its_stretch_on_a_turned_matrix(
    rendering: Rendering,
) -> None:
    """Each new layout works the stretch out again; it does not turn it back."""

    def make(ledfx: MagicMock) -> ImageEffect:
        settings = {
            "image_location": "red.gif",
            "stretch_horizontal": 200,
            "center_vertical": 25,
        }
        return Keybeat2d(ledfx, settings)

    effect = rendering.start(make)
    rendering.change_matrix(effect, rotate=1)
    turned = rendering.frame_once_it_shows(effect, RED)

    effect.set_init()

    for _ in range(3):  # were there new frames, they would come in between
        np.testing.assert_array_equal(rendering.frame(effect), turned)
        threading.Event().wait(0.05)


def test_the_default_skull_still_fills_a_matrix_with_new_rows(
    rendering: Rendering,
) -> None:
    def make(ledfx: MagicMock) -> ImageEffect:
        settings = {"image_location": "", "stretch_horizontal": 50}
        return Keybeat2d(ledfx, settings)

    effect = rendering.start(make)
    assert isinstance(effect, Keybeat2d)
    rendering.frame_once_it_draws(effect)

    _frames_after_new_rows(rendering, effect)

    assert effect.frames[0].size == (effect.r_width, effect.r_height)


def test_keybeat2d_keeps_the_shape_of_a_gif_it_fits(rendering: Rendering) -> None:
    def make(ledfx: MagicMock) -> ImageEffect:
        settings = {
            "image_location": "red.gif",
            "force_fit": True,
            "keep_aspect_ratio": True,
        }
        return Keybeat2d(ledfx, settings)

    effect = rendering.start(make)
    assert isinstance(effect, Keybeat2d)
    rendering.change_matrix(effect, rows=4)  # 16 columns, and the GIF is square

    rendering.frame_once_it_shows(effect, RED)

    assert effect.frames[0].size == (4, 4)


@pytest.mark.parametrize("states_its_length", [True, False])
@pytest.mark.parametrize("picture_format", ["PNG", "JPEG", "GIF"])
def test_a_picture_from_the_web_loads_when_it_is_not_cached_yet(
    config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    picture_format: str,
    states_its_length: bool,
) -> None:
    encoded = io.BytesIO()
    Image.new("RGB", (8, 8), RED).save(encoded, picture_format)
    url = "https://images.example.com/picture"
    web = fake_web(monkeypatch, {url: encoded.getvalue()})
    if not states_its_length:
        web.stated_lengths[url] = None
    init_image_cache(str(config_dir))

    loaded = load_image(url, "unused-fallback.gif", str(config_dir))

    assert not loaded.is_fallback
    assert loaded.encoded == encoded.getvalue()
    assert loaded.image.size == (8, 8)


def test_image_keeps_four_times_the_detail_of_the_matrix(
    rendering: Rendering, config_dir: Path
) -> None:
    """Enough to zoom in on, and less to turn than the whole photo."""
    Image.new("RGB", (400, 200), RED).save(config_dir / "assets" / "photo.png")
    effect = rendering.start(_imagespin("photo.png"))
    assert isinstance(effect, Imagespin)

    rendering.frame_once_it_shows(effect, RED)

    assert effect.bass_image is not None
    assert effect.bass_image.size == (4 * 8, 4 * 4)


def test_gif_player_starts_a_new_gif_at_its_first_frame(
    rendering: Rendering, config_dir: Path
) -> None:
    _three_frame_gif(config_dir / "assets" / "frames.gif")
    effect = rendering.start(_gifplayer("red.gif"))
    assert isinstance(effect, GifPlayer)
    rendering.frame_once_it_shows(effect, RED)
    effect.steps_played = 1  # the second frame of the next GIF is blue

    effect.update_config({"image_location": "frames.gif", "gif_fps": 1})
    before = effect.loaded
    rendering.frame(effect)  # asks for it
    _wait_until(lambda: effect.loaded is not before)

    assert _shows(rendering.frame(effect), RED)
