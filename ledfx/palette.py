"""The palette: colours and gradients by name, the built-in ones and the user's
own, and the one place that changes the user's."""

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from typing_extensions import override

from ledfx.color import (
    LEDFX_COLORS,
    LEDFX_GRADIENTS,
    validate_color,
    validate_gradient,
)
from ledfx.errors import Conflict, Invalid, NotFound
from ledfx.events import ColorsUpdatedEvent
from ledfx.loop_thread import assert_loop_thread

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


class PaletteEntries(ABC):
    """The colours, or the gradients. The built-in ones are read-only. An old
    config can hold an entry of the user under a built-in's name: that name
    is the built-in, and the entry can be neither changed nor deleted.

    Every change is saved, and announced with ColorsUpdatedEvent. In safe
    mode a change counts until LedFx stops: v1 allows it."""

    kind: ClassVar[str]
    built_in: ClassVar[Mapping[str, str]]

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    @property
    @abstractmethod
    def _stored(self) -> dict[str, str]:
        """The user's own, in the config."""

    @abstractmethod
    def _checked(self, value: str) -> str:
        """value as it is stored. Raises ValueError when it is not of this
        kind."""

    @property
    def own(self) -> Mapping[str, str]:
        """The user's own, by name."""
        return self._stored

    def __contains__(self, name: str) -> bool:
        return name in self.built_in or name in self._stored

    def is_users_own(self, name: str) -> bool:
        """Whether name is an entry that the user can change and delete."""
        return name in self._stored and name not in self.built_in

    def values_by_name(self) -> dict[str, str]:
        """Every entry. The user's own wins over a built-in of its name."""
        return {**self.built_in, **self._stored}

    def ensure_not_built_in(self, name: str) -> None:
        """Raise Conflict when nothing can be saved under name."""
        if name in self.built_in:
            raise Conflict(f"Cannot overwrite built-in {self.kind}: {name}")

    def save(self, name: str, value: str) -> None:
        """Store value under name, in place of the user's entry that has it.

        Raises Conflict for a built-in's name, and Invalid for a value that
        is not of this kind."""
        assert_loop_thread(self._ledfx.loop)
        self.ensure_not_built_in(name)
        try:
            checked = self._checked(value)
        except ValueError as err:
            raise Invalid(str(err), loc=("body", "value")) from err
        self._stored[name] = checked
        _LOGGER.info("Saved %s: %s", self.kind, name)
        self._changed()

    def delete(self, name: str) -> None:
        """Raises Conflict for a built-in, and NotFound for an unknown name."""
        assert_loop_thread(self._ledfx.loop)
        if name in self.built_in:
            raise Conflict(f"Cannot delete built-in {self.kind}: {name}")
        if name not in self._stored:
            raise NotFound(self.kind, name)
        del self._stored[name]
        _LOGGER.info("Deleted %s: %s", self.kind, name)
        self._changed()

    def _changed(self) -> None:
        self._ledfx.config_store.request_save()
        self._ledfx.events.fire_event(ColorsUpdatedEvent())


class Colors(PaletteEntries):
    """The colours, as hex."""

    kind = "color"
    built_in = LEDFX_COLORS

    @property
    @override
    def _stored(self) -> dict[str, str]:
        return self._ledfx.config.user_colors

    @override
    def _checked(self, value: str) -> str:
        return validate_color(value)


class Gradients(PaletteEntries):
    """The gradients, as CSS."""

    kind = "gradient"
    built_in = LEDFX_GRADIENTS

    @property
    @override
    def _stored(self) -> dict[str, str]:
        return self._ledfx.config.user_gradients

    @override
    def _checked(self, value: str) -> str:
        return validate_gradient(value)


class Palette:
    """Owns the user's own colours and gradients (config.user_colors and
    config.user_gradients)."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self.colors = Colors(ledfx)
        self.gradients = Gradients(ledfx)

    def colors_to_cycle_through(self) -> list[str]:
        """The values of the user's own colours, or of the built-in ones when
        there are none."""
        return list((self.colors.own or self.colors.built_in).values())
