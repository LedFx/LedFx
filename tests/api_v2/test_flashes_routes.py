"""/api/v2/flashes: a colour over what the lights show, for a moment or as long as
somebody holds it."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TypedDict
from unittest.mock import MagicMock

import numpy as np
import pytest
from typing_extensions import override

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import OneshotParams
from ledfx.devices import Device
from ledfx.effects.oneshots import oneshot
from ledfx.virtuals import SegmentPixels, Virtual
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    NO_VIRTUAL,
    Client,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

PATH = "/api/v2/flashes"
GONE = "fls_0000000000"
RED = [255.0, 0.0, 0.0]
BLUE = [0.0, 0.0, 255.0]
BLACK = [0.0, 0.0, 0.0]


class FlashJson(TypedDict):
    id: str
    color: str
    brightness: float
    virtual_ids: list[str]
    ends_at: str


@dataclass
class Clock:
    """What a flash takes for the time, in seconds."""

    now: float = 1000.0
    # How much goes by each time somebody looks at it.
    tick: float = 0.0

    def look(self) -> float:
        now = self.now
        self.now += self.tick
        return now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    timer = SimpleNamespace(default_timer=clock.look)
    monkeypatch.setattr(oneshot, "timeit", timer)
    return clock


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch, IDS)


@pytest.fixture
async def client(v2_client: Client) -> Client:
    """With the lights bird and matrix on, and the others off."""
    for virtual_id in (IDS.bird, IDS.matrix):
        path = f"{V}/{virtual_id}/effect"
        assert (await v2_client.put(path, json={"type": "rainbow"})).status == 200
    return v2_client


async def flash(client: Client, **body: object) -> FlashJson:
    resp = await client.post(PATH, json=body)
    assert resp.status == 201, await resp.text()
    return await resp.json()


async def renew(client: Client, flash_id: str, hold_ms: float) -> FlashJson:
    resp = await client.patch(f"{PATH}/{flash_id}", json={"hold_ms": hold_ms})
    assert resp.status == 200, await resp.text()
    return await resp.json()


def shown(client: Client, virtual_id: str = IDS.bird) -> list[float]:
    """The colour that a light sends for a black frame of its effect."""
    virtual = core_of(client).virtuals.get_or_raise(VirtualIdStr(virtual_id))
    sent: list[SegmentPixels] = []

    def send(_device: Device, data: list[SegmentPixels]) -> None:
        sent.extend(data)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(virtual, "_send_to_device", send)
        virtual.flush(np.zeros((virtual.effective_pixel_count, 3)))
    return sent[0][0][0].tolist()


async def test_a_flash_covers_the_effects_of_all_lights_that_are_on(
    client: Client, clock: Clock
) -> None:
    before = datetime.now(UTC)
    made = await flash(client, color="red", hold_ms=500, fade_ms=1000)
    assert (made["color"], made["brightness"]) == ("#ff0000", 1.0)
    assert set(made["virtual_ids"]) == {IDS.bird, IDS.matrix}
    ends_in = datetime.fromisoformat(made["ends_at"]) - before
    assert timedelta(seconds=1.5) <= ends_in < timedelta(seconds=10)

    assert shown(client) == shown(client, IDS.matrix) == RED
    clock.now += 1.0
    assert shown(client) == [127.5, 0.0, 0.0]
    clock.now += 0.6
    assert shown(client) == BLACK


async def test_a_flash_on_chosen_lights(client: Client) -> None:
    ids = [IDS.matrix, IDS.matrix, IDS.empty]
    made = await flash(client, color="red", hold_ms=500, virtual_ids=ids)
    # The one that is off can't show it.
    assert made["virtual_ids"] == [IDS.matrix]
    assert shown(client) == BLACK
    assert shown(client, IDS.matrix) == RED


async def test_a_flash_lasts_as_long_as_it_is_renewed(
    client: Client, clock: Clock
) -> None:
    held = await flash(client, color="red", hold_ms=2000)
    for _second in range(5):
        clock.now += 1.0
        assert (await renew(client, held["id"], 2000))["id"] == held["id"]
    clock.now += 1.9
    assert shown(client) == RED
    # The phone is gone.
    clock.now += 0.2
    assert shown(client) == BLACK
    resp = await client.patch(f"{PATH}/{held['id']}", json={"hold_ms": 2000})
    await expect_problem(resp, 404, "not-found")
    assert shown(client) == BLACK


async def test_no_time_left_to_hold_lets_a_flash_fade_out(
    client: Client, clock: Clock
) -> None:
    held = await flash(client, color="red", hold_ms=2000, fade_ms=1000)
    clock.now += 1.0
    await renew(client, held["id"], 0)
    clock.now += 0.5
    assert shown(client) == [127.5, 0.0, 0.0]


async def test_a_flash_let_go_while_it_comes_up_fades_from_there(
    client: Client, clock: Clock
) -> None:
    held = await flash(client, color="red", ramp_ms=2000, hold_ms=5000, fade_ms=1000)
    clock.now += 1.0
    before = datetime.now(UTC)
    ends_at = (await renew(client, held["id"], 0))["ends_at"]
    # Half of the colour takes half of the fade.
    assert datetime.fromisoformat(ends_at) - before < timedelta(seconds=0.9)
    assert shown(client) == [127.5, 0.0, 0.0]
    clock.now += 0.25
    assert shown(client) == [63.75, 0.0, 0.0]
    clock.now += 0.3
    assert shown(client) == BLACK
    resp = await client.patch(f"{PATH}/{held['id']}", json={"hold_ms": 2000})
    await expect_problem(resp, 404, "not-found")


async def test_letting_a_flash_go_twice_changes_nothing(
    client: Client, clock: Clock
) -> None:
    held = await flash(client, color="red", hold_ms=2000, fade_ms=1000)
    await renew(client, held["id"], 0)
    clock.now += 0.5
    await renew(client, held["id"], 0)
    assert shown(client) == [127.5, 0.0, 0.0]
    clock.now += 0.25
    assert shown(client) == [63.75, 0.0, 0.0]
    clock.now += 0.3
    assert shown(client) == BLACK


@pytest.mark.parametrize(
    ("ramp_ms", "to_full"), [(4000, 2.0), (0, 0.5)], ids=["ramp", "no ramp"]
)
async def test_a_flash_held_again_while_it_fades_comes_up_from_there(
    client: Client, clock: Clock, ramp_ms: int, to_full: float
) -> None:
    """As fast as its ramp, or as its fade when it has no ramp."""
    held = await flash(client, color="red", ramp_ms=ramp_ms, hold_ms=2000, fade_ms=1000)
    clock.now += ramp_ms / 1000 + 2.5
    assert shown(client) == [127.5, 0.0, 0.0]
    await renew(client, held["id"], 3000)
    assert shown(client) == [127.5, 0.0, 0.0]
    clock.now += to_full / 2
    assert shown(client) == [191.25, 0.0, 0.0]
    clock.now += to_full / 2
    assert shown(client) == RED
    # The three seconds count from when it was held, not from when it was up.
    clock.now += 3.0 - to_full
    assert shown(client) == RED
    clock.now += 0.5
    assert shown(client) == [127.5, 0.0, 0.0]


async def test_a_flash_that_is_renewed_early_still_comes_up_slowly(
    client: Client, clock: Clock
) -> None:
    held = await flash(client, color="red", ramp_ms=1000, hold_ms=2000)
    clock.now += 0.25
    await renew(client, held["id"], 500)
    clock.now += 0.25
    assert shown(client) == [127.5, 0.0, 0.0]
    clock.now += 0.5
    assert shown(client) == RED
    clock.now += 0.1
    assert shown(client) == BLACK


async def test_of_two_flashes_the_latest_shows_and_the_first_comes_back(
    client: Client, clock: Clock
) -> None:
    first = await flash(client, color="red", hold_ms=5000)
    second = await flash(client, color="blue", hold_ms=5000)
    assert shown(client) == BLUE
    # Renewing the first doesn't bring it to the front.
    await renew(client, first["id"], 5000)
    assert shown(client) == BLUE

    assert (await client.delete(f"{PATH}/{second['id']}")).status == 204
    assert shown(client) == RED

    await flash(client, color="blue", hold_ms=1000)
    assert shown(client) == BLUE
    clock.now += 1.5
    assert shown(client) == RED


async def test_ending_a_flash_ends_only_that_one_and_can_be_repeated(
    client: Client, clock: Clock
) -> None:
    first = await flash(client, color="red", hold_ms=5000)
    await flash(client, color="blue", hold_ms=1000)
    for flash_id in (first["id"], first["id"], GONE):
        assert (await client.delete(f"{PATH}/{flash_id}")).status == 204
    assert shown(client) == BLUE
    clock.now += 1.5
    assert shown(client) == BLACK
    resp = await client.patch(f"{PATH}/{first['id']}", json={"hold_ms": 1})
    await expect_problem(resp, 404, "not-found")


async def test_ending_all_flashes(client: Client) -> None:
    held = await flash(client, color="red", hold_ms=5000)
    # One of v1 too.
    white = OneshotParams(hold_ms=5000)
    core_of(client).virtuals.oneshot(VirtualIdStr(IDS.matrix), white)
    await flash(client, color="blue", hold_ms=5000, virtual_ids=[IDS.matrix])
    for _twice in range(2):
        assert (await client.delete(PATH)).status == 204
        assert shown(client) == shown(client, IDS.matrix) == BLACK
    resp = await client.patch(f"{PATH}/{held['id']}", json={"hold_ms": 5000})
    await expect_problem(resp, 404, "not-found")


async def test_v1_ends_a_flash_on_one_light_only(client: Client, clock: Clock) -> None:
    held = await flash(client, color="red", hold_ms=60_000)
    core_of(client).virtuals.clear_oneshots(VirtualIdStr(IDS.bird))
    # Another flash meanwhile doesn't make LedFx forget this one.
    await flash(client, hold_ms=0, virtual_ids=[IDS.bird])
    before = datetime.now(UTC)
    renewed = await renew(client, held["id"], 1000)
    ends_in = datetime.fromisoformat(renewed["ends_at"]) - before
    assert ends_in < timedelta(seconds=30)
    clock.now += 0.5
    assert shown(client) == BLACK
    assert shown(client, IDS.matrix) == RED


async def test_a_flash_that_v1_ended_everywhere_is_over(client: Client) -> None:
    held = await flash(client, color="red", hold_ms=5000)
    core_of(client).virtuals.clear_oneshots(None)
    resp = await client.patch(f"{PATH}/{held['id']}", json={"hold_ms": 5000})
    body = await expect_problem(resp, 404, "not-found")
    assert body["message"]["key"] == "flash_not_found"


async def test_a_flash_is_renewed_on_all_of_its_lights_or_on_none(
    client: Client, clock: Clock
) -> None:
    """Also at the very moment it ends."""
    held = await flash(client, color="red", hold_ms=2000)
    clock.now += 2.0
    clock.tick = 0.001
    await renew(client, held["id"], 2000)
    clock.tick = 0.0
    assert shown(client) == shown(client, IDS.matrix) == RED


async def test_a_flash_as_bright_as_asked_and_white_by_default(client: Client) -> None:
    made = await flash(client, hold_ms=5000, brightness=0.5)
    assert (made["color"], made["brightness"]) == ("#ffffff", 0.5)
    assert shown(client) == [127.5, 127.5, 127.5]


async def test_a_flash_goes_on_when_one_of_its_lights_is_deleted(
    client: Client,
) -> None:
    held = await flash(client, color="red", hold_ms=5000)
    assert (await client.delete(BIRD)).status == 204
    await renew(client, held["id"], 5000)
    assert shown(client, IDS.matrix) == RED


async def test_a_flash_that_no_light_can_show_is_refused(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    resp = await client.post(PATH, json={"virtual_ids": [IDS.empty]})
    body = await expect_problem(resp, 409, "conflict")
    assert body["detail"] == "No light is on that could flash."
    assert body["message"] == {"key": "no_light_on_to_flash", "params": {}}

    monkeypatch.setattr("ledfx.virtuals.MAX_ONESHOTS_PER_VIRTUAL", 2)
    for _ in range(2):
        await flash(client, hold_ms=5000, virtual_ids=[IDS.bird])
    resp = await client.post(PATH, json={"hold_ms": 5000, "virtual_ids": [IDS.bird]})
    body = await expect_problem(resp, 409, "conflict")
    assert body["detail"] == "No light has room for another flash."
    assert body["message"] == {"key": "no_light_free_for_flash", "params": {}}
    # Flashing all of them passes over the full one.
    assert (await flash(client, hold_ms=5000))["virtual_ids"] == [IDS.matrix]


async def test_an_unknown_light_is_refused_before_any_flashes(client: Client) -> None:
    ids = [IDS.bird, NO_VIRTUAL]
    resp = await client.post(PATH, json={"hold_ms": 5000, "virtual_ids": ids})
    await expect_problem(resp, 404, "not-found")
    assert shown(client) == BLACK


async def test_a_flash_takes_the_lights_back_and_so_does_holding_it(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The silence may let go of the lights while somebody holds a flash."""
    asked = MagicMock()
    monkeypatch.setattr(core_of(client).virtuals, "ask_for_light", asked)
    held = await flash(client, hold_ms=5000)
    asked.assert_called_once_with()
    await renew(client, held["id"], 5000)
    assert asked.call_count == 2
    # Letting it go asks for nothing.
    await renew(client, held["id"], 0)
    assert asked.call_count == 2


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", f"{V}/clear-effects", {"virtual_ids": [IDS.bird]}),
        ("DELETE", BIRD, None),
    ],
)
async def test_a_light_that_stops_under_a_flash_goes_black(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict[str, object] | None,
) -> None:
    """It sends nothing after that frame, so it would stay in the colour."""
    held = await flash(client, color="red", hold_ms=5000)
    assert shown(client) == RED
    bird = core_of(client).virtuals.get_or_raise(VirtualIdStr(IDS.bird))
    sent: list[list[float]] = []

    def send(_device: Device, data: list[SegmentPixels]) -> None:
        sent.append(data[0][0][0].tolist())

    monkeypatch.setattr(bird, "_send_to_device", send)
    assert (await client.request(method, path, json=body)).status == 204
    assert sent[-1] == BLACK
    # On the other light it goes on.
    await renew(client, held["id"], 5000)
    assert shown(client, IDS.matrix) == RED


