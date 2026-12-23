"""Where a login goes after an import: only to the bridge that it is for, whatever
the file says. By v1 and by v2, with the config that a restart then reads."""

import copy
import json
import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from aiohttp.test_utils import TestClient, TestServer
from typing_extensions import override

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.hubs import all_settings
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import HUB_SETTINGS, LedFxConfig
from ledfx.configuration.store import ConfigStore
from tests.api_v2.conftest import ServeCore
from tests.test_hue_native_lifecycle import ZONE, FakeBridge, FakeSenders
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.v1_golden.harness import build_app, replay

Entry = dict[str, object]

CLIENTKEY = "11" * 16
FIRST, SECOND, SERVER, ELSEWHERE = (f"127.0.0.{n}" for n in (1, 2, 9, 66))


def hub(hub_id: str, address: str, username: str | None, **changes: object) -> Entry:
    login = None if username is None else {"username": username, "clientkey": CLIENTKEY}
    entry: Entry = {"id": hub_id, "type": "hue", "name": hub_id, "address": address}
    return {**entry, "port": 443, "login": login, **changes}


def hue(device_id: str, hub_id: str) -> Entry:
    config = {
        "name": device_id,
        "group_name": "Room",
        "entertainment_id": ZONE,
        "pixel_count": 2,
        "channel_ids": [7, 12],
    }
    return {"id": device_id, "type": "hue", "hub_id": hub_id, "config": config}


OWN: dict[str, list[Entry]] = {
    "hubs": [
        hub("hub_first00000", FIRST, "first"),
        hub("hub_second0000", SECOND, "second"),
        hub("hub_server0000", SERVER, None, type="openrgb", port=6742),
    ],
    "devices": [
        hue("dev_first00000", "hub_first00000"),
        hue("dev_first00001", "hub_first00000"),
        hue("dev_second0000", "hub_second0000"),
    ],
}
LOGIN_AT = {(FIRST, "first"), (SECOND, "second")}

File = dict[str, list[Entry]]


def put_into(device: Entry, **settings: str) -> None:
    config = device["config"]
    assert isinstance(config, dict)
    config.update(settings)


def an_address_in_a_device(file: File) -> None:
    put_into(file["devices"][0], ip_address=ELSEWHERE)


def an_address_in_every_device(file: File) -> None:
    for device in file["devices"]:
        put_into(device, ip_address=ELSEWHERE, username="second")


def an_address_and_a_mark_in_a_device(file: File) -> None:
    an_address_in_a_device(file)
    file["devices"][0]["secrets_left_out"] = ["clientkey", "username"]


def an_address_in_a_device_behind_the_other_hub(file: File) -> None:
    an_address_in_a_device(file)
    file["devices"][0]["hub_id"] = "hub_second0000"


def the_other_hubs_address(file: File) -> None:
    file["hubs"][0]["address"], file["hubs"][1]["address"] = SECOND, FIRST


def a_hub_elsewhere(file: File) -> None:
    file["hubs"][0]["address"] = ELSEWHERE


def a_second_hub_with_the_same_id(file: File) -> None:
    file["hubs"].insert(0, hub("hub_first00000", ELSEWHERE, None))
    file["hubs"][0]["secrets_left_out"] = ["clientkey", "username"]


def a_hub_of_the_other_type(file: File) -> None:
    file["hubs"][2]["address"] = ELSEWHERE
    file["devices"][0]["hub_id"] = "hub_server0000"
    put_into(file["devices"][0], ip_address=ELSEWHERE)


def a_hub_that_changed_its_type(file: File) -> None:
    file["hubs"][0] |= {"type": "openrgb", "address": ELSEWHERE}


def a_device_without_its_hub(file: File) -> None:
    an_address_and_a_mark_in_a_device(file)
    del file["devices"][0]["hub_id"]


CHANGES: list[Callable[[File], None]] = [
    an_address_in_a_device,
    an_address_in_every_device,
    an_address_and_a_mark_in_a_device,
    an_address_in_a_device_behind_the_other_hub,
    the_other_hubs_address,
    a_hub_elsewhere,
    a_second_hub_with_the_same_id,
    a_hub_of_the_other_type,
    a_hub_that_changed_its_type,
    a_device_without_its_hub,
]


