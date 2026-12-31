"""Startup failures must fail CLI/packaging checks, while normal exits stay clean."""

import argparse
import asyncio
import json
import sys
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest

from ledfx import __main__ as cli
from ledfx.assets import AssetWork
from ledfx.audio_service import AudioService
from ledfx.configuration.models import LedFxConfig
from ledfx.core import NOTHING_NEW, LedFxCore
from ledfx.drawing import Drawing
from ledfx.log_queue import LogQueue
from ledfx.power import UPDATE_EXIT_CODE
from ledfx.updates import Updates, UpdateStatus

if TYPE_CHECKING:
    import pystray


@pytest.fixture
def cli_args(monkeypatch: pytest.MonkeyPatch) -> argparse.Namespace:
    args = argparse.Namespace(
        config="unused",
        host="127.0.0.1",
        port=0,
        port_s=0,
        ci_smoke_test=False,
        clear_config=False,
        clear_effects=False,
        offline_mode=True,
        open_ui=False,
        pause_all=False,
        dump_schemas=None,
        dump_v2_schemas=None,
        dump_asyncapi=None,
        dump_openapi=None,
        support_package=None,
        loglevel=0,
        crash_reports=None,
        check_for_updates=None,
        sentry_test=False,
        tray=False,
        no_tray=True,
    )
    monkeypatch.setattr(cli, "parse_args", lambda: args)
    return args


@pytest.fixture
def closed_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """One in which this user can't open the log."""
    refused = Mock(side_effect=PermissionError(13, "Permission denied"))
    monkeypatch.setattr(cli, "RotatingFileHandler", refused)
    for name in ("getuid", "getgid"):  # Windows has neither
        monkeypatch.setattr(f"os.{name}", lambda: 1000, raising=False)
    return str(tmp_path)


def test_a_container_that_cannot_write_its_settings_names_user_and_folder(
    closed_folder: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "runs_in_container", lambda: True)
    with pytest.raises(SystemExit) as stopped:
        cli.setup_logging(0, closed_folder)
    said = stopped.value.code
    assert isinstance(said, str)  # Python prints it, and the exit code is 1
    assert said.endswith(f" chown -R 1000:1000 {closed_folder}")


def test_that_advice_is_for_containers_only(
    closed_folder: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "runs_in_container", lambda: False)
    with pytest.raises(PermissionError):
        cli.setup_logging(0, closed_folder)


@pytest.mark.parametrize(
    "codes,smoke,expected",
    [
        ([1], False, 1),
        ([2], False, 0),
        ([3], False, 0),
        ([6], False, 0),
        ([UPDATE_EXIT_CODE], False, 0),
        ([5], True, 0),
        ([5], False, 5),
        ([4, 5], True, 0),
        ([4, 1], False, 1),
        ([None], False, 1),
    ],
)
def test_entry_point_preserves_shutdown_and_restart(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    codes: list[int | None],
    smoke: bool,
    expected: int,
):
    cli_args.ci_smoke_test = smoke
    core = Mock(ready_update=None)
    core.start.side_effect = codes
    factory = Mock(return_value=core)
    monkeypatch.setattr(cli, "LedFxCore", factory)
    assert cli.entry_point() == expected
    assert factory.call_count == len(codes)
    # Each core's loop is closed before the next core is made.
    assert core.mock_calls == [
        call.start(open_ui=False, pause_all=False),
        call.loop.close(),
    ] * len(codes)


@pytest.mark.parametrize("ends_with", [2, 3, 4, 6, UPDATE_EXIT_CODE])
def test_an_update_is_installed_last_unless_somebody_quits_ledfx(
    cli_args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, ends_with: int
) -> None:
    core = Mock()
    core.start.return_value = ends_with
    factory = Mock(return_value=core)
    monkeypatch.setattr(cli, "LedFxCore", factory)
    hand_over = Mock(return_value=UPDATE_EXIT_CODE)
    monkeypatch.setattr(cli, "hand_over", hand_over)
    core.attach_mock(hand_over, "hand_over")

    assert cli.entry_point() == 0

    factory.assert_called_once()
    then = [call.hand_over(core, core.ready_update)]
    assert core.mock_calls == [
        call.start(open_ui=False, pause_all=False),
        call.loop.close(),
        *(then if ends_with in (4, UPDATE_EXIT_CODE) else []),
    ]


