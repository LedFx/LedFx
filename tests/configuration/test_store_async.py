import asyncio
import errno
import json
import logging
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration import store as store_module
from ledfx.configuration.models import DeviceEntry, LedFxConfig
from ledfx.configuration.store import ConfigStore
from ledfx.messages import Message
from tests.test_utilities.logged import logged


async def _until(check: Callable[[], bool], timeout: float = 5.0) -> None:
    """Wait for a debounced save; slow CI runners outlast a fixed sleep."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not check():
        assert loop.time() < deadline, "timed out waiting for the save"
        await asyncio.sleep(0.01)


def _disk(tmp_path: Path) -> dict[str, object]:
    return json.loads((tmp_path / "config.json").read_text())


async def test_request_save_debounces_to_one_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "SAVE_DELAY_SECONDS", 0.05)
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    writes: list[int] = []
    real_write = store._write

    def counting_write(seq: int, text: str) -> None:
        real_write(seq, text)
        # Counted once the file is in place: reading config.json while the
        # write swaps it in fails on Windows with PermissionError.
        writes.append(seq)

    monkeypatch.setattr(store, "_write", counting_write)
    for port in range(10):
        store.data.port = port
        store.request_save()
    # The write runs in the executor: wait for it, then for any straggler.
    await _until(lambda: len(writes) > 0)
    await asyncio.sleep(0.2)
    assert len(writes) == 1
    assert _disk(tmp_path)["port"] == 9


async def test_flush_sync_writes_pending_change_before_exit(tmp_path: Path) -> None:
    # A change followed at once by a stop must still reach the disk.
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    store.data.port = 4242
    store.request_save()
    store.flush_sync()
    assert _disk(tmp_path)["port"] == 4242
    assert store._save_handle is None


async def test_flush_writes_pending_change(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    store.data.port = 77
    store.request_save()
    assert await store.flush() is True
    assert _disk(tmp_path)["port"] == 77
    assert store._save_handle is None


async def test_request_save_from_other_thread_is_marshalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "SAVE_DELAY_SECONDS", 0.01)
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    store.data.port = 5
    write_threads: list[threading.Thread] = []
    real_write = store._write

    def recording_write(seq: int, text: str) -> None:
        real_write(seq, text)
        # Recorded once the file is in place (see counting_write above).
        write_threads.append(threading.current_thread())

    monkeypatch.setattr(store, "_write", recording_write)
    thread = threading.Thread(target=store.request_save)
    thread.start()
    thread.join()
    await asyncio.sleep(0)
    assert store._save_handle is not None
    await _until(lambda: len(write_threads) > 0)
    assert thread not in write_threads
    assert _disk(tmp_path)["port"] == 5


def test_request_save_with_loop_not_running_saves_now(tmp_path: Path) -> None:
    loop = asyncio.new_event_loop()
    try:
        store = ConfigStore.load(str(tmp_path))
        store.attach_loop(loop)
        store.data.port = 12
        store.request_save()
        assert _disk(tmp_path)["port"] == 12
    finally:
        loop.close()


async def test_stale_write_never_overwrites_newer(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    store.data.port = 1
    old = store._next_text()
    store.data.port = 2
    store._write(*store._next_text())
    store._write(*old)
    assert _disk(tmp_path)["port"] == 2


async def test_replace_clears_safe_mode_and_writes(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text("{bad")
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    assert store.error
    assert await store.replace(LedFxConfig(port=1)) is True
    assert store.error is None
    assert _disk(tmp_path)["port"] == 1


async def test_flush_returns_false_when_blocked(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text("{bad")
    store = ConfigStore.load(str(tmp_path))
    assert await store.flush() is False
    assert (tmp_path / "config.json").read_text() == "{bad"


async def test_replace_rolls_back_when_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "config.json").write_text("{bad")
    store = ConfigStore.load(str(tmp_path))
    before, error = store.data, store.error

    def failing_write(seq: int, text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_write", failing_write)
    assert await store.replace(LedFxConfig(port=1)) is False
    assert store.data is before and store.error == error
    assert (tmp_path / "config.json").read_text() == "{bad"


async def test_serialise_failure_is_logged_not_raised(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(store_module, "SAVE_DELAY_SECONDS", 0.01)
    # Repeat failures log at debug.
    caplog.set_level(logging.DEBUG, logger="ledfx.configuration.store")
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    store.data.devices = [DeviceEntry(id="d", type="x", config={"bad": object()})]
    store.request_save()
    # The timer callback must log, not raise.
    await _until(lambda: store.not_saved is not None)
    await store.flush()
    assert len(logged(caplog, "ledfx.configuration.store", logging.ERROR)) == 1
    assert len(logged(caplog, "ledfx.configuration.store", logging.DEBUG)) == 1
    assert logged(caplog, "asyncio", logging.ERROR) == []


async def test_the_last_of_two_replaces_stays(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    replaced = await asyncio.gather(
        store.replace(LedFxConfig(port=1)), store.replace(LedFxConfig(port=2))
    )
    assert replaced == [True, True]
    assert store.data.port == _disk(tmp_path)["port"] == 2


def test_request_save_writes_at_once_when_the_loop_closes(tmp_path: Path) -> None:
    store = ConfigStore.load(str(tmp_path))
    loop = MagicMock(spec=asyncio.AbstractEventLoop)
    loop.is_running.side_effect = [True, False]  # it closes after the first look
    loop.call_soon_threadsafe.side_effect = RuntimeError("Event loop is closed")
    store.attach_loop(loop)
    store.data.port = 4242

    store.request_save()

    assert _disk(tmp_path)["port"] == 4242


def _ports_saved(store: ConfigStore, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The port in each config.json that store writes from now on."""
    saved: list[int] = []
    real_write = store._write

    def recording_write(seq: int, text: str) -> None:
        real_write(seq, text)
        saved.append(json.loads(text)["port"])

    monkeypatch.setattr(store, "_write", recording_write)
    return saved


