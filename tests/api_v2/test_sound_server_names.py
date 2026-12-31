"""The names of the Sendspin and the Snapcast servers: as somebody typed them, over
the real managers. The id is made from the first name and stays."""

from collections.abc import Iterator
from dataclasses import dataclass
from unittest.mock import MagicMock, call

import pytest

from ledfx import audio_devices
from ledfx.api.sendspin_server import SendspinServerEndpoint
from ledfx.api.sendspin_servers import SendspinServersEndpoint
from ledfx.api.snapcast_server import SnapcastServerEndpoint
from ledfx.api.snapcast_servers import SnapcastServersEndpoint
from ledfx.audio_inputs import input_id
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import (
    SENDSPIN_SERVERS,
    SNAPCAST_SERVERS,
    AudioInputSource,
    PortAudioDevices,
)
from ledfx.events import Resource
from ledfx.sendspin_servers import SendspinServers
from ledfx.snapcast_servers import SnapcastServers
from tests.api_v2.virtuals_client import Client, core_of, expect_problem, told
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.v1_requests import call_v1, v1_reason


@dataclass(frozen=True)
class Kind:
    name: str
    host_api: str
    settings: dict[str, object]
    v1_list: type[SendspinServersEndpoint | SnapcastServersEndpoint]
    v1_server: type[SendspinServerEndpoint | SnapcastServerEndpoint]

    @property
    def url(self) -> str:
        return f"/api/v2/{self.name.lower()}-servers"

    @property
    def section(self) -> str:
        return f"{self.name.lower()}_servers"


SENDSPIN = Kind(
    "Sendspin",
    "SENDSPIN",
    {"server_url": "ws://192.0.2.7:8927/sendspin"},
    SendspinServersEndpoint,
    SendspinServerEndpoint,
)
SNAPCAST = Kind(
    "Snapcast",
    "SNAPCAST",
    {"host": "192.0.2.7"},
    SnapcastServersEndpoint,
    SnapcastServerEndpoint,
)
both_kinds = pytest.mark.parametrize("kind", [SENDSPIN, SNAPCAST], ids=lambda k: k.name)


