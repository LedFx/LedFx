"""Metro's capture toggle: the graphs of a measurement are written off the lights."""

import asyncio
import logging
import threading
import webbrowser
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.effects.metro import MetroEffect
from ledfx.utils import Graph
from tests.test_utilities.fake_ledfx import fake_ledfx

# Long enough for a config update on a slow CI runner, short enough that a
# deadlocked update fails the test instead of hanging the suite.
UPDATE_TIMEOUT_SECONDS = 5
# The first graph loads bokeh.
GRAPHS_TIMEOUT_SECONDS = 60


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """An event loop that runs on a thread of its own, as LedFx's does."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="Test loop", daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=UPDATE_TIMEOUT_SECONDS)
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()


def metro(loop: asyncio.AbstractEventLoop, config_dir: Path) -> MetroEffect:
    core = fake_ledfx()
    core.loop = loop
    core.config_dir = str(config_dir)
    return MetroEffect(core, MetroEffect.config_model().model_validate({}))


def wait_for_the_work_on(loop: asyncio.AbstractEventLoop) -> None:
    """Wait until what runs on loop has ended, and raise what it raised."""

    async def end_of_the_others() -> None:
        others = asyncio.all_tasks() - {asyncio.current_task()}
        await asyncio.gather(*others)

    asyncio.run_coroutine_threadsafe(end_of_the_others(), loop).result(
        GRAPHS_TIMEOUT_SECONDS
    )


def update_config_in_thread(effect: MetroEffect, config: dict[str, bool]) -> bool:
    """Apply config on a worker thread; return whether it finished in time.

    A deadlocked worker never returns, so it is a daemon thread that the test
    abandons rather than joins forever.
    """
    worker = threading.Thread(target=effect.update_config, args=(config,), daemon=True)
    worker.start()
    worker.join(timeout=UPDATE_TIMEOUT_SECONDS)
    return not worker.is_alive()


@pytest.mark.timeout(UPDATE_TIMEOUT_SECONDS * 4)
def test_turning_capture_off_does_not_wait_for_the_graphs(
    monkeypatch: pytest.MonkeyPatch, loop: asyncio.AbstractEventLoop, tmp_path: Path
) -> None:
    may_draw, both_drawn = threading.Event(), threading.Event()
    drawn: list[tuple[str, str]] = []

    def slow_dump(graph: Graph, folder: str, *_args: object, **_kw: object) -> None:
        may_draw.wait(UPDATE_TIMEOUT_SECONDS * 2)
        drawn.append((graph.title, folder))
        if len(drawn) == 2:
            both_drawn.set()

    monkeypatch.setattr(Graph, "dump_graph", slow_dump)
    effect = metro(loop, tmp_path)
    assert update_config_in_thread(effect, {"capture": True})
    assert effect.graph_callbacks is not None
    assert effect.graph_cpu is not None

    finished = update_config_in_thread(effect, {"capture": False})

    assert finished, "update_config waited for the graphs, or deadlocked"
    assert drawn == []
    assert effect.graph_callbacks is None
    assert effect.graph_cpu is None
    # The update released the effect's lock, so a render could run now.
    assert effect.lock.acquire(blocking=False)
    effect.lock.release()

    may_draw.set()
    assert both_drawn.wait(UPDATE_TIMEOUT_SECONDS)
    assert drawn == [
        ("Metro Callback Timing", str(tmp_path)),
        ("Metro CPU Usage", str(tmp_path)),
    ]


@pytest.mark.timeout(UPDATE_TIMEOUT_SECONDS * 6)
def test_measuring_again_while_the_first_graphs_are_drawn(
    monkeypatch: pytest.MonkeyPatch, loop: asyncio.AbstractEventLoop, tmp_path: Path
) -> None:
    drawing, may_draw = threading.Event(), threading.Event()
    at_work = threading.Lock()
    drawn: list[Graph] = []

    def slow_dump(graph: Graph, *_args: object, **_kw: object) -> None:
        assert at_work.acquire(blocking=False), "two graphs were drawn at once"
        drawing.set()
        may_draw.wait(UPDATE_TIMEOUT_SECONDS * 4)
        drawn.append(graph)
        at_work.release()

    monkeypatch.setattr(Graph, "dump_graph", slow_dump)
    effect = metro(loop, tmp_path)
    measured: list[Graph | None] = []
    for _ in range(2):
        assert update_config_in_thread(effect, {"capture": True})
        measured += [effect.graph_callbacks, effect.graph_cpu]
        assert update_config_in_thread(effect, {"capture": False})
        assert drawing.wait(UPDATE_TIMEOUT_SECONDS)
    assert drawn == []

    may_draw.set()
    wait_for_the_work_on(loop)

    # The files have the same names, so those of the last measurement stay.
    assert len(set(map(id, measured))) == 4
    assert drawn == measured


@pytest.mark.timeout(GRAPHS_TIMEOUT_SECONDS * 2)
def test_the_graphs_go_into_the_folder_of_this_ledfx(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    loop: asyncio.AbstractEventLoop,
    tmp_path: Path,
) -> None:
    pytest.importorskip("bokeh")
    browser = MagicMock()
    monkeypatch.setattr(webbrowser, "get", browser)
    monkeypatch.setattr(webbrowser, "open", browser)
    home, folder = tmp_path / "home", tmp_path / "own"
    home.mkdir()
    folder.mkdir()
    monkeypatch.setenv("APPDATA", str(home))
    monkeypatch.setenv("HOME", str(home))
    pages = [
        folder / "Metro_Callback_Timing.html",
        folder / "Metro_CPU_Usage_1_0_secs.html",
    ]
    caplog.set_level(logging.INFO, logger="ledfx.utils")

    effect = metro(loop, folder)
    assert update_config_in_thread(effect, {"capture": True})
    assert effect.graph_callbacks is not None
    assert effect.graph_cpu is not None
    for _ in range(3):
        effect.graph_callbacks.append_by_key("Render", 1.0)
        effect.graph_cpu.append_by_key("CPU 0", 5.0)
    assert update_config_in_thread(effect, {"capture": False})
    wait_for_the_work_on(loop)

    assert sorted(folder.iterdir()) == sorted(pages)
    for page in pages:
        assert "Bokeh" in page.read_text(encoding="utf-8")
        assert str(page) in caplog.text
    assert list(home.iterdir()) == []
    browser.assert_not_called()
