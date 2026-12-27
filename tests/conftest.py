import asyncio
import atexit
import contextlib
import faulthandler
import gc
import importlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from weakref import WeakSet

import pytest
import requests
from lifx_emulator import EmulatedLifxServer
from lifx_emulator.devices import DeviceManager
from lifx_emulator.factories import create_device
from lifx_emulator.repositories import DeviceRepository

from ledfx.effects import Effect
from ledfx.http_manager import forget_finished_apps
from ledfx.loop_thread import raise_off_the_loop
from tests.test_definitions.audio_configs import get_ledfx_audio_configs
from tests.test_utilities import (
    audio_input_guard,
    bind_once,
    fake_sounddevice,
    loopback_guard,
)
from tests.test_utilities.consts import BASE_PORT, SERVER_PATH
from tests.test_utilities.refusals import RECORD_VARIABLE, Refusals
from tests.test_utilities.running_ledfx import LISTENING
from tests.test_utilities.test_utils import TEST_CONFIG_DIR, APITestCase
from tests.test_utilities.what_stays import freeze_modules_and_tests

if TYPE_CHECKING:
    from xdist.workermanage import WorkerController

    from ledfx.virtuals import Virtual

# Every v2 response is checked against its declared type and status. Set
# before the LedFx subprocess starts, so the live server checks too.
os.environ["LEDFX_API_VALIDATE_RESPONSES"] = "1"

# A folder that somebody tries a language with is not for the tests.
os.environ.pop("LEDFX_TRANSLATIONS", None)

# Nothing the tests do may reach another machine, or this one's audio devices.
# LedFx processes that they start inherit the variable, and guard themselves
# (guarded_ledfx.py).
_refusals_fd, _refusals_path = tempfile.mkstemp(prefix="ledfx-refusals-")
os.close(_refusals_fd)
os.environ[RECORD_VARIABLE] = _refusals_path
_refusals = Refusals(Path(_refusals_path))
loopback_guard.install()
audio_input_guard.install()

# A call off the event loop fails the test, where users get a log line.
raise_off_the_loop()

bind_once.install()

# The live LedFx child process, and where its stdout and stderr go
ledfx: subprocess.Popen[bytes] | None = None
audio_configs: dict[str, APITestCase] | None = None  # once it has answered
LEDFX_OUT = os.path.join(TEST_CONFIG_DIR, "ledfx-stdout.log")

# LIFX emulator globals
lifx_emulator_thread = None
lifx_emulator_loop = None
lifx_emulator_server = None
# The emulator binds an OS-assigned port, so it can't collide with anything
# (e.g. a Windows winnat reservation over 56700). Set once it is listening;
# LIFX test devices pass it as their (non-schema) "port" config value.
lifx_emulator_port: int | None = None

# Test device configuration (deterministic for test assertions)
# Serial is 12 hex chars with prefix (d073d9 = matrix)
# LIFX Ceiling (pid=176, 8x8 = 64 pixels)
LIFX_TEST_SERIAL = "d073d9000001"
LIFX_TEST_MATRIX_WIDTH = 8
LIFX_TEST_MATRIX_HEIGHT = 8


def _run_lifx_emulator():
    """Run LIFX emulator in a background thread with its own event loop."""
    global lifx_emulator_loop, lifx_emulator_server

    # On Windows, the default loop stops hearing a UDP socket for good once a
    # reply goes to a client that has closed its own. This one goes on.
    lifx_emulator_loop = asyncio.SelectorEventLoop()
    asyncio.set_event_loop(lifx_emulator_loop)

    # Create emulated LIFX Ceiling (8x8 = 64 pixel matrix)
    devices = [
        create_device(
            product_id=176,  # LIFX Ceiling US
            serial=LIFX_TEST_SERIAL,
            tile_count=1,
            tile_width=LIFX_TEST_MATRIX_WIDTH,
            tile_height=LIFX_TEST_MATRIX_HEIGHT,
        ),
    ]

    # Initialize device manager and server
    repository = DeviceRepository()
    manager = DeviceManager(repository)
    lifx_emulator_server = EmulatedLifxServer(
        devices,
        manager,
        bind_address="127.0.0.1",
        port=0,
        track_activity=False,
    )

    async def run_server():
        await lifx_emulator_server.start()
        # Keep running until stopped
        while True:
            await asyncio.sleep(1)

    try:
        lifx_emulator_loop.run_until_complete(run_server())
    except asyncio.CancelledError:
        pass
    finally:
        lifx_emulator_loop.run_until_complete(lifx_emulator_server.stop())
        lifx_emulator_loop.close()


