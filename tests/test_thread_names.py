"""Every thread that LedFx starts has a name that says what it does, for whoever looks
at LedFx with a debugger. docs/developer/threading_model.md lists them.

An AST walk over ledfx/** finds each ``Thread(...)`` without a ``name`` and each
``ThreadPoolExecutor(...)`` without a ``thread_name_prefix``. ``threading.Timer`` takes
no name, so none may be used. Not detected: a class or function under another name, and
a subclass of them.
"""

import ast
import functools
import threading
from collections import Counter

import pytest

from tests.test_utilities.audio_core import MICROPHONE, a_core
from tests.test_utilities.boundary_scan import (
    SRC_DIR,
    count_violations,
    last_name,
    python_files,
)
from tests.test_utilities.fake_portaudio import FakePortAudio, listen, portaudio

__all__ = ["portaudio"]  # a fixture

# What starts threads, and the argument that names them.
NAMED_BY = {
    "Thread": "name",
    "ThreadPoolExecutor": "thread_name_prefix",
    "Timer": None,
}


def violations(source: str) -> Counter[str]:
    found: Counter[str] = Counter()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        kind = last_name(node.func)
        if kind in NAMED_BY and NAMED_BY[kind] not in {k.arg for k in node.keywords}:
            found[kind] += 1
    return found


@functools.cache
def scan() -> dict[str, int]:
    return count_violations(
        python_files(SRC_DIR), lambda _path, source: violations(source)
    )


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("threading.Thread(target=f).start()", {"Thread": 1}),
        ("Thread(target=f, daemon=True)", {"Thread": 1}),
        ("threading.Thread(target=f, name='Preview')", {}),
        ("ThreadPoolExecutor()", {"ThreadPoolExecutor": 1}),
        ("futures.ThreadPoolExecutor(2)", {"ThreadPoolExecutor": 1}),
        ("ThreadPoolExecutor(1, thread_name_prefix='Preview')", {}),
        ("threading.Timer(1, f)", {"Timer": 1}),
        ("def f(thread: threading.Thread): threading.current_thread()", {}),
    ],
)
def test_what_counts_as_a_thread_without_a_name(
    source: str, found: dict[str, int]
) -> None:
    assert violations(source) == found


def test_each_thread_has_a_name() -> None:
    assert scan() == {}, "Say in the thread's name what it does"


def test_the_first_block_names_the_thread_of_portaudio(
    portaudio: FakePortAudio,
) -> None:
    listen(a_core(always_on=False, audio=MICROPHONE))
    [stream] = portaudio.streams
    names: list[str] = []

    def hear_two_blocks() -> None:
        stream.send_silence()
        names.append(threading.current_thread().name)
        threading.current_thread().name = "as it was"
        stream.send_silence()
        names.append(threading.current_thread().name)

    thread = threading.Thread(target=hear_two_blocks)
    thread.start()
    thread.join()

    assert names == ["Audio: PortAudio", "as it was"]
    assert stream.active