async def test_a_flash_is_over_when_its_only_light_stops(client: Client) -> None:
    held = await flash(client, hold_ms=5000, virtual_ids=[IDS.bird])
    clear = {"virtual_ids": [IDS.bird]}
    assert (await client.post(f"{V}/clear-effects", json=clear)).status == 204
    resp = await client.patch(f"{PATH}/{held['id']}", json={"hold_ms": 5000})
    await expect_problem(resp, 404, "not-found")


async def test_a_forced_colour_goes_below_a_flash(client: Client) -> None:
    held = await flash(client, color="red", hold_ms=5000, brightness=0.5)
    resp = await client.post(f"{BIRD}/force-color", json={"color": "blue"})
    assert resp.status == 204, await resp.text()
    assert shown(client) == [127.5, 0.0, 0.0]
    assert (await client.delete(f"{PATH}/{held['id']}")).status == 204


async def test_ending_all_flashes_misses_none_that_a_frame_drops_meanwhile(
    client: Client,
) -> None:
    bird = core_of(client).virtuals.get_or_raise(VirtualIdStr(IDS.bird))

    class DroppedAtOnce(oneshot.Flash):
        """As when the drawing thread sees at once that it has ended."""

        @property
        @override
        def active(self) -> bool:
            return self._active

        @active.setter
        @override
        def active(self, active: bool) -> None:
            self._active = active
            bird.oneshots.remove(self)

    running = [DroppedAtOnce([255, 0, 0], 0, 5000, 0, 1) for _ in range(4)]
    for each in running:
        assert bird.add_oneshot(each)
    assert (await client.delete(PATH)).status == 204
    assert not any(each.active for each in running)