def start_lifx_emulator():
    """Start the LIFX emulator in a background thread, unless it runs."""
    global lifx_emulator_thread, lifx_emulator_port
    if lifx_emulator_port is not None:
        return
    lifx_emulator_thread = threading.Thread(target=_run_lifx_emulator, daemon=True)
    lifx_emulator_thread.start()
    # Wait for emulator to bind to port
    for _ in range(50):  # 5 second timeout
        endpoint = lifx_emulator_server and lifx_emulator_server.ipv4_endpoint
        if endpoint:
            lifx_emulator_port = endpoint[1]
            break
        time.sleep(0.1)
    else:
        pytest.fail("LIFX emulator failed to bind to UDP port")


def _stop_lifx_emulator():
    """Stop the LIFX emulator."""
    if lifx_emulator_loop and lifx_emulator_loop.is_running():

        def _cancel_all_tasks():
            for task in asyncio.all_tasks(lifx_emulator_loop):
                task.cancel()

        lifx_emulator_loop.call_soon_threadsafe(_cancel_all_tasks)
    if lifx_emulator_thread:
        lifx_emulator_thread.join(timeout=2)


def _ledfx_diagnostics(problem: str) -> str:
    """Describe a start or teardown problem with the LedFx log tail and our threads."""
    try:
        with open(LEDFX_OUT, encoding="utf-8", errors="replace") as f:
            tail = "".join(f.readlines()[-60:])
    except OSError as e:
        tail = f"(no log: {e})"
    threads = "\n".join(f"  {t!r}" for t in threading.enumerate())
    return (
        f"{problem}\nLedFx config dir: {TEST_CONFIG_DIR}\n"
        f"--- last lines of {LEDFX_OUT} ---\n{tail}\n"
        f"--- threads in the pytest process ---\n{threads}"
    )


def _reap_ledfx(grace: float) -> str | None:
    """Wait up to `grace` s for LedFx to exit, then terminate, then kill.

    Safe to call on any path, any number of times. Returns a problem
    description, or None if LedFx exited on its own in time.
    """
    global ledfx
    proc, ledfx = ledfx, None
    if proc is None or proc.poll() is not None:
        return None
    try:
        proc.wait(grace)
        return None
    except subprocess.TimeoutExpired:
        pass
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    return (
        f"LedFx (pid {proc.pid}) was still running {grace} s after shutdown; killed it"
    )


def _on_sigterm(signum: int, frame: object) -> None:
    # A SIGTERM to pytest would skip every finally and atexit: kill LedFx
    # first, then die the way SIGTERM normally would.
    _reap_ledfx(0)
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


atexit.register(_reap_ledfx, 0)  # last resort; a no-op after a clean finish


def _has_its_port() -> bool:
    """Whether the LedFx started here listens on BASE_PORT. If another one took
    the port first, that one answers the tests, and is stopped after them."""
    with open(LEDFX_OUT, encoding="utf-8", errors="replace") as f:
        return LISTENING in f.read()


def _wait_until_ready(proc: subprocess.Popen[bytes], timeout: float = 60) -> None:
    """Poll /api/info until LedFx answers; fail at once if the child dies."""
    deadline = time.monotonic() + timeout
    while True:
        if proc.poll() is not None:
            raise RuntimeError(
                f"LedFx exited with code {proc.returncode} before it was ready"
            )
        try:
            if (
                _has_its_port()
                and requests.get(f"http://{SERVER_PATH}/api/info", timeout=2).ok
            ):
                return
        except requests.RequestException:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError(f"LedFx did not answer /api/info within {timeout} s")
        time.sleep(0.1)


def _import_a_share_of_the_tests(config: pytest.Config) -> None:
    """Every worker of pytest-xdist imports every test file. The first one to do so
    compiles it, with the asserts rewritten, for __pycache__. That takes far longer
    than the import, and all workers would do it with the same file at the same time.
    So each begins with files of its own."""
    worker = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
    workers = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))
    if workers == 1:
        return
    repository = Path(__file__).parents[1]
    files = {file for arg in config.args for file in Path(arg).rglob("test_*.py")}
    for file in sorted(files)[worker::workers]:
        if file.with_name("__init__.py").exists():
            name = file.resolve().relative_to(repository).with_suffix("")
            # If one can't be imported, pytest finds out when its turn comes.
            with contextlib.suppress(Exception, pytest.skip.Exception):
                importlib.import_module(".".join(name.parts))


def _make_config_dir() -> None:
    # A fixed dir (CI), or a dead run that had our pid, may hold an old config.json.
    # Only clear a dir this harness made, so LEDFX_TEST_CONFIG_DIR=~/.ledfx can't wipe a real config.
    marker = os.path.join(TEST_CONFIG_DIR, ".ledfx-test-dir")
    if (
        os.path.isdir(TEST_CONFIG_DIR)
        and os.listdir(TEST_CONFIG_DIR)
        and not os.path.isfile(marker)
    ):
        raise RuntimeError(
            f"Refusing to clear {TEST_CONFIG_DIR}: not a LedFx test dir "
            "(no .ledfx-test-dir marker)"
        )
    shutil.rmtree(TEST_CONFIG_DIR, ignore_errors=True)
    os.makedirs(TEST_CONFIG_DIR)
    open(marker, "w").close()


