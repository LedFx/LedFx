"""/api/v2/pairing over a real DeviceManager and HubManager. The Hue bridges are
fakes in a fake network, and the Nanoleaf is a server on this computer."""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from unittest.mock import MagicMock

import pytest

from ledfx import hubs as hubs_module
from ledfx import pairing as pairing_module
from ledfx.configuration.models import HubLogin
from ledfx.derived_changes import DerivedChanges
from ledfx.devices.hue import HueDevice, HueZoneLease
from ledfx.hue_bridge import ANOTHER_BRIDGE, BridgeIdentity, HubTrouble
from ledfx.trouble import NO_ANSWER, TroubleCode
from tests.api_v2.test_hubs_routes import Json, device, own_virtual
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_hubs_are_watched import (
    BRIDGE_ID,
    CERTIFICATE,
    NEW,
    OLD,
    Bridge,
    Network,
)
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.fake_nanoleaf import running_nanoleaf
from tests.test_utilities.virtuals_core import enter_safe_mode

PAIRING = "/api/v2/pairing"
HUB = "hub_br1dge0000"
AGAIN = f"/api/v2/hubs/{HUB}/pairing"
LOUNGE, KITCHEN = "dev_l0unge0000", "dev_k1tchen000"
NEW_LOGIN = HubLogin(username="new-login", clientkey="ff00")


@dataclass
class Buttons(Network):
    """The network, with a button on each bridge."""

    pressed: set[str] = field(default_factory=set)
    # How often LedFx asked for a login, and what happens before each answer.
    tries: int = 0
    before_answer: Callable[[], None] = lambda: None

    async def new_login(
        self, address: str, port: int, *, certificate: str
    ) -> HubLogin | None:
        bridge = await self.bridge_at(address)
        assert (port, certificate) == (443, bridge.certificate)
        self.tries += 1
        self.before_answer()
        return NEW_LOGIN if address in self.pressed else None


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Buttons:
    network = Buttons(bridges={OLD: Bridge()})
    monkeypatch.setattr(hubs_module, "identity_at", network.identity_at)
    monkeypatch.setattr(hubs_module, "takes_login", network.takes_login)
    monkeypatch.setattr(pairing_module, "identity_at", network.identity_at)
    monkeypatch.setattr(pairing_module, "new_login", network.new_login)
    monkeypatch.setattr(pairing_module, "SECONDS_BETWEEN_TRIES", 0)
    return network


@pytest.fixture
async def v2_ledfx(
    monkeypatch: pytest.MonkeyPatch, network: Buttons
) -> AsyncIterator[MagicMock]:
    """Two areas of one Hue bridge."""
    config: Json = {
        "hubs": [
            {
                "id": HUB,
                "type": "hue",
                "name": "Upstairs",
                "address": OLD,
                "port": 443,
                "login": {"username": "me", "clientkey": "00"},
                "bridge_id": BRIDGE_ID,
                "certificate": CERTIFICATE,
            },
            {
                "id": "hub_server0000",
                "type": "openrgb",
                "name": "Tower",
                "address": "127.0.0.1",
                "port": 1,
            },
        ],
        "devices": [
            device(LOUNGE, "hue", HUB, group_name="Lounge", hue_application_id="0ld"),
            device(KITCHEN, "hue", HUB, group_name="Kitchen", hue_application_id="0ld"),
        ],
        "virtuals": [own_virtual(id) for id in (LOUNGE, KITCHEN)],
    }
    async with core_on_a_fake_network(monkeypatch, config) as core:
        core.derived_changes = DerivedChanges(core)
        yield core


async def started(
    client: Client, path: str = PAIRING, body: Json | None = None
) -> Json:
    response = await client.post(path, json=body)
    assert response.status == 202, await response.text()
    job: Json = await response.json()
    assert (job["kind"], job["status"], job["can_cancel"]) == ("pair", "running", True)
    return job


async def ended(client: Client, job: Json) -> Json:
    async with asyncio.timeout(10):
        while job["status"] == "running":
            await asyncio.sleep(0.01)
            job = await (await client.get(f"/api/v2/jobs/{job['id']}")).json()
    return job


async def waits_for_the_button(client: Client, network: Buttons, job: Json) -> Json:
    async with asyncio.timeout(10):
        while network.tries == 0:
            await asyncio.sleep(0.01)
    shown: Json = await (await client.get(f"/api/v2/jobs/{job['id']}")).json()
    return shown


def hue_device(core: MagicMock, device_id: str) -> HueDevice:
    device = core.devices.get(device_id)
    assert isinstance(device, HueDevice)
    return device


