"""/api/v2/system and the small routes beside it, over the shared functions v1
calls too."""

import asyncio
import datetime
import json
import logging
import platform
import threading
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock

import pytest
import serial.tools.list_ports

from ledfx.api.v2.core.jobs import JOBS_KEY
from ledfx.api.v2.install_job import start_install
from ledfx.api.websocket import WebsocketConnection
from ledfx.consts import PROJECT_VERSION
from ledfx.errors import Conflict, LedFxError, NotReady
from ledfx.events import GlobalPauseEvent, Resource
from ledfx.messages import Message
from ledfx.nowplaying.local_players import can_read_local_players
from ledfx.power import RESTART_EXIT_CODE, SHUTDOWN_EXIT_CODE
from ledfx.self_update import InstallStep, LastInstall, StartedInstall, Tell
from ledfx.signed_update import NOT_ACCEPTED
from ledfx.silence_scene import ShownSilence, SilenceSceneController
from ledfx.update_list import SignedPackage, package_name
from ledfx.updates import INSTALLED_OTHERWISE, NONE_KNOWN
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import enter_safe_mode, install_virtuals

SYSTEM = "/api/v2/system"
INSTANCE_ID = "3f0e7a52-9c1d-4b86-a2f4-6d5c8b7e9a10"
POWER = [("shutdown", SHUTDOWN_EXIT_CODE), ("restart", RESTART_EXIT_CODE)]


class Icon(MagicMock):
    HAS_NOTIFICATION = True


