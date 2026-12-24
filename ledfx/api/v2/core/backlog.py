"""What waits for a client that is slow."""

from collections import deque
from typing import Generic, TypeVar

T = TypeVar("T")


class Backlog(Generic[T]):
    """The newest items that wait to be sent together, most of them at most. It
    counts those that it had to leave out."""

    def __init__(self, most: int) -> None:
        self._waiting: deque[T] = deque(maxlen=most)
        self._missed = 0

    def __len__(self) -> int:
        return len(self._waiting)

    def add(self, item: T) -> None:
        if len(self._waiting) == self._waiting.maxlen:
            self._missed += 1
        self._waiting.append(item)

    def take(self) -> tuple[list[T], int]:
        """Everything that waits, oldest first, and how many before it were left
        out."""
        taken = list(self._waiting), self._missed
        self._waiting.clear()
        self._missed = 0
        return taken
