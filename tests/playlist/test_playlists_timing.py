import asyncio
import itertools
from collections.abc import Sequence
from types import SimpleNamespace

import pytest

from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx


class DummySceneManager:
    def __init__(self):
        self.activated = []

    def activate(self, scene_id, save_config_after=True):
        self.activated.append(scene_id)


class DummyCore:
    def __init__(self, tmpdir):
        self.config_dir = tmpdir
        fake = fake_ledfx({"playlists": {}, "scenes": {}})
        self.config = fake.config
        self.config_store = fake.config_store
        self.virtuals = fake.virtuals
        self.events = fake.events
        self.scenes = type(
            "S",
            (),
            {
                "scenes": {},
                "activated": [],
                "activate": lambda self, s: self.activated.append(s),
            },
        )()
        self.scenes = DummySceneManager()


@pytest.fixture
def never_the_same_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each shuffle of four items gives another order. A real one can give the
    same order again by chance, which looks as if there was no new shuffle."""
    orders = itertools.permutations(range(4))

    def another_order(_items: Sequence[int], _count: int) -> list[int]:
        return list(next(orders))

    monkeypatch.setattr("ledfx.playlists.random.sample", another_order)


@pytest.mark.asyncio
async def test_shuffle_per_cycle(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "Shuffle One",
        "mode": "shuffle",
        "items": [
            {"scene_id": "a"},
            {"scene_id": "b"},
            {"scene_id": "c"},
        ],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    # Give time for first activation
    await asyncio.sleep(0.1)
    state1 = await manager.get_state()
    order1 = state1.get("order")
    assert order1 is not None
    assert sorted(order1) == [0, 1, 2]

    # advance through cycle to force regeneration
    # advance by length to wrap the cycle
    for _ in range(len(order1)):
        await manager.next()
        await asyncio.sleep(0.05)

    state2 = await manager.get_state()
    order2 = state2.get("order")
    assert order2 is not None
    assert sorted(order2) == [0, 1, 2]
    # It's okay if shuffle repeats occasionally, but ensure order is a permutation
    assert len(set(order2)) == 3

    await manager.stop()


@pytest.mark.asyncio
@pytest.mark.usefixtures("never_the_same_order")
async def test_shuffle_regenerates_on_natural_cycle_completion(tmp_path):
    """Test that shuffle generates a new random order after completing a full
    cycle via natural timer progression (not manual next/prev)."""
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "Shuffle Two",
        "mode": "shuffle",
        "items": [
            {"scene_id": "a", "duration_ms": 500},
            {"scene_id": "b", "duration_ms": 500},
            {"scene_id": "c", "duration_ms": 500},
            {"scene_id": "d", "duration_ms": 500},
        ],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.05)
    state1 = await manager.get_state()
    order1 = state1.get("order")
    assert order1 is not None
    assert sorted(order1) == [0, 1, 2, 3]

    # Wait for one complete cycle (4 items × 500ms + buffer)
    await asyncio.sleep(2.2)

    # Get order after natural cycle completion
    state2 = await manager.get_state()
    order2 = state2.get("order")
    assert order2 is not None
    assert sorted(order2) == [0, 1, 2, 3]

    orders_seen = [tuple(order1), tuple(order2)]

    # Wait for 2 more cycles
    for _ in range(2):
        await asyncio.sleep(2.2)
        state = await manager.get_state()
        order = state.get("order")
        assert order is not None
        orders_seen.append(tuple(order))

    # Not 4: on a slow machine, a cycle may end after its order was read.
    unique_orders = set(orders_seen)
    assert len(unique_orders) >= 2, (
        f"Expected shuffle to generate different orders but got: {orders_seen}"
    )

    await manager.stop()


@pytest.mark.asyncio
@pytest.mark.usefixtures("never_the_same_order")
async def test_next_regenerates_shuffle_on_wrap(tmp_path):
    """Test that calling next() regenerates shuffle order when wrapping from
    last item back to first."""
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "Shuffle Three",
        "mode": "shuffle",
        "items": [
            {"scene_id": "a", "duration_ms": 500},
            {"scene_id": "b", "duration_ms": 500},
            {"scene_id": "c", "duration_ms": 500},
            {"scene_id": "d", "duration_ms": 500},
        ],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.05)
    state1 = await manager.get_state()
    order1 = state1.get("order")
    assert order1 is not None

    # Manually advance through all items using next()
    for _ in range(len(order1)):
        await manager.next()
        await asyncio.sleep(0.05)

    # After wrapping, we should have a new shuffle order
    state2 = await manager.get_state()
    order2 = state2.get("order")
    assert order2 is not None
    assert sorted(order2) == [0, 1, 2, 3]

    # Collect multiple samples to verify regeneration
    orders_seen = [tuple(order1), tuple(order2)]
    for _ in range(2):
        for _ in range(len(order2)):
            await manager.next()
            await asyncio.sleep(0.05)
        state = await manager.get_state()
        order = state.get("order")
        assert order is not None
        orders_seen.append(tuple(order))

    assert len(set(orders_seen)) == 4, (
        f"Expected next() to generate a new shuffle order each time but got: {orders_seen}"
    )

    await manager.stop()


@pytest.mark.asyncio
async def test_get_state_includes_timing_fields(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "T1",
        "items": [{"scene_id": "s1", "duration_ms": 700}],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    # The scene has not begun: its times are left out, not null.
    state = await manager.get_state()
    assert not {"effective_duration_ms", "remaining_ms"} & state.keys()
    await asyncio.sleep(0.05)
    state = await manager.get_state()
    assert "effective_duration_ms" in state
    assert "remaining_ms" in state
    # remaining should be <= effective
    assert state["remaining_ms"] <= state["effective_duration_ms"]
    await manager.stop()


@pytest.mark.asyncio
async def test_pause_sets_remaining_and_resume_uses_it(tmp_path):
    core = DummyCore(str(tmp_path))
    manager = PlaylistManager(core)

    playlist = {
        "name": "T2",
        "items": [{"scene_id": "sX", "duration_ms": 800}],
    }

    created = await manager.create_or_replace(playlist)
    playlist_id = created["id"]
    await manager.start(playlist_id)
    await asyncio.sleep(0.1)
    await manager.pause()
    state = await manager.get_state()
    assert "remaining_ms" in state
    rem = int(state["remaining_ms"])
    assert rem > 0
    # resume and ensure the item completes (activation list grows)
    before = list(core.scenes.activated)
    await manager.resume()
    await asyncio.sleep((rem / 1000.0) + 0.2)
    after = list(core.scenes.activated)
    assert len(after) >= len(before) + 1
    await manager.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["next", "restore"])
async def test_the_time_left_stands_still_while_paused(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the pause is not what ended the runner: after a skip, and
    after the silence scene brought a paused playlist back."""
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(
        "ledfx.playlists.time", SimpleNamespace(monotonic=lambda: clock.now)
    )
    items = [{"scene_id": s, "duration_ms": 60_000} for s in ("s1", "s2")]
    stored = {"a": {"id": "a", "name": "a", "items": items}}
    manager = PlaylistManager(fake_ledfx({"playlists": stored, "scenes": {}}))

    async def time_left(seconds_later: float) -> object:
        clock.now += seconds_later
        await asyncio.sleep(0)
        return (await manager.get_state())["remaining_ms"]

    await manager.start("a")
    assert await time_left(10) == 60_000  # the runner starts here
    assert await time_left(10) == 50_000
    await manager.pause()
    if command == "next":
        await manager.next()
        left = 60_000
    else:
        await manager.restore_checkpoint(manager.recovery_checkpoint())
        left = 50_000

    assert await time_left(5) == left
    assert await time_left(5) == left
    await manager.resume()
    assert await time_left(0) == left
    assert await time_left(5) == left - 5_000
    await manager.stop()