class Asked(FakeBridge):
    """Bridges at every address, which record who was asked with which login. They
    accept every login, and their button is not pressed."""

    def __init__(self) -> None:
        super().__init__()
        self.link_button_pressed = False
        self.logins: set[tuple[str, str]] = set()

    @override
    def request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, object] | None,
        headers: Mapping[str, str],
        timeout: tuple[float, float],
        verify: bool,
        allow_redirects: bool,
        certificate: str | None = None,
    ) -> requests.Response:
        host, path = url.removeprefix("https://").split("/", 1)
        for login in ("first", "second", CLIENTKEY):
            if login in f"{path} {json} {headers}":
                self.logins.add((host, login))
        return super().request(
            method,
            url,
            json=json,
            headers=headers,
            timeout=timeout,
            verify=verify,
            allow_redirects=allow_redirects,
            certificate=certificate,
        )


@pytest.fixture
def asked() -> Iterator[Asked]:
    network = Asked()
    with (
        patch("ledfx.devices.hue.requests.request", side_effect=network.request),
        patch("ledfx.devices.hue.HueSender", side_effect=FakeSenders()),
    ):
        yield network


@pytest.fixture
def core(tmp_path: Path) -> MagicMock:
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    own = LedFxConfig.model_validate(OWN)
    core.config.hubs, core.config.devices = own.hubs, own.devices
    return core


async def import_by_v1(core: MagicMock, file: Entry, _serve: ServeCore) -> None:
    (answer,) = await replay(
        build_app(core, (ConfigEndpoint,)), [("POST", "/api/config", file)]
    )
    assert '"status": 200' in json.dumps(answer)
    # A refusal of v1 has the status 200 too.
    assert "failed" not in json.dumps(answer)


async def import_by_v2(core: MagicMock, file: Entry, serve: ServeCore) -> None:
    client = await serve(core)
    answer = await client.post("/api/v2/config/import", json=file)
    assert answer.status == 202, await answer.text()


@pytest.mark.parametrize("change", CHANGES, ids=lambda change: change.__name__)
@pytest.mark.parametrize("include_secrets", [True, False])
@pytest.mark.parametrize("import_file", [import_by_v1, import_by_v2])
async def test_a_login_only_goes_to_the_bridge_it_is_for(
    core: MagicMock,
    asked: Asked,
    serve_core: ServeCore,
    monkeypatch: pytest.MonkeyPatch,
    import_file: Callable[[MagicMock, Entry, ServeCore], Awaitable[None]],
    include_secrets: bool,
    change: Callable[[File], None],
) -> None:
    exported = core.settings.export(include_secrets=include_secrets)
    file: File = {name: copy.deepcopy(exported[name]) for name in OWN}
    change(file)
    in_the_file = {
        (str(entry["address"]), str(login["username"]))
        for entry in file["hubs"]
        if isinstance(login := entry["login"], dict)
    }

    await import_file(core, {**exported, **file}, serve_core)

    stored = ConfigStore.load(core.config_store.config_dir).data
    raw = json.loads(core.config_store.serialise())
    async with core_on_a_fake_network(
        monkeypatch, {name: raw[name] for name in OWN}
    ) as restarted:
        await restarted.devices.async_initialize_devices()
    # A login that is in the file itself goes to its hub's address in the file.
    assert asked.logins <= LOGIN_AT | in_the_file
    for entry in stored.devices:
        if entry.hub_id is not None:
            assert not HUB_SETTINGS[entry.type] & entry.config.keys()
            settings = all_settings(entry, stored)
            assert settings is None or settings["ip_address"] in {
                hub.address for hub in stored.hubs if hub.id == entry.hub_id
            }


