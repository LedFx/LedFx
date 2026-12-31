"""Which sentence LedFx says. A test asks for its key: the words may change."""

from collections.abc import Generator
from contextlib import contextmanager

import pytest

from ledfx.errors import LedFxError
from ledfx.messages import BadValue, Told, message_in


def key_of(told: Told | None) -> str | None:
    """None for a sentence that has no key, and for none."""
    message = message_in(told)
    return None if message is None else message.key


@contextmanager
def refused_with(error: type[LedFxError | BadValue], key: str) -> Generator[None]:
    """Like pytest.raises, for an error that tells people this sentence."""
    with pytest.raises(error) as refused:
        yield
    assert key_of(refused.value.told) == key