@pytest.fixture
def v2_ledfx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.delenv("IS_RELEASE", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.setattr("ledfx.api.v2.models.system.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.api.v2.models.system.FLAC_AVAILABLE", True)
    monkeypatch.setattr("ledfx.api.v2.models.system.runs_in_container", lambda: False)
    monkeypatch.setattr(
        "ledfx.api.v2.routes.system.installation_kind", lambda: "source"
    )
    core = install_virtuals(fake_ledfx())
    core.config_dir = str(tmp_path)
    core.config.instance_id = INSTANCE_ID
    core.http.base_url = "http://10.0.0.2:8888"
    core.hosts = ["10.0.0.2", "10.0.0.3"]
    core.icon = Icon()
    core.silence_scene = SilenceSceneController(core)
    return core


# --- GET and PATCH /system ----------------------------------------------------


async def test_get_answers_what_a_client_needs_at_its_start(v2_client: Client) -> None:
    resp = await v2_client.get(SYSTEM)

    assert resp.status == 200
    assert await resp.json() == {
        "id": INSTANCE_ID,
        "name": ANY,
        "version": PROJECT_VERSION,
        "api_versions": ["v1", "v2"],
        "github_sha": None,
        "is_release": False,
        "offline": False,
        "dev_mode": False,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "frozen": False,
        "container": False,
        "url": "http://10.0.0.2:8888",
        "hosts": ["10.0.0.2", "10.0.0.3"],
        "config_error": None,
        "config_error_message": None,
        "restart_required": False,
        "lights_off": False,
        "sending_paused": False,
        "features": {
            "sendspin": True,
            "snapcast_flac": True,
            "local_players": can_read_local_players(),
        },
        "silence_scene": {
            "state": "normal",
            "audio_silent": None,
            "reason": None,
            "recovery_pending": False,
            "lights_let_go": False,
        },
    }


@pytest.mark.parametrize(
    ("system", "sendspin_only", "reads_them"),
    [
        ("win32", False, True),
        ("linux", False, True),
        ("darwin", False, False),
        ("linux", True, False),
    ],
)
async def test_get_says_whether_it_can_read_the_players_of_its_computer(
    v2_client: Client,
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    sendspin_only: bool,
    reads_them: bool,
) -> None:
    """Whether the switch, local_players of /now-playing, is on or not."""
    local_players = "ledfx.nowplaying.local_players"
    monkeypatch.setattr(f"{local_players}.sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(f"{local_players}.SENDSPIN_ONLY", sendspin_only)
    for on in (False, True):
        core_of(v2_client).config.now_playing_enabled = on
        shown = await (await v2_client.get(SYSTEM)).json()
        assert shown["features"]["local_players"] is reads_them


async def test_get_of_a_release_in_safe_mode_that_is_still_starting(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setenv("GITHUB_SHA", "abc1234")
    core = core_of(v2_client)
    enter_safe_mode(core)
    core.silence_scene = None  # not created yet
    core.config.dev_mode = True

    body = await (await v2_client.get(SYSTEM)).json()

    assert body["dev_mode"] is True
    assert (body["is_release"], body["github_sha"]) == (True, "abc1234")
    assert body["config_error"] == core.config_store.error
    assert body["id"] is None  # made up for this run
    assert body["silence_scene"] is None


async def test_get_says_that_a_save_failed(v2_client: Client) -> None:
    """LedFx is not in safe mode: it keeps its id, and tries again."""
    core = core_of(v2_client)
    core.config_store.not_saved = Message("changes_not_saved_disk_full", "It is full.")
    body = await (await v2_client.get(SYSTEM)).json()
    assert body["config_error"] == "It is full."
    assert body["config_error_message"]["key"] == "changes_not_saved_disk_full"
    assert body["id"] == INSTANCE_ID


async def test_get_says_why_nothing_is_saved_in_a_sentence_for_people(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)
    core.config_store.told = Message(
        "settings_file_has_mistake", "There is a mistake in line {line}.", line=3
    )
    body = await (await v2_client.get(SYSTEM)).json()
    assert body["config_error"] == "There is a mistake in line 3."
    assert body["config_error_message"] == {
        "key": "settings_file_has_mistake",
        "params": {"line": 3},
    }


async def test_get_says_how_ledfx_was_installed(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    system = "ledfx.api.v2.models.system"
    for frozen, container in ((True, False), (False, True)):
        monkeypatch.setattr(f"{system}.currently_frozen", lambda is_so=frozen: is_so)
        monkeypatch.setattr(
            f"{system}.runs_in_container", lambda is_so=container: is_so
        )
        body = await (await v2_client.get(SYSTEM)).json()
        assert (body["frozen"], body["container"]) == (frozen, container)


async def test_the_platform_does_not_name_the_computer(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = platform.uname()._replace(node="annas-laptop")
    monkeypatch.setattr(platform, "uname", lambda: named)
    monkeypatch.setattr(platform, "_platform_cache", {})
    body = await (await v2_client.get(SYSTEM)).json()
    # Not named.system: on macOS that is "Darwin", and the platform "macOS-…".
    assert body["platform"] == platform.platform()
    assert "annas-laptop" not in json.dumps(body)


async def test_asking_for_the_platform_does_not_hold_up_the_event_loop(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked_in: list[threading.Thread] = []

    def slow_platform() -> str:
        asked_in.append(threading.current_thread())
        return "Windows-11"

    monkeypatch.setattr("ledfx.api.v2.routes.system.platform", slow_platform)
    body = await (await v2_client.get(SYSTEM)).json()
    assert body["platform"] == "Windows-11"
    assert threading.current_thread() not in asked_in


async def test_get_says_what_the_silence_scene_does(v2_client: Client) -> None:
    shown = ShownSilence(
        state="silence_active",
        audio_silent=True,
        reason="audio",
        recovery_pending=True,
        lights_let_go=False,
    )
    core_of(v2_client).silence_scene = MagicMock(shown=shown)

    body = await (await v2_client.get(SYSTEM)).json()

    assert body["silence_scene"] == shown._asdict()


async def test_get_says_that_a_changed_setting_waits_for_a_restart(
    v2_client: Client,
) -> None:
    for port, waits in ((9999, True), (8888, False)):
        await v2_client.patch("/api/v2/config", json={"port": port})

        body = await (await v2_client.get(SYSTEM)).json()

        assert body["restart_required"] is waits


@pytest.mark.parametrize("safe_mode", [False, True])
async def test_pause_is_a_value(v2_client: Client, safe_mode: bool) -> None:
    core = core_of(v2_client)
    if safe_mode:  # nothing is stored, so it works there too
        enter_safe_mode(core)

    for paused in (True, True, False):  # sent twice, it stays paused
        resp = await v2_client.patch(SYSTEM, json={"sending_paused": paused})
        assert resp.status == 200
        assert (await resp.json())["sending_paused"] is paused
        assert core.virtuals.paused is paused
        body = await (await v2_client.get(SYSTEM)).json()
        assert body["sending_paused"] is paused

    fired = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert [e.paused for e in fired if isinstance(e, GlobalPauseEvent)] == [
        True,
        True,
        False,
    ]


@pytest.mark.parametrize("safe_mode", [False, True])
async def test_the_lights_go_off_and_on(v2_client: Client, safe_mode: bool) -> None:
    core = core_of(v2_client)
    if safe_mode:
        enter_safe_mode(core)

    for off in (True, True, False):
        resp = await v2_client.patch(SYSTEM, json={"lights_off": off})
        assert resp.status == 200
        body = await resp.json()
        assert body["lights_off"] is off
        assert body["sending_paused"] is False
        assert core.devices.lights_off is off
        assert (await (await v2_client.get(SYSTEM)).json())["lights_off"] is off


async def test_both_can_change_at_once(v2_client: Client) -> None:
    both = {"lights_off": True, "sending_paused": True}
    resp = await v2_client.patch(SYSTEM, json=both)
    assert both.items() <= (await resp.json()).items()


async def test_an_empty_patch_changes_nothing(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.virtuals.set_paused(True)
    core.events.fire_event.reset_mock()

    resp = await v2_client.patch(SYSTEM, json={})

    assert (await resp.json())["sending_paused"] is True
    core.events.fire_event.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [{"sending_paused": 1}, {"lights_off": None}, {"paused": True}, {"name": "x"}],
)
async def test_patch_refuses_anything_else(
    v2_client: Client, body: dict[str, object]
) -> None:
    resp = await v2_client.patch(SYSTEM, json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", *body]


# --- a newer release ------------------------------------------------------------

UPDATE = f"{SYSTEM}/update"
CHECK = f"{UPDATE}/check"
RELEASES = "https://github.com/LedFx/LedFx/releases"


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """What GitHub answers: a release of three days ago, once with_latest() named it."""
    monkeypatch.setenv("IS_RELEASE", "true")
    download = MagicMock(side_effect=OSError("no network"))
    monkeypatch.setattr("ledfx.updates.download_from_github", download)
    return download


def with_latest(github: MagicMock, version: str) -> None:
    published = datetime.datetime.now(UTC) - datetime.timedelta(days=3, hours=1)
    release = {
        "tag_name": f"v{version}",
        "published_at": published.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "html_url": f"{RELEASES}/tag/v{version}",
        "body": "### Features\r\n\r\n* **page:** says it ([#1](https://example.com/1))",
    }
    github.side_effect = None
    github.return_value = json.dumps(release).encode()


@pytest.mark.parametrize(
    ("version", "status"), [("99.0.0", "available"), ("3.0.0", "up_to_date")]
)
async def test_a_check_names_the_latest_release_and_ledfx_remembers_it(
    v2_client: Client,
    github: MagicMock,
    version: str,
    status: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A candidate would ask a second time.
    monkeypatch.setattr("ledfx.updates.PROJECT_VERSION", "3.0.0")
    with_latest(github, version)
    before = datetime.datetime.now(UTC)

    resp = await v2_client.post(CHECK)

    assert resp.status == 200
    body = await resp.json()
    checked_at = datetime.datetime.fromisoformat(body.pop("checked_at"))
    assert before <= checked_at <= datetime.datetime.now(UTC)
    assert body == {
        "status": status,
        "current_version": PROJECT_VERSION,
        "latest": {
            "version": version,
            "age_days": 3,
            "url": f"{RELEASES}/tag/v{version}",
            "notes": "Features\n\n- page: says it (#1)",
        },
        "last_check_failed": False,
        "installation": "source",
        "can_install": False,
        "cannot_install_reason": ANY,
        "cannot_install_reason_message": {"key": INSTALLED_OTHERWISE.key, "params": {}},
        "install_job_id": None,
        "last_install": None,
    }
    known = await (await v2_client.get(UPDATE)).json()
    del known["checked_at"]
    assert known == body
    github.assert_called_once()


async def test_reading_what_ledfx_knows_asks_nobody(
    v2_client: Client, github: MagicMock
) -> None:
    core_of(v2_client).config.check_for_updates = True
    body = await (await v2_client.get(UPDATE)).json()
    assert (body["status"], body["latest"], body["checked_at"]) == (
        "not_checked",
        None,
        None,
    )
    github.assert_not_called()


async def test_a_check_that_fails_says_so(v2_client: Client, github: MagicMock) -> None:
    body = await (await v2_client.post(CHECK)).json()
    assert (body["status"], body["latest"]) == ("check_failed", None)
    assert body["last_check_failed"] is True


# --- installing it --------------------------------------------------------------

INSTALL = f"{UPDATE}/install"
PACKAGE = SignedPackage("99.0.0", "99.0.0", package_name("99.0.0"), 1000, "0" * 64)


class Installing:
    """Stands in for install_update: it does what the test says."""

    def __init__(self) -> None:
        self.packages: list[SignedPackage] = []
        self.tell: Tell | None = None
        self.goes_on = asyncio.Event()
        self.error: LedFxError | None = None

    async def __call__(
        self, ledfx: MagicMock, package: SignedPackage, tell: Tell
    ) -> StartedInstall:
        self.packages.append(package)
        self.tell = tell
        tell(InstallStep("downloading", 0))
        await self.goes_on.wait()
        if self.error is not None:
            raise self.error
        started_at = datetime.datetime(2026, 12, 27, tzinfo=UTC)
        return StartedInstall(PROJECT_VERSION, package.version, started_at)


@pytest.fixture
async def installing(
    v2_client: Client, github: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> Installing:
    """LedFx is one that the setup installed, and it has looked for updates."""
    for user in ("ledfx.updates", "ledfx.api.v2.routes.system"):
        monkeypatch.setattr(f"{user}.installation_kind", lambda: "windows_setup")
    monkeypatch.setattr("ledfx.updates.signed_package", MagicMock(return_value=PACKAGE))
    installing = Installing()
    monkeypatch.setattr("ledfx.api.v2.install_job.install_update", installing)
    with_latest(github, "99.0.0")
    await v2_client.post(CHECK)
    # LedFx answers before it has checked the list of the new version.
    checking: threading.Thread = core_of(v2_client).updates._checking_list
    await asyncio.to_thread(checking.join, 5)
    return installing


async def update_of(client: Client) -> dict[str, object]:
    return await (await client.get(UPDATE)).json()


async def test_who_asks_meanwhile_gets_the_job_whatever_becomes_of_the_look(
    v2_client: Client, installing: Installing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As when somebody turns check_for_updates off after the first press."""
    jobs = v2_client.app[JOBS_KEY]
    first: list[str] = []

    async def work() -> None:
        await installing.goes_on.wait()

    async def look() -> SignedPackage:
        first.append(jobs.start("install-update", work()).id)
        raise Conflict(NONE_KNOWN)

    monkeypatch.setattr(core_of(v2_client).updates, "package_to_install", look)
    resp = await v2_client.post(INSTALL)
    assert resp.status == 202
    assert [(await resp.json())["id"]] == first
    installing.goes_on.set()


async def test_two_presses_at_once_start_one_job(
    v2_client: Client, installing: Installing
) -> None:
    both = await asyncio.gather(v2_client.post(INSTALL), v2_client.post(INSTALL))
    assert len({(await resp.json())["id"] for resp in both}) == 1
    installing.goes_on.set()


async def test_only_the_confirmed_version_is_installed(
    v2_client: Client, github: MagicMock, installing: Installing
) -> None:
    core, jobs = core_of(v2_client), v2_client.app[JOBS_KEY]
    with pytest.raises(Conflict) as other:
        await start_install(core, jobs, confirmed="98.0.0")
    assert other.value.message is not None
    assert other.value.message.key == "update_is_another_now"
    assert not installing.packages
    job = await start_install(core, jobs, confirmed="99.0.0")
    # The one that runs isn't given for another version either.
    with pytest.raises(Conflict):
        await start_install(core, jobs, confirmed="98.0.0")
    assert (await start_install(core, jobs, confirmed="99.0.0")).id == job.id
    assert (await start_install(core, jobs)).id == job.id
    installing.goes_on.set()
    await jobs.wait_for_end(job.id)
    assert installing.packages == [PACKAGE]


async def job_of(client: Client, job_id: object) -> dict[str, object]:
    return await (await client.get(f"/api/v2/jobs/{job_id}")).json()


async def test_an_update_is_a_job_that_everybody_can_follow(
    v2_client: Client, installing: Installing
) -> None:
    resp = await v2_client.post(INSTALL)
    assert resp.status == 202
    job = await resp.json()
    assert (job["kind"], job["status"]) == ("install-update", "running")

    # A second press gets the same one, and so does a page that is opened now.
    assert (await (await v2_client.post(INSTALL)).json())["id"] == job["id"]
    assert (await update_of(v2_client))["install_job_id"] == job["id"]
    assert installing.packages == [PACKAGE]

    assert installing.tell is not None
    installing.tell(InstallStep("downloading", 42))
    shown = await job_of(v2_client, job["id"])
    assert shown["progress"] == {"doing": "downloading", "percent": 42}
    assert shown["can_cancel"] is True

    installing.tell(InstallStep("checking"))
    shown = await job_of(v2_client, job["id"])
    assert shown["progress"] == {"doing": "checking", "percent": None}
    assert shown["can_cancel"] is False
    refused = await v2_client.post(f"/api/v2/jobs/{job['id']}/cancel")
    await expect_problem(refused, 409, "conflict")

    installing.goes_on.set()
    await v2_client.app[JOBS_KEY].wait_for_end(job["id"])
    shown = await job_of(v2_client, job["id"])
    assert (shown["status"], shown["progress"]) == ("succeeded", None)
    # LedFx is there for a moment longer, and a page that is opened now can follow it.
    assert (await update_of(v2_client))["install_job_id"] == job["id"]
    assert shown["result"] == {
        "from_version": PROJECT_VERSION,
        "to_version": "99.0.0",
        "started_at": "2026-12-27T00:00:00Z",
    }
    # LedFx ends in a moment: a press gets the job that did it.
    assert (await (await v2_client.post(INSTALL)).json())["id"] == job["id"]
    assert installing.packages == [PACKAGE]


async def test_an_update_can_be_cancelled_and_started_again(
    v2_client: Client, installing: Installing
) -> None:
    job = await (await v2_client.post(INSTALL)).json()
    resp = await v2_client.post(f"/api/v2/jobs/{job['id']}/cancel")
    assert (await resp.json())["status"] == "cancelled"
    assert (await update_of(v2_client))["install_job_id"] is None
    again = await (await v2_client.post(INSTALL)).json()
    assert (again["status"], again["id"] == job["id"]) == ("running", False)


async def test_an_update_that_fails_says_why_and_can_be_tried_again(
    v2_client: Client, installing: Installing
) -> None:
    installing.error = NotReady(NOT_ACCEPTED(version="99.0.0"))
    installing.goes_on.set()
    job = await (await v2_client.post(INSTALL)).json()
    await v2_client.app[JOBS_KEY].wait_for_end(job["id"])
    shown = await job_of(v2_client, job["id"])
    assert shown["status"] == "failed"
    problem = shown["problem"]
    assert isinstance(problem, dict)
    assert problem["message"] == {
        "key": "update_not_accepted",
        "params": {"version": "99.0.0"},
    }
    again = await (await v2_client.post(INSTALL)).json()
    assert again["id"] != job["id"]


async def test_who_listens_hears_that_an_update_begins_and_ends(
    v2_client: Client, installing: Installing
) -> None:
    fire = core_of(v2_client).events.fire_event
    fire.reset_mock()

    def heard() -> list[Resource]:
        told = [call.args[0].resource for call in fire.call_args_list]
        fire.reset_mock()
        return [resource for resource in told if resource == Resource.UPDATE]

    job = await (await v2_client.post(INSTALL)).json()
    # LedFx has also looked anew.
    assert set(heard()) == {Resource.UPDATE}
    installing.goes_on.set()
    await v2_client.app[JOBS_KEY].wait_for_end(job["id"])
    assert heard() == [Resource.UPDATE]


async def test_can_install_and_the_install_give_the_same_reason(
    v2_client: Client, installing: Installing, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = await update_of(v2_client)
    assert shown["can_install"] is True
    assert (
        shown["cannot_install_reason"] is shown["cannot_install_reason_message"] is None
    )

    core_of(v2_client).offline_mode = True
    shown = await update_of(v2_client)
    assert shown["can_install"] is False
    problem = await expect_problem(await v2_client.post(INSTALL), 409, "conflict")
    assert problem["detail"] == shown["cannot_install_reason"]
    assert problem["message"] == shown["cannot_install_reason_message"]
    assert not installing.packages


async def test_a_release_that_was_called_back_is_not_installed(
    v2_client: Client,
    installing: Installing,
    github: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(core_of(v2_client).updates, "_fresh_until", 0.0)
    with_latest(github, PROJECT_VERSION)
    problem = await expect_problem(await v2_client.post(INSTALL), 409, "conflict")
    assert problem["message"] == {"key": "update_none_known", "params": {}}
    assert not installing.packages


async def test_without_an_answer_of_github_nothing_is_installed(
    v2_client: Client,
    installing: Installing,
    github: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(core_of(v2_client).updates, "_fresh_until", 0.0)
    github.side_effect = ConnectionError("no network")
    await expect_problem(await v2_client.post(INSTALL), 503, "unavailable")
    assert not installing.packages


@pytest.mark.parametrize(
    "failure", [None, Message("update_not_installed", "It stays as it was.")]
)
async def test_the_next_start_says_what_came_of_the_update(
    v2_client: Client, failure: Message | None
) -> None:
    started_at = datetime.datetime(2026, 12, 27, tzinfo=UTC)
    core_of(v2_client).updates.last_install = LastInstall(
        StartedInstall("3.0.0", "3.1.0", started_at), failure, is_news=True
    )
    assert (await update_of(v2_client))["last_install"] == {
        "from_version": "3.0.0",
        "to_version": "3.1.0",
        "started_at": "2026-12-27T00:00:00Z",
        "succeeded": failure is None,
        "failure_reason": None if failure is None else "It stays as it was.",
        "failure_reason_message": None
        if failure is None
        else {"key": "update_not_installed", "params": {}},
    }


async def nobody_is_asked(client: Client, github: MagicMock, status: str) -> None:
    with_latest(github, "99.0.0")
    for resp in (await client.post(CHECK), await client.get(UPDATE)):
        body = await resp.json()
        assert (body["status"], body["latest"]) == (status, None)
    github.assert_not_called()


async def test_a_check_asks_nobody_when_ledfx_is_no_release(
    v2_client: Client, github: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("IS_RELEASE")
    await nobody_is_asked(v2_client, github, "not_a_release")


@pytest.mark.parametrize("is_release", ["true", "false"])
async def test_a_check_asks_nobody_with_offline(
    v2_client: Client,
    github: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    is_release: str,
) -> None:
    monkeypatch.setenv("IS_RELEASE", is_release)
    core_of(v2_client).offline_mode = True
    await nobody_is_asked(v2_client, github, "offline")


@pytest.mark.parametrize("answer", [None, False])
async def test_without_a_yes_only_a_check_asks(
    v2_client: Client, github: MagicMock, answer: bool | None
) -> None:
    with_latest(github, "99.0.0")
    resp = await v2_client.patch("/api/v2/config", json={"check_for_updates": answer})
    assert resp.status == 200
    before = await (await v2_client.get(UPDATE)).json()
    assert (before["status"], before["latest"]) == ("turned_off", None)
    github.assert_not_called()

    found = await (await v2_client.post(CHECK)).json()
    assert (found["status"], found["latest"]["version"]) == ("available", "99.0.0")
    assert await (await v2_client.get(UPDATE)).json() == found
    github.assert_called_once()


# --- crash reports ------------------------------------------------------------


@pytest.mark.parametrize("question", ["crash_reports", "check_for_updates"])
async def test_a_client_sees_that_nobody_has_chosen_yet_and_stores_the_answer(
    v2_client: Client, question: str
) -> None:
    config = "/api/v2/config"
    before = await (await v2_client.get(config)).json()
    assert before[question] is None
    for answer in (True, False):
        resp = await v2_client.patch(config, json={question: answer})
        assert resp.status == 200
        changed = await resp.json()
        assert changed["config"][question] is answer
        assert changed["restart_required"] is False
        assert getattr(core_of(v2_client).config, question) is answer
    refused = await v2_client.patch(config, json={question: "yes"})
    assert refused.status == 422


async def test_one_change_answers_both_questions_or_none(v2_client: Client) -> None:
    config = "/api/v2/config"
    refused = {"crash_reports": True, "check_for_updates": "often"}
    assert (await v2_client.patch(config, json=refused)).status == 422
    stored = core_of(v2_client).config
    assert stored.crash_reports is stored.check_for_updates is None
    answers = {"crash_reports": True, "check_for_updates": True}
    assert (await v2_client.patch(config, json=answers)).status == 200
    stored = core_of(v2_client).config
    assert stored.crash_reports is stored.check_for_updates is True


async def test_the_example_shows_a_report(v2_client: Client) -> None:
    resp = await v2_client.get(f"{SYSTEM}/crash-report-example")
    assert resp.status == 200
    report = await resp.json()
    [error] = report["exception"]["values"]
    assert error["type"] == "OSError"
    assert report["contexts"]["os"] == {"name": platform.system()}


async def test_get_says_when_ledfx_is_offline(v2_client: Client) -> None:
    core_of(v2_client).offline_mode = True
    assert (await (await v2_client.get(SYSTEM)).json())["offline"] is True


# --- shutdown and restart -----------------------------------------------------


@pytest.mark.parametrize(("action", "exit_code"), POWER)
async def test_shutdown_and_restart_answer_and_then_stop(
    v2_client: Client, action: str, exit_code: int
) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)  # a restart is a way out of it

    assert (await v2_client.post(f"{SYSTEM}/{action}")).status == 202
    later = await v2_client.post(f"{SYSTEM}/{action}", json={"delay_s": 2.5})
    assert later.status == 202
    assert await later.read() == b""

    assert [call.args for call in core.loop.call_later.call_args_list] == [
        (0, core.stop, exit_code),
        (2.5, core.stop, exit_code),
    ]


@pytest.mark.parametrize("delay_s", [-1, 3601, "5", True, None])
@pytest.mark.parametrize(("action", "exit_code"), POWER)
async def test_a_bad_delay_is_refused(
    v2_client: Client, action: str, exit_code: int, delay_s: object
) -> None:
    resp = await v2_client.post(f"{SYSTEM}/{action}", json={"delay_s": delay_s})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "delay_s"]
    core_of(v2_client).loop.call_later.assert_not_called()


# --- notifications, logs, clients, serial ports -------------------------------


async def test_a_notification_shows_in_the_tray(v2_client: Client) -> None:
    resp = await v2_client.post(
        "/api/v2/notifications", json={"title": "Hello", "text": "world"}
    )
    assert resp.status == 204
    core_of(v2_client).icon.notify.assert_called_once_with(
        "Hello:\nworld", title="LedFx"
    )


@pytest.mark.parametrize(
    ("field", "value"), [("title", ""), ("title", "x" * 65), ("text", "x" * 181)]
)
async def test_a_notification_fits_what_windows_shows(
    v2_client: Client, field: str, value: str
) -> None:
    body = {"title": "Hello", "text": "world", field: value}
    resp = await v2_client.post("/api/v2/notifications", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", field]
    core_of(v2_client).icon.notify.assert_not_called()


async def test_a_client_writes_one_line_a_second_to_the_log(
    v2_client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, "ledfx.client_log")

    first = await v2_client.post("/api/v2/logs", json={"text": "page loaded"})
    second = await v2_client.post("/api/v2/logs", json={"text": "again"})

    assert first.status == 204
    await expect_problem(second, 429, "rate-limited")
    [line] = logged(caplog, "ledfx.client_log", logging.INFO)
    assert "page loaded" in line.getMessage()


@pytest.mark.parametrize("text", ["", "\n\u00e9", "x" * 201])
async def test_a_line_without_text_or_too_long_is_refused(
    v2_client: Client, text: str
) -> None:
    resp = await v2_client.post("/api/v2/logs", json={"text": text})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "text"]


async def test_clients_lists_who_is_connected(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = {
        "ip": "10.0.0.7",
        "name": "Phone",
        "type": "controller",
        "device_id": "d1",
        "connected_at": 1000.5,
    }
    # One that connected and has not said who it is.
    new = {
        "ip": None,
        "name": None,
        "type": "unknown",
        "device_id": None,
        "connected_at": None,
    }
    monkeypatch.setattr(
        WebsocketConnection, "client_metadata", {"c1": known, "c2": new}
    )

    resp = await v2_client.get("/api/v2/clients")

    assert resp.status == 200
    assert await resp.json() == [
        {
            "id": "c1",
            "name": "Phone",
            "client_type": "controller",
            "ip": "10.0.0.7",
            "connected_at": "1970-01-01T00:16:40.500000Z",
        },
        {
            "id": "c2",
            "name": None,
            "client_type": "unknown",
            "ip": None,
            "connected_at": None,
        },
    ]


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (5, "5"),
        (["a"], "['a']"),
        ({"a": 1}, "{'a': 1}"),
        ("half an emoji: \ud83d", "half an emoji: ?"),
        ("Phone \U0001f4f1", "Phone \U0001f4f1"),
    ],
)
async def test_clients_shows_whatever_a_client_says_it_is(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, said: object, shown: str
) -> None:
    """The websocket takes any JSON for the name."""
    monkeypatch.setattr(WebsocketConnection, "client_metadata", {})
    socket = WebsocketConnection(core_of(v2_client))
    socket.uid = "c1"
    about = {"name": said, "device_id": said, "type": "mobile"}
    socket.set_client_info_handler({"id": 1, "data": about})

    resp = await v2_client.get("/api/v2/clients")

    assert resp.status == 200
    [client] = await resp.json()
    assert client["name"] == shown


async def test_serial_ports_lists_the_ports_present_now(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        serial.tools.list_ports,
        "comports",
        lambda: [
            SimpleNamespace(device="/dev/ttyUSB0"),
            SimpleNamespace(device="COM3"),
        ],
    )
    resp = await v2_client.get("/api/v2/serial-ports")
    assert resp.status == 200
    assert await resp.json() == [{"id": "/dev/ttyUSB0"}, {"id": "COM3"}]