async def test_the_file_as_it_was_exported_brings_every_login_back(
    core: MagicMock,
    asked: Asked,
    serve_core: ServeCore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Or the test above would pass with no login at all."""
    file = core.settings.export(include_secrets=False)
    await import_by_v2(core, file, serve_core)
    raw = json.loads(core.config_store.serialise())
    async with core_on_a_fake_network(
        monkeypatch, {name: raw[name] for name in OWN}
    ) as restarted:
        await restarted.devices.async_initialize_devices()
    assert asked.logins == LOGIN_AT


def test_the_log_names_what_was_dropped_but_no_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    file = copy.deepcopy(OWN)
    put_into(file["devices"][0], ip_address=ELSEWHERE, username="s3cret")
    with caplog.at_level(logging.WARNING):
        LedFxConfig.model_validate(file)
    (record,) = caplog.records
    assert "dev_first00000" in record.getMessage()
    assert "ip_address, username" in record.getMessage()
    assert ELSEWHERE not in record.getMessage()
    assert "s3cret" not in record.getMessage()


@pytest.mark.parametrize("version", [12, CURRENT_SCHEMA_VERSION])
async def test_what_cannot_be_read_is_reported_once(
    core: MagicMock, tmp_path: Path, version: int
) -> None:
    odd = {"id": "odd", "type": "hue", "config": {"name": "Odd", "username": 5}}
    file = {"schema_version": version, "devices": [odd]}
    await core.settings.import_config(file, take_access_settings=False)
    report = core.config_store.data.migration_report
    assert report is not None
    written = json.loads((tmp_path / report.file).read_text())
    assert [kept["code"] for kept in written["kept"]] == ["unreadable_hub"]


@pytest.mark.parametrize("has_certificate", [True, False])
async def test_a_login_in_the_file_is_not_for_the_bridge_that_ledfx_knows(
    core: MagicMock, has_certificate: bool
) -> None:
    """The file is from after another bridge has taken the place."""
    for own in core.config.hubs:
        own.bridge_id, own.certificate = "001788fffeaabbcc", "a" * 64
    file = core.config_store.data.model_dump(mode="json")
    other = {"bridge_id": "001788fffe000000", "certificate": "b" * 64}
    of_file = other if has_certificate else dict.fromkeys(other)
    file["hubs"][0] |= {"login": {"username": "its", "clientkey": CLIENTKEY}, **of_file}
    await core.settings.import_config(file, take_access_settings=False)
    hub = core.config_store.data.hubs[0]
    assert hub.login.username == "its"
    assert {name: getattr(hub, name) for name in other} == of_file


async def test_a_bridge_that_the_file_knows_is_not_replaced(core: MagicMock) -> None:
    """The file is newer: the bridge had another certificate by then."""
    core.config.hubs[0].certificate = "a" * 64
    file = core.config_store.data.model_dump(mode="json")
    file["hubs"][0]["certificate"] = "b" * 64
    await core.settings.import_config(file, take_access_settings=False)
    assert core.config_store.data.hubs[0].certificate == "b" * 64


async def test_a_login_at_another_address_can_be_for_another_bridge(
    core: MagicMock,
) -> None:
    core.config.hubs[0].certificate = "a" * 64
    file = core.config_store.data.model_dump(mode="json")
    file["hubs"][0]["address"] = ELSEWHERE
    del file["hubs"][0]["certificate"]
    await core.settings.import_config(file, take_access_settings=False)
    hub = core.config_store.data.hubs[0]
    assert (hub.address, hub.certificate) == (ELSEWHERE, None)


@pytest.mark.parametrize("take_access_settings", [False, True])
async def test_v1s_own_export_keeps_which_bridge_each_login_is_for(
    core: MagicMock, take_access_settings: bool
) -> None:
    known = {"bridge_id": "001788fffeaabbcc", "certificate": "a" * 64}
    for own in core.config.hubs:
        own.bridge_id, own.certificate = known.values()
    async with TestClient(TestServer(build_app(core, (ConfigEndpoint,)))) as client:
        file = await (await client.get("/api/config")).json()
    assert "hubs" not in file
    await core.settings.import_config(file, take_access_settings=take_access_settings)
    hubs = core.config_store.data.hubs
    assert [hub.model_dump(include=set(known)) for hub in hubs] == [known, known]
