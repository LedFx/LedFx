"""Metro's capture toggle runs inside Effect.update_config without deadlock."""

import threading
from unittest.mock import MagicMock

import pytest

from ledfx.effects.metro import MetroEffect
from ledfx.utils import Graph
from tests.test_utilities.fake_ledfx import fake_ledfx

# Long enough for a config update on a slow CI runner, short enough that a
# deadlocked update fails the test instead of hanging the suite.
UPDATE_TIMEOUT_SECONDS = 5


def update_config_in_thread(effect: MetroEffect, config: dict[str, bool]) -> bool:
    """Apply config on a worker thread; return whether it finished in time.

    A deadlocked worker never returns, so it is a daemon thread that the test
    abandons rather than joins forever.
    """
    worker = threading.Thread(target=effect.update_config, args=(config,), daemon=True)
    worker.start()
    worker.join(timeout=UPDATE_TIMEOUT_SECONDS)
    return not worker.is_alive()


@pytest.mark.timeout(UPDATE_TIMEOUT_SECONDS * 3)
def test_turning_capture_off_dumps_graphs_without_deadlock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # dump_graph writes an HTML file and opens a browser; record the calls.
    dump_graph = MagicMock()
    monkeypatch.setattr(Graph, "dump_graph", dump_graph)
    effect = MetroEffect(fake_ledfx(), MetroEffect.config_model().model_validate({}))

    assert update_config_in_thread(effect, {"capture": True})
    assert effect.graph_callbacks is not None
    assert effect.graph_cpu is not None

    finished = update_config_in_thread(effect, {"capture": False})

    assert finished, "update_config deadlocked on the effect's own lock"
    assert effect.graph_callbacks is None
    assert effect.graph_cpu is None
    # Both graphs were dumped: the callback timings and the CPU usage.
    assert dump_graph.call_count == 2
    # The update released the effect's lock, so a render could run now.
    assert effect.lock.acquire(blocking=False)
    effect.lock.release()
