"""Stream changes take turns without waiting for each other (#2262, #2274).

A hotplug refresh, the idle stop's close, a config change and an effect's
subscribe each change the audio stream. One runs at a time, in the order
asked for: a thread that asks while another change is under way leaves its
change to the thread making that one, and returns at once.
"""

import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web
from typing_extensions import override

from ledfx.api.config import ConfigEndpoint
from ledfx.audio_service import AudioService
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.store import ConfigStore
from ledfx.core import LedFxCore
from ledfx.effects.audio import AudioInputSource
from ledfx.events import AudioDeviceListChangedEvent, Event
from tests.test_audio_config_change_stream import (
    DEVICES,
    HOSTAPIS,
    INPUT_DEVICES,
    MICROPHONE,
    SENDSPIN,
    FakeOpens,
    a_core,
    a_source_nothing_listens_to,
    an_effect_callback,
    wait_out_the_idle_window,
)

# Long enough for a thread that need not wait to finish; a thread that
# waits for the blocked close or open is still waiting after it.
NO_WAIT = 1.0


class SlowOpens(FakeOpens):
    """Stands in for AudioInputSource._activate_inner: an open that blocks
    until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.blocking = False
        self.opening = threading.Event()
        self.let_go = threading.Event()

    def __call__(self, source: AudioInputSource) -> None:
        if self.blocking:
            self.opening.set()
            self.let_go.wait(timeout=10)
        super().__call__(source)


@pytest.fixture
def opens(monkeypatch: pytest.MonkeyPatch) -> Iterator[SlowOpens]:
    """No stream open, the device list of test_audio_config_change_stream,
    and the open itself faked, below activate."""
    monkeypatch.setattr(AudioInputSource, "_stream", None)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_active", None)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    fake = SlowOpens()
    with (
        # autospec passes the source to the fake as self.
        patch.object(
            AudioInputSource, "_activate_inner", autospec=True, side_effect=fake
        ),
        patch.object(AudioInputSource, "input_devices", return_value=INPUT_DEVICES),
        patch.object(AudioInputSource, "query_devices", return_value=DEVICES),
        patch.object(AudioInputSource, "query_hostapis", return_value=HOSTAPIS),
        patch.object(AudioInputSource, "default_device_index", return_value=0),
    ):
        yield fake


class SlowClose:
    """An open stream whose close blocks until the test lets it go, as a
    Sendspin stream's close waits for its thread: about 1 s, 10 s at worst."""

    def __init__(self) -> None:
        self.closing = threading.Event()
        self.let_go = threading.Event()
        self.closed = False

    def stop(self) -> None:
        """Nothing to stop."""

    def close(self) -> None:
        self.closing.set()
        self.let_go.wait(timeout=10)
        self.closed = True


class Rescans:
    """Stands in for sounddevice in a hotplug refresh's PortAudio rescan.
    Records whether the stream had finished closing at each rescan."""

    def __init__(self, stream: SlowClose | None = None) -> None:
        self.stream = stream
        self.after_the_close: list[bool] = []

    def _terminate(self) -> None:
        """PortAudio stops: nothing to do."""

    def _initialize(self) -> None:
        self.after_the_close.append(self.stream is None or self.stream.closed)


class SubscribeDuringTheRescan(Rescans):
    """While PortAudio rescans its devices, an effect subscribes on a render
    thread: the window CodeRabbit raised on #2259."""

    def __init__(self, core: MagicMock) -> None:
        super().__init__()
        self.core = core
        self.render_thread: threading.Thread | None = None
        self.subscribed_during_the_rescan = False

    @override
    def _initialize(self) -> None:
        super()._initialize()
        self.render_thread = threading.Thread(
            target=self.core.audio_service.subscribe,
            args=(an_effect_callback,),
            daemon=True,
        )
        self.render_thread.start()
        # Time for the subscribe to finish, as it did before.
        self.render_thread.join(timeout=0.2)
        self.subscribed_during_the_rescan = not self.render_thread.is_alive()