def logins(core: MagicMock) -> set[tuple[object, object, object, object]]:
    """What the devices use: address, login, and what belongs to the login."""
    configs = [hue_device(core, id).config.as_dict() for id in (LOUNGE, KITCHEN)]
    return {
        (c["ip_address"], c["username"], c["clientkey"], c.get("hue_application_id"))
        for c in configs
    }


# ---- a Hue bridge ----
async def test_a_new_bridge_becomes_a_hub_once_its_button_is_pressed(
    v2_client: Client, network: Buttons
) -> None:
    core = core_of(v2_client)
    network.bridges[NEW] = Bridge(bridge_id="001788fffe000000", certificate="b" * 64)
    body: Json = {"type": "hue", "address": NEW, "name": "Upstairs"}
    job = await started(v2_client, body=body)
    waiting = await waits_for_the_button(v2_client, network, job)
    assert waiting["progress"] == {
        "waiting_for": "button",
        "what_to_do": "Press the round button on top of the Hue bridge.",
        "message": {"key": "hue_button_needed", "params": {}},
    }
    assert len(core.config.hubs) == 2

    network.pressed.add(NEW)
    done = await ended(v2_client, job)
    hub = core.config.hubs[-1]
    assert (done["status"], done["progress"]) == ("succeeded", None)
    assert done["result"] == {"hub_id": hub.id, "device_id": None}
    assert (hub.name, hub.address, hub.login) == ("Upstairs (2)", NEW, NEW_LOGIN)
    core.config_store.request_save.assert_called()
    assert (hub.bridge_id, hub.certificate) == ("001788fffe000000", "b" * 64)
    assert logins(core) == {(OLD, "me", "00", "0ld")}
    shown = await (await v2_client.get(f"/api/v2/hubs/{hub.id}")).json()
    assert (shown["online"], shown["device_ids"]) == (True, [])
    assert "new-login" not in str(done) + str(shown)


@pytest.mark.parametrize(
    ("said", "name"),
    [("Attic", "Attic"), ("Tower", "Tower (2)"), ("", "Philips Hue bridge")],
)
async def test_a_new_bridge_without_a_name_here_has_its_own(
    v2_client: Client, network: Buttons, said: str, name: str
) -> None:
    network.bridges[NEW] = Bridge("001788fffe000000", "b" * 64, name=said)
    network.pressed.add(NEW)
    body: Json = {"type": "hue", "address": NEW}
    await ended(v2_client, await started(v2_client, body=body))
    assert core_of(v2_client).config.hubs[-1].name == name


async def test_a_known_bridge_keeps_its_hub(
    v2_client: Client, network: Buttons
) -> None:
    """Also at another address: every device behind it goes along."""
    core = core_of(v2_client)
    network.bridges[NEW] = network.bridges.pop(OLD)
    network.bridges[NEW].name = "Hue Bridge"
    network.pressed.add(NEW)
    job = await started(v2_client, body={"type": "hue", "address": NEW})
    done = await ended(v2_client, job)
    assert done["result"] == {"hub_id": HUB, "device_id": None}
    hub = core.config.hubs[0]
    assert (hub.name, hub.address, hub.login) == ("Upstairs", NEW, NEW_LOGIN)
    assert len(core.config.hubs) == 2
    assert logins(core) == {(NEW, "new-login", "ff00", None)}
    assert network.got_login == []


async def test_a_known_bridge_can_get_a_new_name(
    v2_client: Client, network: Buttons
) -> None:
    network.pressed.add(OLD)
    body: Json = {"type": "hue", "address": OLD, "name": "Hall"}
    await ended(v2_client, await started(v2_client, body=body))
    assert [hub.name for hub in core_of(v2_client).config.hubs] == ["Hall", "Tower"]


async def test_of_two_hubs_at_one_bridge_the_one_at_the_address_is_paired(
    v2_client: Client, network: Buttons
) -> None:
    hubs = core_of(v2_client).config.hubs
    hubs.append(hubs[0].model_copy(update={"id": "hub_sec0nd0000", "address": NEW}))
    network.bridges[NEW] = Bridge()
    network.pressed.add(NEW)
    job = await started(v2_client, body={"type": "hue", "address": NEW})
    result = (await ended(v2_client, job))["result"]
    assert result == {"hub_id": "hub_sec0nd0000", "device_id": None}


async def test_a_hub_of_another_bridge_at_the_address_is_left_alone(
    v2_client: Client, network: Buttons
) -> None:
    core = core_of(v2_client)
    network.bridges[OLD] = Bridge(bridge_id="001788fffe000000", certificate="b" * 64)
    network.pressed.add(OLD)
    job = await started(v2_client, body={"type": "hue", "address": OLD})
    result = (await ended(v2_client, job))["result"]
    assert isinstance(result, dict)
    assert result["hub_id"] != HUB
    assert core.config.hubs[0].login.username == "me"
    assert logins(core) == {(OLD, "me", "00", "0ld")}