def test_ledfx_starts_again_when_the_update_cannot_be_installed(
    cli_args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_args.pause_all = True
    first = Mock()
    first.start.return_value = UPDATE_EXIT_CODE
    first.virtuals.paused = False
    second = Mock(ready_update=None)
    second.start.return_value = 3
    monkeypatch.setattr(cli, "LedFxCore", Mock(side_effect=[first, second]))
    monkeypatch.setattr(cli, "hand_over", Mock(return_value=4))
    assert cli.entry_point() == 0
    second.start.assert_called_once_with(open_ui=False, pause_all=False)


@pytest.mark.parametrize(
    ("option", "answer"), [(None, None), ("yes", True), ("no", False)]
)
@pytest.mark.parametrize("question", ["crash_reports", "check_for_updates"])
def test_an_answer_counts_for_the_first_start_only(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    option: str | None,
    answer: bool | None,
) -> None:
    """A client that changes it and restarts LedFx has the last word."""
    setattr(cli_args, question, option)
    core = Mock(ready_update=None)
    core.start.side_effect = [4, 4, 2]
    factory = Mock(return_value=core)
    monkeypatch.setattr(cli, "LedFxCore", factory)
    cli.entry_point()
    answers = [made.kwargs[question] for made in factory.call_args_list]
    assert answers == [answer, None, None]


@pytest.mark.parametrize("option", ["clear_config", "clear_effects"])
def test_what_is_cleared_at_the_first_start_stays_after_a_restart(
    cli_args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    """A client can import a config, or start effects, before it restarts LedFx."""
    setattr(cli_args, option, True)
    core = Mock(ready_update=None)
    core.start.side_effect = [4, 4, 2]
    factory = Mock(return_value=core)
    monkeypatch.setattr(cli, "LedFxCore", factory)
    cli.entry_point()
    cleared = [made.kwargs[option] for made in factory.call_args_list]
    assert cleared == [True, False, False]


@pytest.mark.parametrize(
    ("option", "paused_at_the_restart", "pauses_again"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_pause_all_lasts_until_a_client_sends_to_the_lights_again(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    option: bool,
    paused_at_the_restart: bool,
    pauses_again: bool,
) -> None:
    cli_args.pause_all = option
    core = Mock(ready_update=None)
    core.virtuals.paused = paused_at_the_restart
    core.start.side_effect = [4, 2]
    monkeypatch.setattr(cli, "LedFxCore", Mock(return_value=core))
    cli.entry_point()
    assert core.start.call_args_list == [
        call(open_ui=False, pause_all=option),
        call(open_ui=False, pause_all=pauses_again),
    ]


@pytest.mark.parametrize(("code", "expected"), [(1, 1), (2, 0)])
def test_pause_all_lets_a_start_end_before_there_are_virtuals(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    expected: int,
) -> None:
    cli_args.pause_all = True
    core = Mock(spec=["start", "loop"])
    core.start.return_value = code
    monkeypatch.setattr(cli, "LedFxCore", Mock(return_value=core))
    assert cli.entry_point() == expected
    core.loop.close.assert_called_once()


def test_the_crash_test_crashes_once_the_answer_is_known(
    cli_args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_args.sentry_test = True
    factory = Mock()
    monkeypatch.setattr(cli, "LedFxCore", factory)
    with pytest.raises(ZeroDivisionError):
        cli.entry_point()
    factory.assert_called_once()
    factory.return_value.start.assert_not_called()


def test_console_main_returns_startup_failure(
    cli_args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(cli.config_helpers, "ensure_config_directory", Mock())
    for name in ("setup_logging", "read_ledfx_dotenv"):
        monkeypatch.setattr(cli, name, Mock())
    monkeypatch.setattr(cli, "have_psutil", False)
    monkeypatch.setattr(cli, "currently_frozen", lambda: False)
    monkeypatch.setattr(cli, "_LOGGER", Mock(isEnabledFor=Mock(return_value=False)))
    monkeypatch.setattr(cli, "entry_point", Mock(return_value=1))
    assert cli.main() == 1


def test_tray_entry_point_still_stops_icon(
    cli_args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
):
    core = Mock(ready_update=None)
    core.start.return_value = 3
    monkeypatch.setattr(cli, "LedFxCore", Mock(return_value=core))
    icon = Mock()
    assert cli.entry_point(icon) == 0
    assert icon.visible
    icon.stop.assert_called_once()


@pytest.mark.parametrize(
    "codes,smoke,expected",
    [
        ([1], False, 1),
        ([2], False, 0),
        ([3], False, 0),
        ([6], False, 0),
        ([UPDATE_EXIT_CODE], False, 0),
        ([5], True, 0),
        ([5], False, 5),
        ([4, 1], False, 1),
        ([None], False, 1),
    ],
)
def test_tray_main_returns_setup_thread_exit_code(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    codes: list[int | None],
    smoke: bool,
    expected: int,
) -> None:
    cli_args.tray, cli_args.no_tray, cli_args.ci_smoke_test = True, False, smoke
    monkeypatch.setattr(cli.config_helpers, "ensure_config_directory", Mock())
    for name in ("setup_logging", "read_ledfx_dotenv"):
        monkeypatch.setattr(cli, name, Mock())
    monkeypatch.setattr(cli, "have_psutil", False)
    monkeypatch.setattr(cli, "_LOGGER", Mock(isEnabledFor=Mock(return_value=False)))
    from PIL import Image

    monkeypatch.setattr(Image, "open", Mock())
    core = Mock(ready_update=None)
    core.start.side_effect = codes
    monkeypatch.setattr(cli, "LedFxCore", Mock(return_value=core))
    stopped = threading.Event()
    icon = Mock(SETUP_THREAD_TIMEOUT=2)
    icon.stop.side_effect = stopped.set
    workers: list[threading.Thread] = []

    def run(*, setup: Callable[[Mock], object]) -> None:
        # pystray discards setup's return and exits its loop once stop is called.
        worker = threading.Thread(target=setup, args=(icon,))
        workers.append(worker)
        worker.start()
        assert stopped.wait(2)

    icon.run.side_effect = run
    monkeypatch.setitem(
        sys.modules, "pystray", SimpleNamespace(Icon=Mock(return_value=icon))
    )
    if sys.platform == "darwin":
        monkeypatch.setitem(
            sys.modules, "ledfx.mac_tray", SimpleNamespace(Icon=Mock(return_value=icon))
        )
    try:
        assert cli.main() == expected
        assert icon.visible and stopped.is_set()
        assert workers[0].ident != threading.get_ident()
        assert not workers[0].is_alive()
    finally:
        for worker in workers:
            worker.join(2)


@pytest.mark.parametrize("error", [RuntimeError("native startup failed"), None])
async def test_startup_exception_causes_failed_shutdown(error: RuntimeError | None):
    core = Mock()
    core.async_start = AsyncMock(side_effect=error)
    await LedFxCore._start_or_stop_on_failure(core, open_ui=False, pause_all=False)
    if error is not None:
        core.stop.assert_called_once_with(1)
        assert core.loop_exception_handler.call_args.args[1]["exception"] is error
    else:
        core.stop.assert_not_called()


async def test_a_cancelled_startup_does_not_stop_ledfx():
    core = Mock()
    core.async_start = AsyncMock(side_effect=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await LedFxCore._start_or_stop_on_failure(core, open_ui=False, pause_all=False)
    core.stop.assert_not_called()


def test_failing_startup_stops_event_loop(monkeypatch: pytest.MonkeyPatch):
    import asyncio

    core = object.__new__(LedFxCore)
    core.loop = asyncio.new_event_loop()
    core.exit_code = None

    async def fail_start(open_ui: bool, pause_all: bool):
        raise RuntimeError("native startup check failed")

    async def stop(exit_code: int):
        core.exit_code = exit_code
        core.loop.stop()

    monkeypatch.setattr(core, "async_start", fail_start)
    monkeypatch.setattr(core, "async_stop", stop)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        assert core.start() == 1
    finally:
        watchdog.cancel()
        core.loop.close()


class FakeTrayIcon:
    """Stands in for pystray.Icon: holds the menu LedFx builds, shows nothing."""

    HAS_NOTIFICATION = True
    SETUP_THREAD_TIMEOUT = 2.0

    def __init__(self) -> None:
        self.menu: pystray.Menu | None = None
        self.visible = False
        self.notifications: list[str] = []
        self.stopped = threading.Event()

    def run(self, setup: Callable[["FakeTrayIcon"], None]) -> None:
        # Like pystray: setup runs on its own thread, and run returns once
        # something calls stop.
        setup_thread = threading.Thread(target=setup, args=(self,))
        setup_thread.start()
        assert self.stopped.wait(5), "the tray was never stopped"

    def stop(self) -> None:
        self.stopped.set()

    def notify(self, message: str, title: str) -> None:
        self.notifications.append(message)

    def click(self, action: str) -> None:
        """Choose the menu item with this method of LedFxCore the way pystray does:
        call it with the icon."""
        assert self.menu is not None, "LedFx built no tray menu"
        for item in self.menu.items:
            if getattr(item._action, "__name__", None) == action:
                item(self)
                return
        raise LookupError(f"no tray menu item for {action}")


@pytest.fixture
def tray_without_display(monkeypatch: pytest.MonkeyPatch) -> FakeTrayIcon:
    """A fake tray icon, with pystray importable on a machine with no display.

    pystray picks a desktop backend on import, which fails headless; its
    dummy backend still gives the real Menu and MenuItem LedFx builds.
    """
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    return FakeTrayIcon()


def _core_with_tray_menu(icon: FakeTrayIcon) -> LedFxCore:
    """A core with the real tray menu, start and stop, and nothing to run."""
    core = object.__new__(LedFxCore)
    core.loop = asyncio.new_event_loop()
    core.icon = icon
    core.exit_code = None
    core.offline_mode = False
    core.config_dir = "unused"
    # What core.config reads.
    core.config_store = MagicMock(data=LedFxConfig(check_for_updates=True))
    core.updates = Updates(core)
    # What async_stop shuts down: nothing is running, so stand-ins will do.
    core.audio_device_monitor = None
    core._local_players = []
    core.preview_sampler = MagicMock()
    core.drawing = Drawing()
    core.events = MagicMock()
    core.audio_service = MagicMock(spec=AudioService)
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.asset_work = MagicMock(spec=AssetWork)
    core.log_queue = MagicMock(spec=LogQueue)
    core.setup_icon_menu()
    return core


def _start_by_choosing_quit(
    core: LedFxCore, icon: FakeTrayIcon, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Make the core's startup the user choosing "Quit LedFx" in the tray."""

    async def user_quits_from_the_tray(open_ui: bool, pause_all: bool) -> None:
        icon.click("quit_from_tray")

    monkeypatch.setattr(core, "async_start", user_quits_from_the_tray)


def test_tray_quit_is_a_clean_shutdown_not_a_restart(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
) -> None:
    icon = tray_without_display
    core = _core_with_tray_menu(icon)
    _start_by_choosing_quit(core, icon, monkeypatch)
    build_core = Mock(return_value=core)
    monkeypatch.setattr(cli, "LedFxCore", build_core)
    try:
        assert cli.entry_point(icon) == 0
    finally:
        core.loop.close()
    assert build_core.call_count == 1, "Quit restarted LedFx"
    assert build_core.call_args.kwargs["icon"] is icon
    assert icon.stopped.is_set()


def _main_with_tray(
    icon: FakeTrayIcon, args: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> Mock:
    """Let main() show this icon. Returns what makes it."""
    args.tray, args.no_tray = True, False
    monkeypatch.setattr(cli.config_helpers, "ensure_config_directory", Mock())
    for name in ("setup_logging", "read_ledfx_dotenv"):
        monkeypatch.setattr(cli, name, Mock())
    monkeypatch.setattr(cli, "have_psutil", False)
    monkeypatch.setattr(cli, "_LOGGER", Mock(isEnabledFor=Mock(return_value=False)))
    tray_icon_class = Mock(return_value=icon)
    monkeypatch.setattr("pystray.Icon", tray_icon_class)
    if sys.platform == "darwin":
        monkeypatch.setattr("ledfx.mac_tray.Icon", tray_icon_class)
    return tray_icon_class


def test_tray_quit_exits_the_process_with_status_0(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
) -> None:
    icon = tray_without_display
    tray_icon_class = _main_with_tray(icon, cli_args, monkeypatch)
    core = _core_with_tray_menu(icon)
    _start_by_choosing_quit(core, icon, monkeypatch)
    monkeypatch.setattr(cli, "LedFxCore", Mock(return_value=core))
    try:
        # __main__ runs sys.exit(main()): anything but an int (or None)
        # there is printed and exits with status 1.
        assert cli.main() == 0
    finally:
        core.loop.close()
    tray_icon_class.assert_called_once()


@pytest.mark.parametrize("quit_before", [False, True])
def test_an_error_before_the_loop_runs_ends_ledfx_with_its_tray(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
    quit_before: bool,
) -> None:
    """The icon stayed, without LedFx, and "Quit LedFx" did nothing."""
    icon = tray_without_display
    _main_with_tray(icon, cli_args, monkeypatch)
    made: list[LedFxCore] = []

    def fail(icon: FakeTrayIcon, **options: object) -> LedFxCore:
        made.append(_core_with_tray_menu(icon))
        if quit_before:
            icon.click("quit_from_tray")
        raise RuntimeError("no LedFx today")

    monkeypatch.setattr(cli, "LedFxCore", fail)
    try:
        # On the main thread: a LedFx for Windows shows a window for it there.
        with pytest.raises(RuntimeError, match="no LedFx today"):
            cli.main()
    finally:
        made[0].loop.close()
    assert icon.stopped.is_set()


def test_tray_quit_counts_before_the_loop_runs(
    cli_args: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
) -> None:
    """The menu is there before the page is."""
    icon = tray_without_display
    _main_with_tray(icon, cli_args, monkeypatch)
    core = _core_with_tray_menu(icon)
    monkeypatch.setattr(core, "async_start", AsyncMock())
    icon.click("quit_from_tray")
    monkeypatch.setattr(cli, "LedFxCore", Mock(return_value=core))
    try:
        assert cli.main() == 0
    finally:
        core.loop.close()
    assert icon.stopped.is_set()


@pytest.mark.parametrize("from_tray", [True, False])
@pytest.mark.parametrize(
    ("answer", "status", "opened"),
    [
        (
            {
                "tag_name": "v99.0.0",
                "published_at": "2026-01-02T03:04:05Z",
                "html_url": "https://github.com/LedFx/LedFx/releases/tag/v99.0.0",
            },
            "available",
            ["https://github.com/LedFx/LedFx/releases/tag/v99.0.0"],
        ),
        (None, "check_failed", []),
        (
            {
                "tag_name": "v3.0.0",
                "published_at": "2026-01-02T03:04:05Z",
                "html_url": "https://github.com/LedFx/LedFx/releases/tag/current",
            },
            "up_to_date",
            [],
        ),
    ],
)
def test_an_update_shows_in_the_tray_and_the_rest_only_on_request(
    from_tray: bool,
    answer: dict[str, str] | None,
    status: UpdateStatus,
    opened: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    # A candidate would ask a second time.
    monkeypatch.setattr("ledfx.updates.PROJECT_VERSION", "3.0.0")
    response = json.dumps(answer).encode() if answer else OSError("no network")
    monkeypatch.setattr(
        "ledfx.updates.download_from_github", Mock(side_effect=[response])
    )
    browser = Mock()
    monkeypatch.setattr(webbrowser, "get", lambda: browser)
    core = _core_with_tray_menu(tray_without_display)
    try:
        core.check_and_notify_updates(asked_by_user=from_tray)
    finally:
        core.loop.close()

    said = tray_without_display.notifications
    # On request it says first that it looks, and then always what it found.
    assert len(said) == (2 if from_tray else len(opened))
    if status == "available":
        assert "99.0.0" in said[-1]
    elif from_tray:
        assert said[-1] == NOTHING_NEW[status]
    # At startup the page stays closed: it opened at every start (#1762).
    opened_now = [call.args[0] for call in browser.open.call_args_list]
    assert opened_now == (opened if from_tray else [])


def test_the_tray_tells_of_a_version_once_however_often_ledfx_looks(
    monkeypatch: pytest.MonkeyPatch, tray_without_display: FakeTrayIcon
) -> None:
    """LedFx looks once a day. Whoever asks in the menu is told again."""
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr("ledfx.updates.FRESH_SECONDS", 0)
    versions = ["98.0.0", "98.0.0", "99.0.0", "99.0.0"]
    answers = [
        json.dumps(
            {
                "tag_name": f"v{version}",
                "published_at": "2026-01-02T03:04:05Z",
                "html_url": "https://github.com/LedFx/LedFx/releases",
            }
        ).encode()
        for version in versions
    ]
    monkeypatch.setattr("ledfx.updates.download_from_github", Mock(side_effect=answers))
    monkeypatch.setattr(webbrowser, "get", Mock())
    core = _core_with_tray_menu(tray_without_display)
    try:
        for _ in range(3):
            core.check_and_notify_updates()
        core.check_and_notify_updates(asked_by_user=True)
    finally:
        core.loop.close()
    first, second, _checking, asked_for = tray_without_display.notifications
    assert ("98.0.0" in first, "99.0.0" in second) == (True, True)
    assert asked_for == second


def test_with_offline_the_tray_asks_nobody_and_opens_nothing(
    monkeypatch: pytest.MonkeyPatch, tray_without_display: FakeTrayIcon
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    download, browser = Mock(), Mock()
    monkeypatch.setattr("ledfx.updates.download_from_github", download)
    monkeypatch.setattr(webbrowser, "get", lambda: browser)
    icon = tray_without_display
    core = _core_with_tray_menu(icon)
    core.offline_mode = True
    try:
        icon.click("check_for_updates_from_tray")
    finally:
        core.loop.close()
    download.assert_not_called()
    browser.open.assert_not_called()
    [said] = icon.notifications
    assert "--offline" in said


@pytest.mark.parametrize("answer", [None, False])
@pytest.mark.parametrize("from_tray", [False, True])
def test_without_a_yes_only_the_tray_menu_checks(
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
    from_tray: bool,
    answer: bool | None,
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    download = Mock(side_effect=OSError("no network"))
    monkeypatch.setattr("ledfx.updates.download_from_github", download)
    core = _core_with_tray_menu(tray_without_display)
    core.config.check_for_updates = answer
    try:
        core.check_and_notify_updates(asked_by_user=from_tray)
    finally:
        core.loop.close()
    assert download.call_count == from_tray


def test_tray_check_for_update_says_that_this_is_no_release(
    monkeypatch: pytest.MonkeyPatch, tray_without_display: FakeTrayIcon
) -> None:
    monkeypatch.delenv("IS_RELEASE", raising=False)
    icon = tray_without_display
    core = _core_with_tray_menu(icon)
    try:
        icon.click("check_for_updates_from_tray")
    finally:
        core.loop.close()
    _checking, found = icon.notifications
    assert found == NOTHING_NEW["not_a_release"]