@pytest.fixture(autouse=True)
def only_these_inputs(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for module in ("ledfx.sendspin", "ledfx.audio_devices", "ledfx.effects.audio"):
        monkeypatch.setattr(f"{module}.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.audio_devices.WEB_AUDIO_CLIENTS", {})
    monkeypatch.setattr(audio_devices, "_portaudio_devices", PortAudioDevices())
    saved = dict(SENDSPIN_SERVERS), dict(SNAPCAST_SERVERS)
    SENDSPIN_SERVERS.clear()
    SNAPCAST_SERVERS.clear()
    yield
    for servers, before in zip((SENDSPIN_SERVERS, SNAPCAST_SERVERS), saved):
        servers.clear()
        servers.update(before)


@pytest.fixture
def v2_ledfx() -> MagicMock:
    """With a server of each kind from before the names."""
    ledfx = fake_ledfx(
        {
            "sendspin_servers": {"kitchen": SENDSPIN.settings},
            "snapcast_servers": {"kitchen": SNAPCAST.settings},
            # Nothing connects to them.
            "sendspin_always_on": False,
            "snapcast_always_on": False,
        }
    )
    # The fake's owners list no inputs.
    ledfx.sendspin_servers = SendspinServers(ledfx)
    ledfx.snapcast_servers = SnapcastServers(ledfx)
    ledfx.sendspin_servers.load()
    ledfx.snapcast_servers.load()
    return ledfx


async def add(client: Client, kind: Kind, name: str) -> dict[str, object]:
    resp = await client.post(kind.url, json={"name": name, **kind.settings})
    assert resp.status == 201, await resp.text()
    added: dict[str, object] = await resp.json()
    return added


async def rename(client: Client, kind: Kind, server_id: str, name: str) -> None:
    resp = await client.patch(f"{kind.url}/{server_id}", json={"name": name})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["name"] == name


async def input_names(client: Client, kind: Kind) -> dict[str, str]:
    """The names in the list of inputs, by id."""
    resp = await client.get("/api/v2/audio/devices")
    items = (await resp.json())["items"]
    return {i["id"]: i["name"] for i in items if i["kind"] == kind.name.lower()}


@both_kinds
async def test_a_server_keeps_the_name_that_was_typed(
    v2_client: Client, kind: Kind
) -> None:
    added = await add(v2_client, kind, " Living Room! ")
    assert (added["id"], added["name"]) == ("living-room", "Living Room!")
    assert (await input_names(v2_client, kind))[str(added["input_id"])] == (
        "Living Room!"
    )


@both_kinds
async def test_a_server_from_before_has_its_id_as_its_name(
    v2_client: Client, kind: Kind
) -> None:
    [server] = await (await v2_client.get(kind.url)).json()
    assert (server["id"], server["name"]) == ("kitchen", "kitchen")
    assert await input_names(v2_client, kind) == {server["input_id"]: "kitchen"}
    config = core_of(v2_client).config.model_dump()
    assert "server_name" not in config[kind.section]["kitchen"]


@both_kinds
async def test_a_new_name_changes_nothing_else(v2_client: Client, kind: Kind) -> None:
    core = core_of(v2_client)
    full_name = f"{kind.host_api}: kitchen"
    core.config.audio = AudioConfig(audio_device=0, audio_device_name=full_name)
    [before] = await (await v2_client.get(kind.url)).json()
    restart = MagicMock()
    core.audio_service.restart_server_stream = restart
    core.events.fire_event.reset_mock()
    core.config_store.request_save.reset_mock()

    await rename(v2_client, kind, "kitchen", "Bath Room")

    [after] = await (await v2_client.get(kind.url)).json()
    assert after == {**before, "name": "Bath Room"}
    restart.assert_not_called()  # the sound goes on
    core.config_store.request_save.assert_called_once_with()
    assert told(v2_client) == [
        (Resource(f"{kind.name.lower()}_server"), "kitchen", "changed"),
        (Resource.AUDIO_DEVICE, None, "changed"),
    ]
    devices = await (await v2_client.get("/api/v2/audio/devices")).json()
    assert devices["chosen_id"] == input_id(full_name)
    assert core.config.audio.audio_device_name == full_name
    assert await input_names(v2_client, kind) == {input_id(full_name): "Bath Room"}


@both_kinds
async def test_a_name_and_an_address_change_together_or_not_at_all(
    v2_client: Client, kind: Kind
) -> None:
    core = core_of(v2_client)
    core.audio_service.restart_server_stream = restart = MagicMock()
    await add(v2_client, kind, "Bath")
    before = core.config.model_dump()
    [(setting, address)] = kind.settings.items()
    moved = {setting: str(address).replace("192.0.2.7", "192.0.2.8")}

    resp = await v2_client.patch(f"{kind.url}/kitchen", json={"name": "bath", **moved})
    problem = await expect_problem(resp, 409, "conflict")
    server = f"{kind.name.lower()}_server"
    assert problem["message"] == {
        "key": f"{server}_name_taken",
        "params": {"name": "Bath"},
    }
    assert problem["in_use_by"] == {"kind": server, "id": "bath"}
    assert core.config.model_dump() == before
    restart.assert_not_called()

    resp = await v2_client.patch(f"{kind.url}/kitchen", json={"name": "Oven", **moved})
    assert (await resp.json()).items() >= {"name": "Oven", **moved}.items()
    assert restart.mock_calls == [call(kind.name, "kitchen")]


@both_kinds
@pytest.mark.parametrize("name", ["Kitchen", " KITCHEN "])
async def test_two_servers_of_a_kind_have_two_names(
    v2_client: Client, kind: Kind, name: str
) -> None:
    resp = await v2_client.post(kind.url, json={"name": name, **kind.settings})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["message"] == {
        "key": f"{kind.name.lower()}_server_name_taken",
        "params": {"name": "kitchen"},
    }
    await rename(v2_client, kind, "kitchen", name.strip())  # its own name


@both_kinds
async def test_a_name_that_is_free_again_can_be_used(
    v2_client: Client, kind: Kind
) -> None:
    await rename(v2_client, kind, "kitchen", "Bath")
    added = await add(v2_client, kind, "Kitchen")
    assert (added["id"], added["name"]) == ("kitchen-1", "Kitchen")


@both_kinds
async def test_names_without_latin_letters(v2_client: Client, kind: Kind) -> None:
    servers = [await add(v2_client, kind, name) for name in ("寝室", "台所")]
    assert [(s["id"], s["name"]) for s in servers] == [
        ("default", "寝室"),
        ("default-1", "台所"),
    ]


@both_kinds
async def test_v1_goes_by_the_id_and_shows_no_name(
    v2_client: Client, kind: Kind
) -> None:
    core = core_of(v2_client)
    await rename(v2_client, kind, "kitchen", "Bath")

    _, answer = await call_v1(kind.v1_list(core), "GET")
    assert set(answer["servers"]["kitchen"]) == {*kind.settings, "client_name"} | (
        {"port"} if kind is SNAPCAST else set()
    )
    body = {"id": "Kitchen", **kind.settings}
    status, answer = await call_v1(kind.v1_list(core), "POST", body)
    assert (status, answer["status"]) == (200, "failed")
    assert "kitchen" in v1_reason(answer)
    body = {"name": "Oven", "client_name": "Lights"}
    _, answer = await call_v1(kind.v1_server(core), "PUT", body, server_id="kitchen")
    assert answer["status"] == "success"
    [server] = await (await v2_client.get(kind.url)).json()
    assert (server["name"], server["client_name"]) == ("Bath", "Lights")


@both_kinds
async def test_what_ledfx_says_of_an_input_has_its_servers_name(
    v2_client: Client, kind: Kind, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rename(v2_client, kind, "kitchen", "Bath Room")
    await add(v2_client, kind, "Hall & Stairs")
    kitchen, hall = (f"{kind.host_api}: {id}" for id in ("kitchen", "hall-stairs"))
    [index] = [i.index for i in audio_devices.inputs() if i.full_name == hall]
    core_of(v2_client).config.audio = AudioConfig(
        audio_device=0, audio_device_name=kitchen
    )
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(AudioInputSource, "_last_active", index)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", hall)
    body = await (await v2_client.get("/api/v2/audio/devices")).json()
    assert body["message"] == {
        "key": "audio_input_not_used_uses_another",
        "params": {"name": "Bath Room", "other": "Hall & Stairs"},
    }