def test_an_effect_that_subscribes_during_a_hotplug_refresh_gets_a_stream(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2262. Before, the subscribe's open returned at activate's re-entry
    guard, and the refresh reopened nothing, as no stream had been open."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    opened_before = len(opens.devices)
    rescan = SubscribeDuringTheRescan(core)
    monkeypatch.setattr("ledfx.effects.audio.sd", rescan)

    core.audio_service.handle_device_list_change()
    assert rescan.render_thread is not None
    rescan.render_thread.join(timeout=5)

    assert rescan.subscribed_during_the_rescan
    assert len(opens.devices) == opened_before + 1
    assert AudioInputSource._audio_stream_active


def a_closing_stream(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> tuple[SlowClose, threading.Thread]:
    """The idle stop closes a slow stream in the executor, and the close is
    under way."""
    core.audio_service.subscribe(an_effect_callback)
    core.loop.run_ready()
    stream = SlowClose()
    monkeypatch.setattr(AudioInputSource, "_stream", stream)
    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.advance(5.0)
    executor = threading.Thread(target=core.loop.run_executor_jobs, daemon=True)
    executor.start()
    assert stream.closing.wait(timeout=5)
    return stream, executor


def test_a_subscribe_during_the_idle_close_does_not_wait_for_it(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2274. The subscribe returns at once and the stream opens again once
    the close is done. Before, it waited on the stream lock for the close,
    stalling the loop or a virtual's render thread."""
    core = a_core(always_on=False, audio=MICROPHONE)
    stream, executor = a_closing_stream(core, monkeypatch)
    opened_before = len(opens.devices)

    loop = threading.Thread(
        target=core.audio_service.subscribe, args=(an_effect_callback,), daemon=True
    )
    loop.start()
    loop.join(timeout=NO_WAIT)
    subscribe_waited = loop.is_alive()
    stream.let_go.set()
    executor.join(timeout=5)
    loop.join(timeout=5)

    assert not subscribe_waited
    assert stream.closed
    assert len(opens.devices) == opened_before + 1
    assert AudioInputSource._audio_stream_active


def test_a_hotplug_during_the_idle_close_rescans_after_it_without_waiting(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PortAudio rescans only once the stream it was closing is closed.
    Before, the rescan ran during the close: the refresh did not take turns
    with the idle stop."""
    core = a_core(always_on=False, audio=MICROPHONE)
    stream, executor = a_closing_stream(core, monkeypatch)
    rescans = Rescans(stream)
    monkeypatch.setattr("ledfx.effects.audio.sd", rescans)

    loop = threading.Thread(
        target=core.audio_service.handle_device_list_change, daemon=True
    )
    loop.start()
    loop.join(timeout=NO_WAIT)
    hotplug_waited = loop.is_alive()
    stream.let_go.set()
    executor.join(timeout=5)
    loop.join(timeout=5)

    assert not hotplug_waited
    assert rescans.after_the_close == [True]
    assert not AudioInputSource._audio_stream_active


def test_a_config_change_while_the_first_source_opens_does_not_wait(
    opens: SlowOpens,
) -> None:
    """#2274. Building the first source opens no stream under the service's
    source lock: the open comes after, so a config change from the loop
    reaches the source at once. Before, it waited for the open."""
    core = a_core(always_on=False, audio=MICROPHONE)
    opens.blocking = True
    render = threading.Thread(
        target=core.audio_service.subscribe, args=(an_effect_callback,), daemon=True
    )
    render.start()
    assert opens.opening.wait(timeout=5)

    loop = threading.Thread(
        target=core.audio_service.apply_audio_config,
        args=(MICROPHONE.model_copy(update={"delay_ms": 10}),),
        daemon=True,
    )
    loop.start()
    loop.join(timeout=NO_WAIT)
    config_waited = loop.is_alive()
    opens.let_go.set()
    render.join(timeout=5)
    loop.join(timeout=5)

    assert not config_waited
    assert core.config.audio.delay_ms == 10
    assert AudioInputSource._audio_stream_active


@pytest.mark.usefixtures("opens")
def test_building_the_source_opens_no_stream_and_always_on_opens_it_after() -> None:
    core = a_core(always_on=True, audio=SENDSPIN)

    source = core.audio_service.start_source()
    assert not AudioInputSource._audio_stream_active

    core.audio_service.reconcile_sendspin_always_on()

    assert core.audio_service.source is source
    assert AudioInputSource._audio_stream_active


def test_a_failed_open_leaves_later_stream_changes_going(
    opens: SlowOpens,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The failure is logged, and the next subscribe opens the stream."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    failing = MagicMock(side_effect=RuntimeError("device gone"))
    with (
        patch.object(AudioInputSource, "_activate_inner", failing),
        caplog.at_level(logging.ERROR),
    ):
        core.audio_service.subscribe(an_effect_callback)
    assert "device gone" in caplog.text

    core.audio_service.subscribe(an_effect_callback)

    assert AudioInputSource._audio_stream_active
    wait_out_the_idle_window(core)
    assert AudioInputSource._audio_stream_active


@pytest.mark.usefixtures("opens")
def test_always_on_with_a_sendspin_device_and_no_source_opens_the_stream() -> None:
    """Sendspin's always-on at startup: the reconcile starts the source and
    then opens its stream, as building the source opens none."""
    core = a_core(always_on=True, audio=SENDSPIN)

    core.audio_service.reconcile_sendspin_always_on()

    assert core.audio_service.source is not None
    assert AudioInputSource._audio_stream_active


class SourceLock:
    """Stands in for the service's source lock: signals each time a thread
    is about to take it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.taking = threading.Event()

    def __enter__(self) -> None:
        self.taking.set()
        self.lock.acquire()

    def __exit__(self, *exc_info: object) -> None:
        self.lock.release()


class FirstSubscribeDuringTheRescan(Rescans):
    """With no source yet, an effect subscribes on a render thread while
    PortAudio rescans its devices. Records whether a source existed by the
    end of the rescan."""

    def __init__(self, core: MagicMock, source_lock: SourceLock) -> None:
        super().__init__()
        self.core = core
        self.source_lock = source_lock
        self.render_thread: threading.Thread | None = None
        self.waiting_during_the_rescan = False
        self.source_during_the_rescan: AudioInputSource | None = None

    @override
    def _initialize(self) -> None:
        super()._initialize()
        self.render_thread = threading.Thread(
            target=self.core.audio_service.subscribe,
            args=(an_effect_callback,),
            daemon=True,
        )
        self.source_lock.taking.clear()
        self.render_thread.start()
        # The subscribe has reached the source lock the rescan holds.
        assert self.source_lock.taking.wait(timeout=5)
        # Time for the subscribe to build its source, were it not waiting.
        self.render_thread.join(timeout=0.2)
        self.waiting_during_the_rescan = self.render_thread.is_alive()
        self.source_during_the_rescan = self.core.audio_service.source


@pytest.mark.usefixtures("opens")
def test_a_first_source_waits_for_a_hotplug_rescan_then_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no source, the service rescans under its source lock, so the
    first source is built, and its stream opened, after the rescan."""
    core = a_core(always_on=False, audio=MICROPHONE)
    source_lock = SourceLock()
    monkeypatch.setattr(core.audio_service, "_source_lock", source_lock)
    rescan = FirstSubscribeDuringTheRescan(core, source_lock)
    monkeypatch.setattr("ledfx.effects.audio.sd", rescan)

    core.audio_service.handle_device_list_change()
    assert rescan.render_thread is not None
    rescan.render_thread.join(timeout=5)

    assert rescan.waiting_during_the_rescan
    assert rescan.source_during_the_rescan is None
    assert AudioInputSource._audio_stream_active


def test_a_hotplug_gives_a_stream_to_an_effect_whose_open_failed(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No device opened when the effect subscribed. When the device list
    changes, the refresh opens the stream, though none was open before."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    no_device = MagicMock()  # an open that finds no device opens nothing
    with patch.object(AudioInputSource, "_activate_inner", no_device):
        core.audio_service.subscribe(an_effect_callback)
    assert not AudioInputSource._audio_stream_active
    opened_before = len(opens.devices)
    monkeypatch.setattr("ledfx.effects.audio.sd", Rescans())

    core.audio_service.handle_device_list_change()

    assert len(opens.devices) == opened_before + 1
    assert AudioInputSource._audio_stream_active


class FinishTheChangeUnderWayFirst:
    """Wraps the service's reconcile_sendspin_always_on. Before it reads the
    shared config, the change under way on another thread finishes, and
    the one queued behind it starts and stops in its open, so the shared
    config is what the change under way left there."""

    def __init__(self, service: AudioService, opens: SlowOpens) -> None:
        self.reconcile_sendspin_always_on = service.reconcile_sendspin_always_on
        self.opens = opens

    def __call__(self) -> None:
        next_open(self.opens)
        self.reconcile_sendspin_always_on()


def test_a_config_change_under_way_does_not_undo_a_newer_one(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CodeRabbit on #2360. Config A is applied on another thread when the
    API stores config B. A finished after B was queued and wrote itself
    back over B, then always-on queued the shared config, A, again after B.
    Before, A won."""
    core = a_core(always_on=True, audio=SENDSPIN)
    core.audio_service.reconcile_sendspin_always_on()
    source = core.audio_service.source
    assert source is not None
    a = SENDSPIN.model_copy(update={"delay_ms": 5})
    b = SENDSPIN.model_copy(update={"delay_ms": 10})
    opens.blocking = True
    render = threading.Thread(
        target=source.update_config_in_turn, args=(a.model_dump(),), daemon=True
    )
    render.start()
    assert opens.opening.wait(timeout=5)
    monkeypatch.setattr(
        core.audio_service,
        "reconcile_sendspin_always_on",
        FinishTheChangeUnderWayFirst(core.audio_service, opens),
    )

    # As the API's config PUT: store B, then apply it.
    core.config.audio = b
    core.audio_service.apply_audio_config(b)
    opens.let_go.set()
    render.join(timeout=5)

    assert source._config.delay_ms == 10
    assert core.config.audio.delay_ms == 10


def next_open(opens: SlowOpens) -> None:
    """Let the blocked open go, and wait for the next one to block."""
    under_way = opens.let_go
    opens.let_go = threading.Event()
    opens.opening.clear()
    under_way.set()
    assert opens.opening.wait(timeout=5)


def test_a_config_replaced_while_queued_writes_nothing_back(opens: SlowOpens) -> None:
    """The API stores A, B and A again while an open blocks. Each change
    reopens the stream, so while the last one opens, the first two are done:
    neither has written its own config over the last one stored."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a = MICROPHONE.model_copy(update={"delay_ms": 5})
    b = MICROPHONE.model_copy(update={"delay_ms": 10})
    opens.blocking = True
    render = threading.Thread(
        target=core.audio_service.subscribe, args=(an_effect_callback,), daemon=True
    )
    render.start()
    assert opens.opening.wait(timeout=5)
    core.audio_service.apply_audio_config(a)
    core.audio_service.apply_audio_config(b)
    core.audio_service.apply_audio_config(a)

    next_open(opens)  # the first A's
    next_open(opens)  # B's
    next_open(opens)  # the last A's
    delay_after_b = core.config.audio.delay_ms
    opens.let_go.set()
    render.join(timeout=5)

    assert delay_after_b == 5
    assert core.config.audio.delay_ms == 5


class ChoiceDuringTheRescan(Rescans):
    """While PortAudio rescans its devices, the user chooses another one."""

    def __init__(self, core: MagicMock) -> None:
        super().__init__()
        self.core = core

    @override
    def _initialize(self) -> None:
        super()._initialize()
        loop = threading.Thread(
            target=self.core.audio_service.select_device, args=(1,), daemon=True
        )
        loop.start()
        loop.join(timeout=5)


class SavedDevices:
    """Stands in for the store's request_save: records the device each save
    would write."""

    def __init__(self, core: MagicMock) -> None:
        self.core = core
        self.names: list[str] = []

    def __call__(self) -> None:
        self.names.append(self.core.config.audio.audio_device_name)


@pytest.mark.usefixtures("opens")
def test_a_hotplug_recovery_does_not_save_over_a_device_chosen_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recovery finds the microphone it was using and stores its index.
    The loopback chosen during the rescan stays the stored device."""
    core = a_core(always_on=False, audio=MICROPHONE)
    core.audio_service.subscribe(an_effect_callback)
    monkeypatch.setattr("ledfx.effects.audio.sd", ChoiceDuringTheRescan(core))
    saved = SavedDevices(core)
    core.config_store.request_save.side_effect = saved

    core.audio_service.handle_device_list_change()

    assert set(saved.names) == {"ALSA: loopback"}
    assert core.config.audio.audio_device_name == "ALSA: loopback"


def a_core_with_a_stored_config(tmp_path: Path) -> MagicMock:
    """a_core over a real config store in tmp_path, whose config is read
    from the store each time, as the core's is."""
    core = a_core(always_on=False, audio=MICROPHONE)
    store = ConfigStore.load(str(tmp_path))
    store.data.audio = MICROPHONE
    store.data.sendspin_always_on = False
    core.config_store = store
    type(core).config = LedFxCore.config
    return core


def a_config_change_under_way(core: MagicMock, opens: SlowOpens) -> threading.Thread:
    """An effect's stream is opening again on another thread, for a delay
    of 20 ms."""
    core.audio_service.subscribe(an_effect_callback)
    opens.blocking = True
    changing = threading.Thread(
        target=core.audio_service.apply_audio_config,
        args=(MICROPHONE.model_copy(update={"delay_ms": 20}),),
        daemon=True,
    )
    changing.start()
    assert opens.opening.wait(timeout=5)
    return changing


def stored_delay(core: MagicMock) -> int:
    """The delay in config.json once a save has been written."""
    core.config_store.request_save()
    core.config_store.flush_sync()
    stored = json.loads(Path(core.config_store.path).read_text(encoding="utf-8"))
    return stored["audio"].get("delay_ms", 0)


async def test_a_config_change_under_way_does_not_undo_an_import(
    opens: SlowOpens, tmp_path: Path
) -> None:
    core = a_core_with_a_stored_config(tmp_path)
    changing = a_config_change_under_way(core, opens)
    request = MagicMock(spec=web.Request, method="POST")
    imported = MICROPHONE.model_copy(update={"delay_ms": 77})
    request.json = AsyncMock(
        return_value={
            "schema_version": CURRENT_SCHEMA_VERSION,
            "audio": imported.model_dump(),
        }
    )

    response = await ConfigEndpoint(core).post(request)
    opens.let_go.set()
    changing.join(timeout=5)

    assert response.status == 200
    assert core.config.audio.delay_ms == 77
    assert stored_delay(core) == 77


async def test_a_config_change_under_way_does_not_undo_a_reset(
    opens: SlowOpens, tmp_path: Path
) -> None:
    core = a_core_with_a_stored_config(tmp_path)
    changing = a_config_change_under_way(core, opens)

    response = await ConfigEndpoint(core).delete()
    opens.let_go.set()
    changing.join(timeout=5)

    assert response.status == 200
    assert core.config.audio.delay_ms == 0
    assert stored_delay(core) == 0


class Refused(Exception):
    """Stands in for whatever fails late in a config change."""


def a_refused_patch(core: MagicMock) -> None:
    """PUT /api/config with a delay of 77 ms and new melbanks, refused once
    the audio service has applied both."""
    core.events.fire_event = MagicMock(side_effect=Refused)
    with pytest.raises(Refused):
        core.settings.update(
            {"audio": {"delay_ms": 77}, "melbanks": {"samples": 30}}
        )


def test_a_refused_config_change_leaves_the_source_on_the_old_config(
    opens: SlowOpens, tmp_path: Path
) -> None:
    core = a_core_with_a_stored_config(tmp_path)
    source = core.audio_service.subscribe(an_effect_callback)
    melbanks = core.config.melbanks

    a_refused_patch(core)

    assert core.config.audio.delay_ms == 0
    assert source._config.delay_ms == 0
    assert core.config.melbanks == melbanks
    assert source._chosen_melbanks.melbanks_config == melbanks


def test_a_refused_config_change_still_queued_is_not_written_back(
    opens: SlowOpens, tmp_path: Path
) -> None:
    core = a_core_with_a_stored_config(tmp_path)
    changing = a_config_change_under_way(core, opens)

    a_refused_patch(core)
    opens.let_go.set()
    changing.join(timeout=5)

    assert core.config.audio.delay_ms == 20
    assert stored_delay(core) == 20


# The microphone moves from index 0 to 3 in the device list.
MOVED = {1: "ALSA: loopback", 2: "SENDSPIN: kitchen", 3: "ALSA: mic"}
KITCHEN_MOVED = {0: "ALSA: mic", 1: "ALSA: loopback", 3: "SENDSPIN: kitchen"}


def the_list_becomes(devices: dict[int, str]) -> None:
    """Change what the opens fixture's input_devices returns."""
    listed = AudioInputSource.input_devices
    assert isinstance(listed, MagicMock)
    listed.return_value = devices


# The source finds its device by name and writes the index it has now to the
# shared config, but only from the very config object the service handed it.
# So each way to hand one over is checked: a copy on the way drops the index.


@pytest.mark.usefixtures("opens")
def test_a_first_source_corrects_a_stale_index_in_the_shared_config() -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    the_list_becomes(MOVED)

    core.audio_service.start_source()

    assert core.config.audio.audio_device == 3


@pytest.mark.usefixtures("opens")
def test_an_applied_config_corrects_a_stale_index_in_the_shared_config() -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    core.audio_service.start_source()
    the_list_becomes(MOVED)

    core.audio_service.apply_audio_config(MICROPHONE)

    assert core.config.audio.audio_device == 3


@pytest.mark.usefixtures("opens")
def test_always_on_corrects_a_stale_index_in_the_shared_config() -> None:
    core = a_core(always_on=True, audio=SENDSPIN)
    core.audio_service.start_source()
    the_list_becomes(KITCHEN_MOVED)

    core.audio_service.reconcile_sendspin_always_on()

    assert core.config.audio.audio_device == 3


def test_a_choice_whose_device_moves_while_queued_ends_on_its_new_index(
    opens: SlowOpens, tmp_path: Path
) -> None:
    core = a_core_with_a_stored_config(tmp_path)
    changing = a_config_change_under_way(core, opens)
    core.audio_service.select_device(1)
    the_list_becomes({0: "ALSA: mic", 3: "ALSA: loopback"})
    opens.let_go.set()
    changing.join(timeout=5)

    assert core.config.audio.audio_device_name == "ALSA: loopback"
    assert core.config.audio.audio_device == 3


def test_an_effect_that_leaves_while_its_queued_open_runs_lets_the_stream_stop(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CodeRabbit on #2360. A subscribe during the idle close queues its
    open and returns; the effect leaves while the executor opens the
    stream. The unsubscribe's idle check found no open stream to stop.
    Before, the stream then stayed open with nothing listening."""
    core = a_core(always_on=False, audio=MICROPHONE)
    stream, executor = a_closing_stream(core, monkeypatch)
    opens.blocking = True
    core.audio_service.subscribe(an_effect_callback)
    stream.let_go.set()
    assert opens.opening.wait(timeout=5)

    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    opens.let_go.set()
    executor.join(timeout=5)
    core.loop.run_ready()
    wait_out_the_idle_window(core)

    assert not AudioInputSource._audio_stream_active


def test_an_effect_that_leaves_while_its_subscribe_opens_lets_the_stream_stop(
    opens: SlowOpens,
) -> None:
    """CodeRabbit on #2360, and so before it. An effect subscribes on a
    render thread and leaves while that opens the stream. The subscribe then
    cancelled the idle stop the open had just armed, and the stream stayed
    open with nothing listening."""
    core = a_core(always_on=False, audio=MICROPHONE)
    opens.blocking = True
    render_thread = threading.Thread(
        target=core.audio_service.subscribe, args=(an_effect_callback,), daemon=True
    )
    render_thread.start()
    assert opens.opening.wait(timeout=5)

    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    opens.let_go.set()
    render_thread.join(timeout=5)
    core.loop.run_ready()
    wait_out_the_idle_window(core)

    assert len(opens.devices) == 1
    assert not AudioInputSource._audio_stream_active


class DeviceListChanges:
    """Wraps the core's fire_event: for each device list changed event,
    records how many PortAudio rescans had run when it fired."""

    def __init__(self, core: MagicMock, rescans: Rescans) -> None:
        self.rescans = rescans
        self.fire = core.events.fire_event
        self.rescans_before_each: list[int] = []

    def fire_event(self, event: Event) -> None:
        if isinstance(event, AudioDeviceListChangedEvent):
            self.rescans_before_each.append(len(self.rescans.after_the_close))
        self.fire(event)


def test_the_device_list_event_fires_after_a_rescan_queued_behind_a_close(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The API documents that GET /api/audio/devices returns the new list
    once audio_device_list_changed arrives. Before, the core fired it as
    soon as the refresh was queued, before the rescan."""
    core = a_core(always_on=False, audio=MICROPHONE)
    stream, executor = a_closing_stream(core, monkeypatch)
    rescans = Rescans(stream)
    monkeypatch.setattr("ledfx.effects.audio.sd", rescans)
    changes = DeviceListChanges(core, rescans)
    monkeypatch.setattr(core.events, "fire_event", changes.fire_event)

    LedFxCore._on_audio_devices_changed(core)
    stream.let_go.set()
    executor.join(timeout=5)

    assert changes.rescans_before_each == [1]


@pytest.mark.usefixtures("opens")
def test_with_no_source_the_device_list_event_fires_after_the_rescan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    rescans = Rescans()
    monkeypatch.setattr("ledfx.effects.audio.sd", rescans)
    changes = DeviceListChanges(core, rescans)
    monkeypatch.setattr(core.events, "fire_event", changes.fire_event)

    LedFxCore._on_audio_devices_changed(core)

    assert changes.rescans_before_each == [1]


class Interrupted(BaseException):
    """Stands in for a KeyboardInterrupt or SystemExit inside a change."""


def test_a_change_stopped_by_a_base_exception_hands_back_the_turn(
    opens: SlowOpens,
) -> None:
    """The exception goes on to the caller, and the next subscribe opens the
    stream. Before, the turn stayed taken: every later change was queued
    for nobody, and the stream never opened again."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    interrupted = MagicMock(side_effect=Interrupted())
    with (
        patch.object(AudioInputSource, "_activate_inner", interrupted),
        pytest.raises(Interrupted),
    ):
        core.audio_service.subscribe(an_effect_callback)

    core.audio_service.subscribe(an_effect_callback)

    assert AudioInputSource._audio_stream_active
