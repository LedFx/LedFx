"""Ids that a test knows beforehand: with ids_from(ListedIdSource([1])), the
next new id is id_from_number(kind, 1)."""

from collections.abc import Iterable

from ledfx.ids import IdSource


class ListedIdSource(IdSource):
    """Gives these numbers, in this order."""

    def __init__(self, numbers: Iterable[int]) -> None:
        self._numbers = iter(numbers)

    def next_number(self) -> int:
        return next(self._numbers)