async def test_changes_that_keep_coming_are_saved_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody moves a fader for minutes, and the power fails."""
    monkeypatch.setattr(store_module, "SAVE_DELAY_SECONDS", 0.2)
    store = ConfigStore.load(str(tmp_path))
    loop = asyncio.get_running_loop()
    store.attach_loop(loop)
    saved = _ports_saved(store, monkeypatch)

    def move_the_fader() -> None:
        store.data.port += 1
        store.request_save()

    def move_the_fader_until_it_is_saved() -> bool:
        move_the_fader()
        return len(saved) > 0

    await _until(move_the_fader_until_it_is_saved)

    # The next save waits longer: each writes the whole file.
    move_the_fader()
    assert store._save_handle is not None
    wait = store._save_handle.when() - loop.time()
    assert 1 < wait <= store_module.SECONDS_BETWEEN_SAVES


async def test_a_save_that_failed_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "SAVE_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(store_module, "SECONDS_BETWEEN_SAVES", 0.01)
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    told: list[Message | None] = []
    store.when_not_saved_changes(lambda: told.append(store.not_saved))
    saved = _ports_saved(store, monkeypatch)
    room_on_the_disk = tempfile.mkstemp

    def full_disk(**_kwargs: str) -> tuple[int, str]:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(tempfile, "mkstemp", full_disk)
    store.data.port = 4242
    store.request_save()
    await _until(lambda: len(told) > 0)
    assert store.not_saved is not None
    assert store.not_saved.key == "changes_not_saved_disk_full"
    assert not store.read_only  # changes are still taken

    monkeypatch.setattr(tempfile, "mkstemp", room_on_the_disk)
    await _until(lambda: len(saved) > 0)

    assert _disk(tmp_path)["port"] == 4242
    assert [message is None for message in told] == [False, True]


async def test_nothing_is_written_while_saves_are_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx starts, and doesn't know yet whether another one runs."""
    monkeypatch.setattr(store_module, "SAVE_DELAY_SECONDS", 0.01)
    store = ConfigStore.load(str(tmp_path))
    store.attach_loop(asyncio.get_running_loop())
    saved = _ports_saved(store, monkeypatch)
    store.hold_saves()
    store.data.port = 4242
    store.request_save()
    await _until(lambda: store._save_handle is None)
    store.flush_sync()
    assert await store.flush() is False
    assert saved == []

    store.release_saves()
    await _until(lambda: saved == [4242])