def test_a_frame_has_one_moment_of_a_flash() -> None:
    """The event loop may change how much it covers while a frame is drawn."""

    class Changing(oneshot.Flash):
        read = 0

        @property
        @override
        def _weight(self) -> float:
            self.read += 1
            return self.read % 2

        @_weight.setter
        @override
        def _weight(self, weight: float) -> None: ...

    pixels = np.full((1, 3), 255.0)
    Changing([255, 0, 0], 0, 5000, 0, 1).apply(pixels, 0, 0)
    assert pixels[0].tolist() == RED


async def test_flashes_work_in_safe_mode(client: Client) -> None:
    enter_safe_mode(core_of(client))
    held = await flash(client, hold_ms=5000)
    await renew(client, held["id"], 5000)
    assert (await client.delete(f"{PATH}/{held['id']}")).status == 204
    assert (await client.delete(PATH)).status == 204


async def test_flashes_that_ended_are_forgotten(client: Client, clock: Clock) -> None:
    """Also those of lights that draw nothing, as nothing else drops them."""
    for _ in range(3):
        await flash(client, hold_ms=100)
        clock.now += 1.0
    await flash(client, hold_ms=100)
    core = core_of(client)
    assert len(core.flashes._running) == 1
    virtual: Virtual = core.virtuals.get_or_raise(VirtualIdStr(IDS.bird))
    assert len(virtual.oneshots) == 1


@pytest.mark.parametrize(
    ("method", "path", "body", "field"),
    [
        ("POST", PATH, {"ramp_ms": 60001}, "ramp_ms"),
        ("POST", PATH, {"brightness": 1.5}, "brightness"),
        ("POST", PATH, {"virtual_ids": []}, "virtual_ids"),
        ("PATCH", f"{PATH}/{GONE}", {}, "hold_ms"),
        ("PATCH", f"{PATH}/{GONE}", {"hold_ms": 60001}, "hold_ms"),
    ],
)
async def test_a_bad_body_is_refused_at_the_field(
    client: Client, method: str, path: str, body: dict[str, object], field: str
) -> None:
    resp = await client.request(method, path, json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"][:2] == ["body", field]
