"""Blender and Radial read their source virtuals through the VirtualManager's
public lookup, VirtualManager.get, which is safe from a render thread."""

import logging
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects.blender import Blender
from ledfx.effects.radial import Radial2d
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.virtuals_core import cfg, running_core

RED = (255, 0, 0)
WHITE = (255, 255, 255)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def show(virtual: Virtual, color: tuple[int, int, int]) -> None:
    """Give a source virtual a frame of one colour, as its render thread would."""
    virtual.assembled_frame = np.full((virtual.pixel_count, 3), color, dtype=float)


@contextmanager
def only_the_public_lookup(ledfx: MagicMock) -> Generator[None, None, None]:
    """Replace the manager with a stand-in that has only the VirtualManager class's
    surface: the registry, _virtuals, is set per instance, so reading it
    fails. Lookups through get still reach the real virtuals."""
    manager = ledfx.virtuals
    public_lookup = MagicMock(spec=VirtualManager)
    public_lookup.get.side_effect = manager.get
    ledfx.virtuals = public_lookup
    try:
        yield
    finally:
        ledfx.virtuals = manager


def test_blender_composites_its_sources_through_the_public_lookup(
    ledfx: MagicMock,
) -> None:
    show(ledfx.virtuals.get("mirror"), WHITE)
    show(ledfx.virtuals.get("dj bird"), RED)
    ledfx.virtuals.set_effect(
        VirtualIdStr("matrix"),
        "blender",
        cfg({"mask": "mirror", "foreground": "dj bird", "background": "mirror"}),
    )
    blender = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(blender, Blender)

    with only_the_public_lookup(ledfx):
        blender.render()

    # A white mask shows the foreground everywhere.
    assert np.all(blender.pixels == RED)


def test_blender_skips_a_frame_whose_source_virtual_is_gone(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    ledfx.virtuals.set_effect(
        VirtualIdStr("matrix"),
        "blender",
        cfg({"mask": "mirror", "foreground": "dj bird", "background": "mirror"}),
    )
    blender = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(blender, Blender)
    blender.mask = VirtualIdStr("gone")  # the mask's virtual was removed

    with caplog.at_level(logging.WARNING):
        blender.render()

    assert "Virtual 'gone' not found" in caplog.text


def test_blender_skips_a_frame_when_a_source_rendered_nothing(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    ledfx.virtuals.set_effect(
        VirtualIdStr("matrix"),
        "blender",
        cfg({"mask": "mirror", "foreground": "dj bird", "background": "mirror"}),
    )
    blender = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(blender, Blender)
    ledfx.virtuals.get("mirror").assembled_frame = None  # it rendered nothing

    with caplog.at_level(logging.WARNING):
        blender.render()

    assert "A frame of virtual 'mirror' is not available" in caplog.text


def test_blender_says_once_that_a_source_has_not_drawn_yet(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    ledfx.virtuals.set_effect(
        VirtualIdStr("matrix"),
        "blender",
        cfg({"mask": "mirror", "foreground": "dj bird", "background": "mirror"}),
    )
    show(ledfx.virtuals.get("dj bird"), RED)
    mirror = ledfx.virtuals.get("mirror")
    assert not hasattr(mirror, "assembled_frame")  # it has not drawn since the start
    blender = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(blender, Blender)

    def warnings_of_two_frames() -> list[str]:
        caplog.clear()
        blender.render()
        blender.render()
        return [record.getMessage() for record in caplog.records]

    (warning,) = warnings_of_two_frames()
    assert "A frame of virtual 'mirror' is not available" in warning

    show(mirror, WHITE)
    assert warnings_of_two_frames() == []
    assert np.all(blender.pixels == RED)

    mirror.assembled_frame = None  # it stopped drawing: worth saying again
    assert len(warnings_of_two_frames()) == 1


def test_radial_finds_its_source_through_the_public_lookup(
    ledfx: MagicMock,
) -> None:
    bird = ledfx.virtuals.get("dj bird")
    show(bird, RED)
    ledfx.virtuals.set_effect(
        VirtualIdStr("matrix"), "radial", cfg({"source_virtual": "dj bird"})
    )
    radial = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(radial, Radial2d)

    with only_the_public_lookup(ledfx):
        radial.render()

    assert radial.source_virtual is bird


# "unknown" was the default once, so a stored config may still hold it.
@pytest.mark.parametrize("settings", [{}, {"source_virtual": "unknown"}])
def test_radial_draws_nothing_without_a_source(
    ledfx: MagicMock, settings: dict[str, object]
) -> None:
    show(ledfx.virtuals.get("dj bird"), RED)
    ledfx.virtuals.set_effect(VirtualIdStr("matrix"), "radial", cfg(settings))
    radial = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(radial, Radial2d)

    radial.render()

    assert radial.source_virtual is None
    assert np.all(radial.pixels == 0)
