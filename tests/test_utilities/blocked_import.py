"""Stands in for a Windows that refuses to load a library. Imports nothing of LedFx, so
that a test can use it before LedFx is imported."""

from collections.abc import Sequence
from importlib.machinery import ModuleSpec
from types import ModuleType

NOISE_LIBRARY = "pyfastnoiselite.pyfastnoiselite"
REASON = "DLL load failed: An Application Control policy has blocked this file."


class Blocker:
    """Put it first in sys.meta_path."""

    def __init__(self, refusal: Exception) -> None:
        self._refusal = refusal

    def find_spec(
        self, name: str, path: Sequence[str] | None, target: ModuleType | None = None
    ) -> ModuleSpec | None:
        if name == NOISE_LIBRARY:
            raise self._refusal
        return None
