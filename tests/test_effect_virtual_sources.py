"""Blender and Radial read their source virtuals through the VirtualManager's
public lookup, VirtualManager.get, which is safe from a render thread."""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.effects.blender import Blender
from ledfx.effects.radial import Radial2d
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.virtuals_core import another_light, cfg, running_core

MATRIX = VirtualId("matrix")

RED = (255, 0, 0)
WHITE = (255, 255, 255)

MIRROR_BIRD_MIRROR = {
    "mask": another_light("mirror"),
    "foreground": another_light("dj bird"),
    "background": another_light("mirror"),
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def show(virtual: Virtual, color: tuple[int, int, int]) -> None:
    """Give a source virtual a frame of one color, as its render thread would."""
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
        MATRIX,
        "blender",
        cfg({}),
        parts=MIRROR_BIRD_MIRROR,
    )
    blender = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(blender, Blender)

    with only_the_public_lookup(ledfx):
        blender.render()

    # A white mask shows the foreground everywhere.
    assert np.all(blender.pixels == RED)


def test_a_blender_is_dark_while_a_light_has_nothing_to_show(
    ledfx: MagicMock,
) -> None:
    mirror = ledfx.virtuals.get("mirror")
    show(ledfx.virtuals.get("dj bird"), RED)
    assert not hasattr(mirror, "assembled_frame")  # it has not drawn since the start
    ledfx.virtuals.set_effect(
        MATRIX,
        "blender",
        cfg({}),
        parts=MIRROR_BIRD_MIRROR,
    )
    blender = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(blender, Blender)

    def shown() -> list[int]:
        blender.render()
        assert blender.pixels is not None
        (color,) = np.unique(blender.pixels, axis=0)
        return color.tolist()

    assert shown() == [0, 0, 0]
    show(mirror, WHITE)
    assert shown() == list(RED)
    mirror.assembled_frame = None  # it stopped drawing
    assert shown() == [0, 0, 0]


def test_radial_finds_its_source_through_the_public_lookup(
    ledfx: MagicMock,
) -> None:
    bird = ledfx.virtuals.get("dj bird")
    show(bird, RED)
    ledfx.virtuals.set_effect(MATRIX, "radial", cfg({"source_virtual": "dj bird"}))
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
    ledfx.virtuals.set_effect(MATRIX, "radial", cfg(settings))
    radial = ledfx.virtuals.get("matrix").active_effect
    assert isinstance(radial, Radial2d)

    radial.render()

    assert radial.source_virtual is None
    assert np.all(radial.pixels == 0)