async def test_a_hub_that_never_reached_its_bridge_is_the_one_at_its_address(
    v2_client: Client, network: Buttons
) -> None:
    hub = core_of(v2_client).config.hubs[0]
    hub.bridge_id = hub.certificate = None
    network.pressed.add(OLD)
    job = await started(v2_client, body={"type": "hue", "address": OLD})
    result = (await ended(v2_client, job))["result"]
    assert result == {"hub_id": HUB, "device_id": None}


async def test_a_device_that_is_not_loaded_forgets_what_belongs_to_the_old_login(
    v2_client: Client, network: Buttons
) -> None:
    core = core_of(v2_client)
    entry = core.config.devices[0].model_copy(
        update={"id": "dev_br0ken0000"}, deep=True
    )
    core.config.devices.append(entry)
    network.pressed.add(OLD)
    await ended(v2_client, await started(v2_client, AGAIN))
    assert "hue_application_id" not in entry.config


async def test_a_hub_is_paired_again_for_all_of_its_devices(
    v2_client: Client, network: Buttons
) -> None:
    core = core_of(v2_client)
    network.bridges[OLD].knows_login = False
    await core.hubs.check_all()
    assert (await (await v2_client.get("/api/v2/hubs")).json())[0]["needs_pairing"]
    network.pressed.add(OLD)
    done = await ended(v2_client, await started(v2_client, AGAIN))
    assert done["result"] == {"hub_id": HUB, "device_id": None}
    assert logins(core) == {(OLD, "new-login", "ff00", None)}
    assert len(core.config.hubs) == 2
    assert {entry.hub_id for entry in core.config.devices} == {HUB}
    assert "0ld" not in core.config.model_dump_json()
    assert (await (await v2_client.get("/api/v2/hubs")).json())[0]["online"]


async def test_another_bridge_can_take_the_place_of_a_hubs(
    v2_client: Client, network: Buttons
) -> None:
    """The login is for the new one alone, and what is left to stop at the old one
    is not sent there."""
    core = core_of(v2_client)
    lease = MagicMock(spec=HueZoneLease)
    hue_device(core, LOUNGE)._failed_leases.append(lease)
    network.bridges[OLD] = Bridge(bridge_id="001788fffe000000", certificate="b" * 64)
    await core.hubs.check_all()
    assert (await (await v2_client.get("/api/v2/hubs")).json())[0]["needs_pairing"]
    network.pressed.add(OLD)
    await ended(v2_client, await started(v2_client, AGAIN))
    hub = core.config.hubs[0]
    assert (hub.bridge_id, hub.certificate) == ("001788fffe000000", "b" * 64)
    assert hue_device(core, LOUNGE)._failed_leases == []
    assert hue_device(core, LOUNGE)._certificate() == "b" * 64
    assert network.got_login == []


async def test_a_bridge_that_was_reset_is_paired_again_with_its_devices(
    v2_client: Client, network: Buttons
) -> None:
    """It has a new certificate. Nobody has to delete anything."""
    core = core_of(v2_client)
    before = await (await v2_client.get(f"/api/v2/hubs/{HUB}")).json()
    network.bridges[OLD].certificate = "b" * 64
    await core.hubs.check_all()
    shown = await (await v2_client.get(f"/api/v2/hubs/{HUB}")).json()
    assert (shown["needs_pairing"], shown["trouble"]["reason"]) == (
        True,
        str(ANOTHER_BRIDGE),
    )
    network.pressed.add(OLD)
    await ended(v2_client, await started(v2_client, AGAIN))
    after = await (await v2_client.get(f"/api/v2/hubs/{HUB}")).json()
    assert after == {**before, "online": True}
    assert len(after["device_ids"]) == 2
    assert hue_device(core, LOUNGE)._certificate() == "b" * 64
    assert network.got_login == []


async def test_what_is_left_to_stop_at_the_same_bridge_stays(
    v2_client: Client, network: Buttons
) -> None:
    lounge = hue_device(core_of(v2_client), LOUNGE)
    lease = MagicMock(spec=HueZoneLease)
    lounge._failed_leases.append(lease)
    network.pressed.add(OLD)
    await ended(v2_client, await started(v2_client, AGAIN))
    assert lounge._failed_leases == [lease]
    lounge._failed_leases.clear()