def _start_ledfx() -> None:
    global ledfx, audio_configs
    # Start LIFX emulator before LedFx
    start_lifx_emulator()

    with open(LEDFX_OUT, "wb") as out:
        ledfx = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tests.test_utilities.guarded_ledfx",
                "-p",
                f"{BASE_PORT}",
                "--offline",
                "-c",
                TEST_CONFIG_DIR,
                "-vv",
            ],
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    _wait_until_ready(ledfx)

    # The audio cases need the live schema before pytest collects test_apis.
    audio_configs = get_ledfx_audio_configs()


def start_live_ledfx() -> dict[str, APITestCase]:
    """Start the LIFX emulator and LedFx, unless they run. Returns the cases for
    test_apis.py that come from LedFx's schema.

    If anything here fails, pytest may skip pytest_sessionfinish, so this kills
    LedFx itself before it gives up.
    """
    if audio_configs is not None:
        return audio_configs
    # Session hooks run outside pytest-timeout: dump every stack if one hangs.
    faulthandler.dump_traceback_later(120)
    try:
        _start_ledfx()
    except BaseException as e:  # incl. pytest.fail(), which pytest would swallow here
        report = _ledfx_diagnostics(f"LedFx test session failed to start: {e!r}")
        _reap_ledfx(0)
        _stop_lifx_emulator()
        if isinstance(e, KeyboardInterrupt):
            raise
        pytest.exit(report, returncode=pytest.ExitCode.INTERNAL_ERROR)
    finally:
        faulthandler.cancel_dump_traceback_later()
    assert audio_configs is not None
    return audio_configs


@pytest.fixture(scope="session")
def live_ledfx() -> None:
    """The LedFx at SERVER_PATH and the LIFX emulator. A run of the whole suite starts
    them before its first test, a run of single files only for a test that asks."""
    start_live_ledfx()


@pytest.fixture
def refusals() -> Refusals:
    """For the tests of a guard, which expect a refusal."""
    return _refusals


def _describe(refused: list[str]) -> str:
    return "\n".join(["A guard refused what a test tried:", *refused])


@pytest.fixture(autouse=True)
def stays_on_this_machine() -> Iterator[None]:
    """Fails a test during which something tried to reach another machine, or an
    audio device of this one."""
    yield
    if refused := _refusals.take():
        pytest.fail(_describe(refused), pytrace=False)


@pytest.fixture(autouse=True)
def leaves_no_audio_input_open() -> Iterator[None]:
    """Fails a test that LedFx opened an audio input for and that didn't close
    it. All sources share one volume filter, so its silence would mix with the
    sound of every later test."""
    yield
    left_open = list(fake_sounddevice.InputStream.playing)
    for stream in left_open:
        stream.close()
    if left_open:
        pytest.fail("The test left an audio input open", pytrace=False)


def _drawing_threads() -> set[threading.Thread]:
    """The threads of every core's Drawing, and the one that watches them."""
    return {t for t in threading.enumerate() if t.name.startswith("Drawing")}


@pytest.fixture(autouse=True)
def leaves_nothing_drawing() -> Iterator[None]:
    """Fails a test after which something is still drawn. It would be until the
    run ends, on a thread that sleeps and computes during all later tests."""
    before = _drawing_threads()
    yield
    left = _drawing_threads() - before
    # One that has nothing left to draw ends by itself, after its last sleep.
    give_up_at = time.monotonic() + 5
    for thread in left:
        thread.join(max(0, give_up_at - time.monotonic()))
    if still_there := sorted(thread.name for thread in left if thread.is_alive()):
        pytest.fail(f"The test left threads that draw: {still_there}", pytrace=False)


@pytest.fixture(autouse=True)
def leaves_no_effect_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Switches off the effects that a test leaves on. Else each does so itself when
    it is garbage, and logs it in the middle of a later test."""
    switched_on: WeakSet[Effect] = WeakSet()
    activate = Effect.activate

    def activate_and_note(effect: Effect, virtual: "Virtual") -> None:
        activate(effect, virtual)
        switched_on.add(effect)

    monkeypatch.setattr(Effect, "activate", activate_and_note)
    yield
    for effect in list(switched_on):
        if effect.is_active:
            effect._deactivate()


@pytest.fixture(autouse=True)
def leaves_no_app_behind() -> Iterator[None]:
    """Runs after the test's own fixtures have closed their clients."""
    yield
    forget_finished_apps()


