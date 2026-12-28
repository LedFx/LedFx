"""Every thread that LedFx starts has a name that says what it does, for whoever looks
at LedFx with a debugger, and a crash report can say what it does.
docs/developer/threading_model.md lists them.

An AST walk over ledfx/** finds each thread and pool without a name, and each name whose
start, up to the colon, isn't in THREADS of ledfx/crash_reports.py. ``threading.Timer``
takes no name, so none may be used. Not detected: a class or function under another
name, a subclass of them, and a name from a variable. The helpers in ledfx/loop_thread.py
take theirs from the caller, and the caller is looked at.
"""

import ast
import functools
import threading
from collections import Counter

import pytest

from ledfx.crash_reports import what_a_thread_does
from ledfx.drawing import _LaneName
from tests.test_utilities.audio_core import MICROPHONE, a_core
from tests.test_utilities.boundary_scan import (
    SRC_DIR,
    count_violations,
    last_name,
    python_files,
)
from tests.test_utilities.fake_portaudio import FakePortAudio, listen, portaudio

__all__ = ["portaudio"]  # a fixture

# What starts threads: the argument that names them, and its place if it needs no keyword.
NAMED_BY: dict[str, tuple[str, int | None]] = {
    "Thread": ("name", None),
    "ThreadPoolExecutor": ("thread_name_prefix", None),
    "off_the_loop": ("name", None),
    "on_a_daemon_thread": ("name", 1),
    "start_on_a_daemon_thread": ("name", 2),
}


def name_given(call: ast.Call, kind: str) -> ast.expr | None:
    keyword, place = NAMED_BY[kind]
    if place is not None and len(call.args) > place:
        return call.args[place]
    return next((k.value for k in call.keywords if k.arg == keyword), None)


def is_a_threads_name(target: ast.expr) -> bool:
    """``threading.current_thread().name``, or ``.name`` of a variable for a thread."""
    if not isinstance(target, ast.Attribute) or target.attr != "name":
        return False
    of = target.value.func if isinstance(target.value, ast.Call) else target.value
    return (last_name(of) or "").endswith("thread")


def start_of(name: ast.expr) -> str | None:
    """The text that name starts with, or None for that of a variable."""
    if isinstance(name, ast.JoinedStr):
        name = name.values[0]
    if isinstance(name, ast.Name):
        return None
    return str(name.value) if isinstance(name, ast.Constant) else ""


def violations(source: str) -> Counter[str]:
    found: Counter[str] = Counter()
    names: list[ast.expr] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            names += [node.value for t in node.targets if is_a_threads_name(t)]
        if not isinstance(node, ast.Call):
            continue
        kind = last_name(node.func)
        if kind == "Timer":
            found[kind] += 1
        elif kind in NAMED_BY:
            if (name := name_given(node, kind)) is None:
                found[kind] += 1
            else:
                names.append(name)
    for name in names:
        start = start_of(name)
        if start is not None and what_a_thread_does(start) == "other":
            found[repr(start)] += 1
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
        ("threading.Timer(1, f, **options)", {"Timer": 1}),
        ("on_a_daemon_thread(f)", {"on_a_daemon_thread": 1}),
        ("on_a_daemon_thread(f, 'Update check')", {}),
        ("start_on_a_daemon_thread(loop, f, 'Tea')", {"'Tea'": 1}),
        ("off_the_loop(loop, f, 1, name='Tea')", {"'Tea'": 1}),
        ("Thread(target=f, name='Tea')", {"'Tea'": 1}),
        ("Thread(target=f, name=f'Sender: {device}')", {}),
        ("Thread(target=f, name=f'{device}')", {"''": 1}),
        ("Thread(target=f, name=name)", {}),
        ("threading.current_thread().name = f'MQTT: {host}'", {}),
        ("threading.current_thread().name = 'Tea'", {"'Tea'": 1}),
        ("setup_thread.name = 'Tea'", {"'Tea'": 1}),
        ("device.name = 'Tea'", {}),
        ("def f(thread: threading.Thread): threading.current_thread()", {}),
    ],
)
def test_what_counts_as_a_thread_without_a_known_name(
    source: str, found: dict[str, int]
) -> None:
    assert violations(source) == found


def test_each_thread_has_a_name() -> None:
    assert scan() == {}, (
        "Say in the thread's name what it does, and add that to THREADS in"
        " ledfx/crash_reports.py"
    )


def test_a_crash_report_can_name_each_drawing_thread() -> None:
    names = [name for lane in _LaneName for name in lane.value]
    assert [what_a_thread_does(name) for name in names] == names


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