async def test_nobody_presses_the_button(
    v2_client: Client, network: Buttons, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pairing_module, "SECONDS_TO_PRESS", 0.05)
    done = await ended(v2_client, await started(v2_client, AGAIN))
    assert (done["status"], done["result"], done["progress"]) == ("failed", None, None)
    problem = done["problem"]
    assert isinstance(problem, dict)
    assert problem["type"] == "urn:ledfx:problem:needs-pairing"
    assert problem["message"]["key"] == "hue_button_not_pressed"
    assert core_of(v2_client).config.hubs[0].login.username == "me"


async def test_nobody_presses_the_button_of_a_nanoleaf(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pairing_module, "SECONDS_TO_PRESS", 0.05)
    async with running_nanoleaf() as panel:
        panel.pairing = False
        body: Json = {"type": "nanoleaf", "address": "127.0.0.1", "port": panel.port}
        problem = (await ended(v2_client, await started(v2_client, body=body)))[
            "problem"
        ]
    assert isinstance(problem, dict)
    assert problem["message"]["key"] == "nanoleaf_button_not_pressed"


async def test_why_a_pairing_failed_is_said_to_people(
    v2_client: Client,
    network: Buttons,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(address: str, port: int) -> None:
        raise HubTrouble(NO_ANSWER(address=address), TroubleCode.NO_ANSWER)

    monkeypatch.setattr(pairing_module, "identity_at", fail)
    job = await started(v2_client, body={"type": "hue", "address": NEW})
    problem = (await ended(v2_client, job))["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 503
    assert problem["detail"] == f"No answer from {NEW}."
    assert problem["message"] == {
        "key": "address_not_answering",
        "params": {"address": NEW},
    }


async def test_the_same_bridge_is_paired_with_once_at_a_time(
    v2_client: Client, network: Buttons
) -> None:
    body: Json = {"type": "hue", "address": OLD}
    first = await started(v2_client, body=body)
    second = await started(v2_client, body=body)
    assert second["id"] == first["id"]
    network.bridges[NEW] = Bridge()
    other = await started(v2_client, body={"type": "hue", "address": NEW})
    # It is for that hub, whichever bridge answers.
    of_hub = await started(v2_client, AGAIN)
    assert len({first["id"], other["id"], of_hub["id"]}) == 3
    for job in (first, other, of_hub):
        cancelled = await v2_client.post(f"/api/v2/jobs/{job['id']}/cancel")
        assert (await cancelled.json())["status"] == "cancelled"


async def test_a_hub_that_goes_while_ledfx_waits(
    v2_client: Client, network: Buttons
) -> None:
    core = core_of(v2_client)
    job = await started(v2_client, AGAIN)
    await waits_for_the_button(v2_client, network, job)
    core.hubs.remove(HUB, with_devices=True)
    network.pressed.add(OLD)
    problem = (await ended(v2_client, job))["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 404
    assert len(core.config.hubs) == 1


async def test_a_hub_that_got_another_bridge_while_ledfx_waits(
    v2_client: Client, network: Buttons
) -> None:
    """What was set last counts, and the hub keeps one bridge with its login."""
    core = core_of(v2_client)
    core.virtuals.remove_device(KITCHEN)
    job = await started(v2_client, AGAIN)
    await waits_for_the_button(v2_client, network, job)
    changes = {"ip_address": "192.0.2.77", "username": "you", "clientkey": "ff"}
    core.devices.update_device_config(hue_device(core, LOUNGE), changes)
    network.pressed.add(OLD)
    problem = (await ended(v2_client, job))["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 409
    assert problem["message"]["key"] == "hub_changed_meanwhile"
    hub = core.config.hubs[0]
    assert (hub.id, hub.address, hub.login.username) == (HUB, "192.0.2.77", "you")
    assert hue_device(core, LOUNGE).config.username == "you"


async def test_a_move_does_not_undo_a_pairing_that_ended_meanwhile(
    v2_client: Client, network: Buttons
) -> None:
    """Another bridge was paired with at the old address: its login stays there."""
    core = core_of(v2_client)
    network.bridges[NEW] = Bridge()
    other = BridgeIdentity("001788fffe000000", "b" * 64)

    def pair() -> None:
        hub = core.config.hubs[0]
        core.hubs.paired(other, NEW_LOGIN, OLD, 443, name=None, hub=hub)

    network.meanwhile[NEW] = pair
    response = await v2_client.patch(f"/api/v2/hubs/{HUB}", json={"address": NEW})
    await expect_problem(response, 409, "conflict")
    hub = core.config.hubs[0]
    assert (hub.address, hub.login, hub.bridge_id) == (OLD, NEW_LOGIN, other.bridge_id)
    assert logins(core) == {(OLD, "new-login", "ff00", None)}


@pytest.mark.parametrize(
    ("path", "body"), [(AGAIN, None), (PAIRING, {"type": "hue", "address": OLD})]
)
async def test_a_config_that_was_replaced_gets_no_login(
    v2_client: Client, network: Buttons, path: str, body: Json | None
) -> None:
    core = core_of(v2_client)

    def replace() -> None:
        core.config_store.replaced = True

    network.before_answer = replace
    network.pressed.add(OLD)
    done = await ended(v2_client, await started(v2_client, path, body))
    assert done["status"] == "failed"
    assert core.config.hubs[0].login.username == "me"


async def test_an_openrgb_server_needs_no_pairing(v2_client: Client) -> None:
    response = await v2_client.post("/api/v2/hubs/hub_server0000/pairing")
    problem = await expect_problem(response, 409, "conflict")
    assert problem["message"] == {
        "key": "hub_without_pairing",
        "params": {"name": "Tower"},
    }
    response = await v2_client.post("/api/v2/hubs/hub_gh0st00000/pairing")
    await expect_problem(response, 404, "not-found")


@pytest.mark.parametrize(
    "body",
    [
        {"type": "wled", "address": NEW},
        {"type": "hue"},
        {"type": "hue", "address": "https://192.0.2.9:443"},
        {"type": "hue", "address": NEW, "port": 80},
        {"type": "nanoleaf", "address": NEW, "port": 0},
    ],
)
async def test_what_can_not_be_paired_with(v2_client: Client, body: Json) -> None:
    await expect_problem(await v2_client.post(PAIRING, json=body), 422, "validation")


async def test_safe_mode_pairs_with_nothing(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    body = {"type": "hue", "address": NEW}
    await expect_problem(await v2_client.post(PAIRING, json=body), 409, "safe-mode")
    await expect_problem(await v2_client.post(AGAIN), 409, "safe-mode")


# ---- a Nanoleaf ----
async def test_a_nanoleaf_becomes_a_device_and_keeps_it(
    v2_client: Client, network: Buttons
) -> None:
    core = core_of(v2_client)
    async with running_nanoleaf() as panel:
        panel.pairing = False
        body: Json = {"type": "nanoleaf", "address": "127.0.0.1", "port": panel.port}
        job = await started(v2_client, body=body)
        async with asyncio.timeout(10):
            while len(panel.requests) < 3:
                await asyncio.sleep(0.01)
        assert len(list(core.devices)) == 2
        waiting = await (await v2_client.get(f"/api/v2/jobs/{job['id']}")).json()
        assert "Skylight" in waiting["progress"]["what_to_do"]

        panel.pairing = True
        done = await ended(v2_client, job)
        result = done["result"]
        assert isinstance(result, dict), done
        added = core.devices.get(result["device_id"])
        assert (added.type, added.name, result["hub_id"]) == (
            "nanoleaf",
            "Nanoleaf",
            None,
        )
        assert added.config.auth_token not in (None, "")
        assert added.config.auth_token not in str(done)

        added.update_config({"auth_token": "0ld"})
        again = await ended(v2_client, await started(v2_client, body=body))
        assert again["result"] == result
        assert added.config.auth_token != "0ld"
        assert len(list(core.devices)) == 3
        # At another port of the address is another one.
        added.update_config({"port": 1})
        assert pairing_module._nanoleaf_at(core, "127.0.0.1", panel.port) is None


async def test_a_nanoleaf_is_not_added_to_a_config_that_was_replaced(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    async with running_nanoleaf() as panel:
        panel.pairing = False
        body: Json = {"type": "nanoleaf", "address": "127.0.0.1", "port": panel.port}
        job = await started(v2_client, body=body)
        core.config_store.replaced = True
        panel.pairing = True
        problem = (await ended(v2_client, job))["problem"]
    assert isinstance(problem, dict)
    assert "restarting" in problem["detail"]
    assert len(list(core.devices)) == 2


@pytest.mark.parametrize("listens", [True, False])
async def test_no_nanoleaf_is_there(
    v2_client: Client, network: Buttons, monkeypatch: pytest.MonkeyPatch, listens: bool
) -> None:
    async def answer_oddly(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readline()
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n[]")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer_oddly, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1] if listens else 1
    body: Json = {"type": "nanoleaf", "address": "127.0.0.1", "port": port}
    problem = (await ended(v2_client, await started(v2_client, body=body)))["problem"]
    server.close()
    assert isinstance(problem, dict)
    told = "There is no Nanoleaf at" if listens else "No answer from"
    assert problem["detail"] == f"{told} 127.0.0.1."