@pytest.hookimpl(wrapper=True)
def pytest_collection() -> Generator[None, object, object]:
    """The garbage collector stays off from the start until pytest has read the tests:
    there is next to no garbage, and to look for some took over a third of that time."""
    try:
        return (yield)
    finally:
        freeze_modules_and_tests()
        gc.enable()


@pytest.fixture(autouse=True)
def nothing_is_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    """A started LedFx freezes its whole process for the garbage collector.
    This one also holds what thousands of tests left behind: collecting that
    first takes seconds, and frozen it would stay."""
    monkeypatch.setattr("ledfx.core.freeze_what_stays", lambda: None)


@pytest.fixture
def collects_no_garbage() -> Iterator[None]:
    """For a test that goes to the recursion limit, as with JSON nested too deep.
    Garbage of earlier tests that is collected there, such as an effect that is
    still on, can't clean up after itself, and pytest fails this test for it."""
    gc.disable()
    yield
    gc.enable()


@pytest.fixture
def finds_no_album_art(monkeypatch: pytest.MonkeyPatch) -> None:
    """A new track's album art is looked up at musicbrainz.org: find none."""
    monkeypatch.setattr(
        "ledfx.nowplaying.album_art.musicbrainz.MusicBrainzArtProvider.resolve",
        AsyncMock(return_value=None),
    )


def _only_hands_out_tests(config: pytest.Config) -> bool:
    """Whether this is the process that pytest-xdist was started in: its
    workers run the tests, each with a LedFx of its own."""
    return config.pluginmanager.hasplugin("dsession")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport() -> Generator[
    None, pytest.TestReport, pytest.TestReport
]:
    """pytest-xdist can't send half an emoji, which some tests make LedFx log."""
    report = yield
    report.sections = [
        (title, text.encode("utf-8", "backslashreplace").decode())
        for title, text in report.sections
    ]
    return report


# The workers in which something went wrong after their last test. They say it
# themselves, but xdist ignores their exit status.
_failed_late: list[str] = []


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: "WorkerController") -> None:
    if getattr(node, "workeroutput", {}).get("failed_late"):
        _failed_late.append(node.gateway.id)


def _note_dying_threads() -> list[threading.ExceptHookArgs]:
    """The threads that die of an exception from now on. pytest fails the run
    for one after the last test too, but in a worker only once xdist has left."""
    died: list[threading.ExceptHookArgs] = []
    pytests_hook = threading.excepthook

    def note(args: threading.ExceptHookArgs) -> None:
        died.append(args)
        pytests_hook(args)

    threading.excepthook = note
    return died


def pytest_report_header(config: pytest.Config) -> str:
    return f"live LedFx config and logs: {TEST_CONFIG_DIR}"


def pytest_sessionstart(session: pytest.Session) -> None:
    gc.disable()  # until the tests are read: see pytest_collection
    if _only_hands_out_tests(session.config):
        return
    signal.signal(signal.SIGTERM, _on_sigterm)
    _make_config_dir()
    if any(os.path.isdir(arg) for arg in session.config.args):
        _import_a_share_of_the_tests(session.config)
        start_live_ledfx()


def _shutdown_ledfx() -> str | None:
    """Ask LedFx to stop and wait for it to exit. Returns a problem or None."""
    if ledfx is None:
        return None
    if ledfx.poll() is not None:
        return f"LedFx exited early with code {ledfx.returncode}"
    try:
        requests.post(f"http://{SERVER_PATH}/api/power", json={}, timeout=5)
    except requests.RequestException as e:
        return f"POST /api/power failed ({e!r}); {_reap_ledfx(30) or 'LedFx exited'}"
    return _reap_ledfx(30)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Stop LedFx and the LIFX emulator.

    A teardown problem is reported, never raised, and never skips the kill.
    """
    if _only_hands_out_tests(session.config):
        os.unlink(_refusals_path)
        if _failed_late:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        return
    died = _note_dying_threads()
    faulthandler.dump_traceback_later(60)
    problem = None
    try:
        problem = _shutdown_ledfx()
    finally:
        _reap_ledfx(0)
        _stop_lifx_emulator()
        faulthandler.cancel_dump_traceback_later()
    refused = _refusals.take()
    os.unlink(_refusals_path)
    if refused:  # after the last test, by the live LedFx, say
        print("\n" + _describe(refused), file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if hasattr(session.config, "workeroutput"):  # in a worker
        for args in died:
            threading.__excepthook__(args)  # prints it
        session.config.workeroutput["failed_late"] = bool(refused or died)
    if problem:
        print("\n" + _ledfx_diagnostics(problem), file=sys.stderr)
    elif exitstatus == 0 and "LEDFX_TEST_CONFIG_DIR" not in os.environ:
        shutil.rmtree(TEST_CONFIG_DIR, ignore_errors=True)
