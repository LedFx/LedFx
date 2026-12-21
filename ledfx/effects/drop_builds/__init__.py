"""How Drop Pulse looks before a drop: one module here per style.

A style is a module in this package with a class named Style, a BuildStyle. The
module's name is its value in Drop Pulse's build_style setting; it is found by
being here, so adding one changes no other file. Drop Pulse keeps what styles
share: when a drop starts and ends, what the drop looks like, and FlashGuard,
which aims to hold large areas to three flashes in any second whatever a style
draws.

A style should leave the drop room to be the brightest moment of the song:
tests/test_drop_builds.py runs every style through a build and a drop."""

import importlib
import logging
import pkgutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import cache

import numpy as np

from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect

_LOGGER = logging.getLogger(__name__)

DEFAULT = "fill"


@dataclass(frozen=True)
class BuildBlock:
    """What Drop Pulse knows after an audio block. Times are in seconds since
    the effect started."""

    now: float
    dt: float  # since the block before
    mel: np.ndarray  # 32 unfiltered melbank bands, low to high
    beat: bool  # a beat on this block
    beats: int  # how many so far
    beat_period: float
    last_beat: float
    energy: float  # the music's energy against its loudest lately, 0 to 1
    energy_peak: float  # that loudest, as a mean of mel
    section: int  # a SECTION_ value
    build: float  # how far a build has come, 0 to 1: the riser, or time in one
    rise: float  # the tracker's smoothed riser over riser_floor; 0 without one
    tense: bool  # in a breakdown or a build
    drop_look: bool  # the drop is showing, not the style
    data: AudioAnalysisSource  # for what else a style reads (onset(), ...)
    config: AudioReactiveEffect.Config  # Drop Pulse's settings, as they are now


class BuildStyle(ABC):
    """One look before a drop. Built when the effect starts and when the
    setting changes; keep smoothing state on self."""

    def __init__(self, idx: np.ndarray) -> None:
        self.idx = idx  # each LED's distance from the middle: 0 there, 1 at the ends

    @abstractmethod
    def audio(self, block: BuildBlock) -> None:
        """Every audio block, in the drop too, so the style is up to date when
        the drop ends."""

    @abstractmethod
    def render(self, now: float) -> np.ndarray:
        """The strip (LEDs x RGB, 0 to 255) at now, which moves on between
        audio blocks. Called only after audio(), and not in the drop."""


@cache
def styles() -> list[str]:
    """The build_style values there are, the default first."""
    names = sorted(m.name for m in pkgutil.iter_modules(__path__))
    return [DEFAULT, *(n for n in names if n != DEFAULT)]


def create(name: str, idx: np.ndarray) -> BuildStyle:
    """The style called name; the default for one this LedFx does not have (a
    config from a newer one)."""
    if name not in styles():
        _LOGGER.warning("Drop Pulse has no build style %r: using %s.", name, DEFAULT)
        name = DEFAULT
    style = importlib.import_module(f"{__name__}.{name}").Style
    assert issubclass(style, BuildStyle)
    return style(idx)
