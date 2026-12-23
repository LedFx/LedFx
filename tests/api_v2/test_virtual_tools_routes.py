"""/api/v2 bulk actions and virtual tools over a real VirtualManager,
and the /virtuals/oneshot route precedence."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects import DummyEffect
from ledfx.effects.oneshots.oneshot import Flash
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    NO_DEVICE,
    NO_VIRTUAL,
    Client,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.virtuals_core import (
    enter_safe_mode,
    running_core,
)


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch, IDS)


def _running(client: Client, virtual_id: str) -> str:
    effect = (
        core_of(client).virtuals.get_or_raise(VirtualIdStr(virtual_id)).active_effect
    )
    return "" if effect is None or isinstance(effect, DummyEffect) else effect.type


def _flashes(client: Client, virtual_id: str) -> int:
    virtual = core_of(client).virtuals.get_or_raise(VirtualIdStr(virtual_id))
    return sum(isinstance(o, Flash) and o.active for o in virtual.oneshots)


async def _start(client: Client, virtual_id: str, type_id: str = "rainbow") -> None:
    path = f"{V}/{virtual_id}/effect"
    resp = await client.put(path, json={"type": type_id})
    assert resp.status == 200, await resp.text()


async def test_clear_effects(v2_client: Client) -> None:
    await _start(v2_client, IDS.bird)
    await _start(v2_client, IDS.matrix)
    resp = await v2_client.post(
        f"{V}/clear-effects", json={"virtual_ids": [IDS.matrix]}
    )
    assert resp.status == 204
    assert (_running(v2_client, IDS.bird), _running(v2_client, IDS.matrix)) == (
        "rainbow",
        "",
    )
    assert (await v2_client.post(f"{V}/clear-effects", json={})).status == 204
    assert _running(v2_client, IDS.bird) == ""


async def test_unknown_ids_are_named(v2_client: Client) -> None:
    resp = await v2_client.post(
        f"{V}/clear-effects",
        json={"virtual_ids": [IDS.bird, NO_VIRTUAL, "vrt_sp00k00000", NO_VIRTUAL]},
    )
    body = await expect_problem(resp, 404, "not-found")
    assert body["detail"] == ("Lights not found: 'vrt_gh0st00000', 'vrt_sp00k00000'")
    resp = await v2_client.post(
        f"{V}/apply-config",
        json={
            "brightness": 0.5,
            "virtual_ids": [NO_VIRTUAL, "vrt_sp00k00000", NO_VIRTUAL],
        },
    )
    body = await expect_problem(resp, 404, "not-found")
    assert body["detail"] == ("Lights not found: 'vrt_gh0st00000', 'vrt_sp00k00000'")


async def test_apply_config(v2_client: Client) -> None:
    await _start(v2_client, IDS.bird)
    resp = await v2_client.post(f"{V}/apply-config", json={"brightness": 0.5})
    assert resp.status == 200
    assert await resp.json() == {"updated": 1, "skipped": 0, "failed": 0}
    effect = await (await v2_client.get(f"{BIRD}/effect")).json()
    assert effect["config"]["brightness"] == 0.5
    await expect_problem(
        await v2_client.post(f"{V}/apply-config", json={}), 422, "validation"
    )


async def test_apply_config_counts_a_refusing_effect_as_failed(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _start(v2_client, IDS.bird)
    await _start(v2_client, IDS.matrix, "single_color")
    effect = (
        core_of(v2_client).virtuals.get_or_raise(VirtualIdStr(IDS.matrix)).active_effect
    )
    assert effect is not None

    def refuse(config: object) -> None:
        raise ValueError("refused")

    monkeypatch.setattr(effect, "update_config", refuse)
    resp = await v2_client.post(f"{V}/apply-config", json={"gradient": "Rainbow"})
    assert resp.status == 200
    assert await resp.json() == {"updated": 0, "skipped": 1, "failed": 1}


async def test_apply_config_answers_500_for_a_real_error(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _start(v2_client, IDS.bird)
    effect = core_of(v2_client).virtuals.get_or_raise(VirtualIdStr(IDS.bird))
    effect = effect.active_effect
    assert effect is not None

    def bug(config: object) -> None:
        raise TypeError("bug")

    monkeypatch.setattr(effect, "update_config", bug)
    resp = await v2_client.post(f"{V}/apply-config", json={"brightness": 0.5})
    assert resp.status == 500


async def test_set_effect_on_virtuals(v2_client: Client) -> None:
    resp = await v2_client.post(
        f"{V}/set-effect",
        json={
            "type": "rainbow",
            "config": {"speed": 2.0},
            "virtual_ids": [IDS.bird, IDS.empty],
        },
    )
    assert resp.status == 200
    assert await resp.json() == {
        "applied": 1,
        "blocked": 0,
        "failed": 1,
        "switched_off": [],
    }
    assert _running(v2_client, IDS.bird) == "rainbow"
    resp = await v2_client.post(f"{V}/set-effect", json={"type": "gone"})
    body = await expect_problem(resp, 422, "validation")
    assert body["detail"] == "Unknown effect type: gone"
    # "2" passes the manager's lenient create but not strict validation, so
    # only the route's up-front check refuses it.
    resp = await v2_client.post(
        f"{V}/set-effect",
        json={"type": "rainbow", "config": {"speed": "2"}, "virtual_ids": [IDS.mirror]},
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "speed"]
    assert _running(v2_client, IDS.mirror) == ""


async def test_set_effect_refuses_a_setting_naming_a_missing_virtual(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(
        f"{V}/set-effect",
        json={
            "type": "blender",
            "config": {"mask": "ghost"},
            "virtual_ids": [IDS.matrix],
        },
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "config", "mask"]
    assert _running(v2_client, IDS.matrix) == ""


async def test_a_repeated_id_is_applied_once(v2_client: Client) -> None:
    resp = await v2_client.post(
        f"{V}/set-effect", json={"type": "rainbow", "virtual_ids": [IDS.bird] * 5}
    )
    assert await resp.json() == {
        "applied": 1,
        "blocked": 0,
        "failed": 0,
        "switched_off": [],
    }


async def test_set_effect_on_an_unknown_virtual_is_a_404(v2_client: Client) -> None:
    resp = await v2_client.post(
        f"{V}/set-effect",
        json={"type": "rainbow", "virtual_ids": [IDS.bird, NO_VIRTUAL]},
    )
    body = await expect_problem(resp, 404, "not-found")
    assert body["detail"] == f"Light '{NO_VIRTUAL}' not found"
    assert _running(v2_client, IDS.bird) == ""  # nothing ran before the refusal


async def test_oneshot_on_one_virtual(v2_client: Client) -> None:
    resp = await v2_client.post(
        f"{BIRD}/oneshot", json={"color": "blue", "hold_ms": 500}
    )
    body = await expect_problem(resp, 409, "conflict")
    assert body["detail"] == '"dj bird" is not active'
    await _start(v2_client, IDS.bird)
    assert (await v2_client.post(f"{BIRD}/oneshot", json={})).status == 204
    assert _flashes(v2_client, IDS.bird) == 1
    assert (await v2_client.delete(f"{BIRD}/oneshot")).status == 204
    assert _flashes(v2_client, IDS.bird) == 0
    await expect_problem(
        await v2_client.post(f"{V}/{NO_VIRTUAL}/oneshot", json={}), 404, "not-found"
    )
    resp = await v2_client.post(f"{BIRD}/oneshot", json={"ramp_ms": 60001})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "ramp_ms"]


async def test_a_full_virtual_refuses_another_oneshot(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.virtuals.MAX_ONESHOTS_PER_VIRTUAL", 2)
    await _start(v2_client, IDS.bird)
    long_flash = {"hold_ms": 60000}
    for _ in range(2):
        resp = await v2_client.post(f"{BIRD}/oneshot", json=long_flash)
        assert resp.status == 204
    resp = await v2_client.post(f"{BIRD}/oneshot", json=long_flash)
    body = await expect_problem(resp, 409, "conflict")
    assert body["detail"] == '"dj bird" already runs 2 flashes'
    # Flashing every virtual passes a full one over.
    assert (await v2_client.post(f"{V}/oneshot", json=long_flash)).status == 204
    assert _flashes(v2_client, IDS.bird) == 2


async def test_oneshot_on_every_virtual(v2_client: Client) -> None:
    await _start(v2_client, IDS.bird)
    assert (await v2_client.post(f"{V}/oneshot", json={"color": "red"})).status == 204
    assert _flashes(v2_client, IDS.bird) == 1
    assert (await v2_client.delete(f"{V}/oneshot")).status == 204
    assert _flashes(v2_client, IDS.bird) == 0


async def test_an_action_is_not_an_id(v2_client: Client) -> None:
    """DELETE /virtuals/oneshot is the collection-wide action. No virtual can
    have that id, whatever its name."""
    await expect_problem(await v2_client.get(f"{V}/oneshot"), 422, "validation")
    resp = await v2_client.post(V, json={"config": {"name": "oneshot"}})
    assert resp.status == 201


async def test_force_color(v2_client: Client) -> None:
    await _start(v2_client, IDS.bird)
    assert (
        await v2_client.post(f"{BIRD}/force-color", json={"color": "red"})
    ).status == 204
    frame = (
        core_of(v2_client).virtuals.get_or_raise(VirtualIdStr(IDS.bird)).assembled_frame
    )
    assert frame[0].tolist() == [255.0, 0.0, 0.0]
    assert (
        await v2_client.post(f"{V}/force-color", json={"color": "blue"})
    ).status == 204
    virtuals = core_of(v2_client).virtuals
    matrix = virtuals.get_or_raise(VirtualIdStr(IDS.matrix)).assembled_frame
    assert matrix[0].tolist() == [0.0, 0.0, 255.0]
    # Only a device's own virtual is filled; dj bird keeps its red.
    bird = virtuals.get_or_raise(VirtualIdStr(IDS.bird)).assembled_frame
    assert bird[0].tolist() == [255.0, 0.0, 0.0]
    resp = await v2_client.post(f"{BIRD}/force-color", json={"color": "notacolor"})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "color"]


HIGHLIGHT = {"device_id": IDS.strip, "start": 0, "end": 9}


async def test_calibration_and_highlight(v2_client: Client) -> None:
    bird = core_of(v2_client).virtuals.get_or_raise(VirtualIdStr(IDS.bird))
    resp = await v2_client.put(f"{BIRD}/highlight", json=HIGHLIGHT)
    body = await expect_problem(resp, 409, "conflict")
    assert "not in calibration mode" in str(body["detail"])
    resp = await v2_client.put(
        f"{V}/{NO_VIRTUAL}/highlight", json={**HIGHLIGHT, "device_id": NO_DEVICE}
    )
    await expect_problem(resp, 404, "not-found")
    assert (
        await v2_client.put(f"{BIRD}/calibration", json={"enabled": True})
    ).status == 204
    assert (await v2_client.put(f"{BIRD}/highlight", json=HIGHLIGHT)).status == 204
    assert bird._hl_step == 1
    resp = await v2_client.put(f"{BIRD}/highlight", json={**HIGHLIGHT, "invert": True})
    assert resp.status == 204
    assert bird._hl_step == -1
    resp = await v2_client.put(
        f"{BIRD}/highlight", json={**HIGHLIGHT, "device_id": NO_DEVICE}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["detail"] == f"No device has the id '{NO_DEVICE}'"
    assert body["errors"][0]["loc"] == ["body", "device_id"]
    resp = await v2_client.put(f"{BIRD}/highlight", json={**HIGHLIGHT, "end": 99})
    body = await expect_problem(resp, 422, "validation")
    assert body["detail"] == "end must be within the device's pixels 0..49"
    assert body["errors"][0]["loc"] == ["body", "end"]
    resp = await v2_client.put(f"{BIRD}/highlight", json={**HIGHLIGHT, "start": 60})
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "start"]
    resp = await v2_client.put(
        f"{BIRD}/highlight", json={**HIGHLIGHT, "start": 5, "end": 2}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "start"]
    assert (await v2_client.delete(f"{BIRD}/highlight")).status == 204
    assert not bird._hl_state
    # A refused PUT changes nothing: the cleared highlight stays off.
    resp = await v2_client.put(
        f"{BIRD}/highlight", json={**HIGHLIGHT, "device_id": NO_DEVICE}
    )
    await expect_problem(resp, 422, "validation")
    assert not bird._hl_state
    # DELETE is idempotent, and turning calibration off forgets the highlight.
    assert (await v2_client.put(f"{BIRD}/highlight", json=HIGHLIGHT)).status == 204
    assert bird._hl_state
    assert (
        await v2_client.put(f"{BIRD}/calibration", json={"enabled": False})
    ).status == 204
    assert not bird._hl_state
    assert (await v2_client.delete(f"{BIRD}/highlight")).status == 204
    assert (
        await v2_client.put(f"{BIRD}/calibration", json={"enabled": True})
    ).status == 204
    assert not bird._hl_state


async def test_calibration_ends_by_itself(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.loop = asyncio.get_running_loop()
    bird = core.virtuals.get_or_raise(VirtualIdStr(IDS.bird))
    resp = await v2_client.put(
        f"{BIRD}/calibration", json={"enabled": True, "duration_s": 1}
    )
    assert resp.status == 204, await resp.text()
    assert (await v2_client.put(f"{BIRD}/highlight", json=HIGHLIGHT)).status == 204
    await asyncio.sleep(0.6)
    # Sent again, it runs for another second, and keeps the highlight.
    await v2_client.put(f"{BIRD}/calibration", json={"enabled": True, "duration_s": 1})
    await asyncio.sleep(0.6)
    assert bird.calibrating
    assert bird._hl_state

    await asyncio.sleep(0.5)

    assert not bird.calibrating
    assert not bird._hl_state


@pytest.mark.parametrize(
    ("body", "ends_after"),
    [({"enabled": True}, 60.0), ({"enabled": True, "duration_s": 3600}, 3600.0)],
)
async def test_how_long_calibration_runs(
    v2_client: Client,
    body: dict[str, bool | int],
    ends_after: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = core_of(v2_client)
    core.loop = asyncio.get_running_loop()
    bird = core.virtuals.get_or_raise(VirtualIdStr(IDS.bird))
    timers = MagicMock(wraps=core.loop.call_later)
    monkeypatch.setattr(core.loop, "call_later", timers)

    assert (await v2_client.put(f"{BIRD}/calibration", json=body)).status == 204

    ends = [
        c.args[0] for c in timers.call_args_list if c.args[1] == bird.set_calibration
    ]
    assert ends == [ends_after]


@pytest.mark.parametrize("duration_s", [0, 0.5, 3601, None])
async def test_calibration_refuses_a_duration_out_of_range(
    v2_client: Client, duration_s: float | None
) -> None:
    resp = await v2_client.put(
        f"{BIRD}/calibration", json={"enabled": True, "duration_s": duration_s}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "duration_s"]


async def test_set_effect_answers_an_unknown_id_before_an_unknown_type(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(
        f"{V}/set-effect", json={"type": "nope", "virtual_ids": [NO_VIRTUAL]}
    )
    body = await expect_problem(resp, 404, "not-found")
    assert NO_VIRTUAL in body["detail"]


async def test_a_gap_has_no_pixels_to_highlight(v2_client: Client) -> None:
    assert (
        await v2_client.put(f"{BIRD}/calibration", json={"enabled": True})
    ).status == 204
    resp = await v2_client.put(
        f"{BIRD}/highlight", json={"device_id": "gap", "start": 0, "end": 9}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "device_id"]


async def test_copy_effect(v2_client: Client) -> None:
    resp = await v2_client.post(
        f"{V}/{NO_VIRTUAL}/copy-effect", json={"targets": [NO_VIRTUAL]}
    )
    await expect_problem(resp, 404, "not-found")
    # An unknown target is a 404 even when the source runs nothing.
    resp = await v2_client.post(f"{BIRD}/copy-effect", json={"targets": [NO_VIRTUAL]})
    await expect_problem(resp, 404, "not-found")
    resp = await v2_client.post(f"{BIRD}/copy-effect", json={"targets": [IDS.mirror]})
    await expect_problem(resp, 409, "conflict")
    await _start(v2_client, IDS.bird)
    resp = await v2_client.post(f"{BIRD}/copy-effect", json={"targets": [IDS.mirror]})
    assert resp.status == 200
    assert (await resp.json())["not_set"] == []
    assert _running(v2_client, IDS.mirror) == "rainbow"
    # An unknown target is a 404 and nothing is copied, even to the known ones.
    resp = await v2_client.post(
        f"{BIRD}/copy-effect", json={"targets": [IDS.matrix, NO_VIRTUAL]}
    )
    await expect_problem(resp, 404, "not-found")
    assert _running(v2_client, IDS.matrix) == ""
    # mirror already runs the copy from before: stop it, so that only a new
    # copy can bring the effect back.
    assert (await v2_client.delete(f"{V}/{IDS.mirror}/effect")).status == 204
    assert _running(v2_client, IDS.mirror) == ""
    resp = await v2_client.post(
        f"{BIRD}/copy-effect", json={"targets": [IDS.empty, IDS.mirror]}
    )
    assert resp.status == 200
    [refused] = (await resp.json())["not_set"]
    assert refused["virtual_id"] == IDS.empty
    assert refused["reason"] == "This light has no part on a device, so it can't run."
    assert _running(v2_client, IDS.mirror) == "rainbow"
    # The answer says why too when no target takes it.
    resp = await v2_client.post(f"{BIRD}/copy-effect", json={"targets": [IDS.empty]})
    assert resp.status == 200
    assert await resp.json() == {"not_set": [refused], "switched_off": []}


async def test_an_effect_that_fades_out_is_not_copied(v2_client: Client) -> None:
    await _start(v2_client, IDS.bird)
    assert (await v2_client.delete(f"{BIRD}/effect")).status == 204
    resp = await v2_client.post(f"{BIRD}/copy-effect", json={"targets": [IDS.mirror]})
    await expect_problem(resp, 409, "conflict")
    assert _running(v2_client, IDS.mirror) == ""


async def test_safe_mode(v2_client: Client) -> None:
    """Saved changes are refused; runtime tools still work."""
    await _start(v2_client, IDS.bird)
    core = core_of(v2_client)
    enter_safe_mode(core)
    before = core.config.model_dump()
    saved: list[tuple[str, dict[str, object]]] = [
        (f"{V}/apply-config", {"brightness": 0.5}),
        (f"{V}/set-effect", {"type": "single_color"}),
        (f"{BIRD}/copy-effect", {"targets": [IDS.mirror]}),
        # Before an unknown id, too.
        (f"{V}/apply-config", {"brightness": 0.5, "virtual_ids": [NO_VIRTUAL]}),
        (f"{V}/set-effect", {"type": "single_color", "virtual_ids": [NO_VIRTUAL]}),
        (f"{BIRD}/copy-effect", {"targets": [NO_VIRTUAL]}),
    ]
    for path, body in saved:
        await expect_problem(await v2_client.post(path, json=body), 409, "safe-mode")
    assert core.config.model_dump() == before
    runtime: list[tuple[str, str, dict[str, object] | None]] = [
        ("POST", f"{BIRD}/oneshot", {}),
        ("DELETE", f"{V}/oneshot", None),
        ("POST", f"{V}/force-color", {"color": "red"}),
        ("PUT", f"{BIRD}/calibration", {"enabled": True}),
        ("DELETE", f"{BIRD}/highlight", None),
        ("POST", f"{V}/clear-effects", {}),
    ]
    for method, path, body in runtime:
        resp = await v2_client.request(method, path, json=body)
        assert resp.status == 204, (method, path, await resp.text())
    # clear-effects stores nothing then, so it answers for the id.
    resp = await v2_client.post(
        f"{V}/clear-effects", json={"virtual_ids": [NO_VIRTUAL]}
    )
    await expect_problem(resp, 404, "not-found")
    assert core.config.model_dump() == before
