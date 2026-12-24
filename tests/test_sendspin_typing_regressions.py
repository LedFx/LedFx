"""Runtime regressions found while reviewing the Sendspin type annotations."""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

from ledfx.sendspin.config import is_always_on, wrong_with_server_url

if TYPE_CHECKING:
    from aiosendspin.noise import Identity

    from tests.test_utilities.fake_sendspin import Hello


@pytest.mark.parametrize("port", ["not-a-port", "65536", "-1"])
def test_invalid_port_is_a_validation_error(port: str) -> None:
    assert wrong_with_server_url(f"ws://localhost:{port}/sendspin") is not None


def test_negative_hostapi_does_not_select_last_entry() -> None:
    assert not is_always_on(
        0, lambda: [{"hostapi": -1}], lambda: [{"name": "SENDSPIN"}]
    )


@pytest.fixture
def aiosendspin() -> None:
    pytest.importorskip("aiosendspin", exc_type=ImportError)


def test_signed_24_bit_pcm_extremes(
    aiosendspin: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aiosendspin.client.models import AudioFormat, PCMFormat
    from aiosendspin.models import AudioCodec

    from tests.test_utilities.fake_sendspin import (
        PIECE,
        FakeServer,
        Heard,
        open_stream,
        wait_until,
    )

    samples = [-8388608, -1, 0, 1, 8388607] * (PIECE // 5)
    raw = b"".join((sample & 0xFFFFFF).to_bytes(3, "little") for sample in samples)
    server = FakeServer(monkeypatch)
    heard = Heard(server)
    with open_stream(server, heard):
        pcm = AudioFormat(AudioCodec.PCM, PCMFormat(48000, 1, 24))
        server.tell("audio_chunk", server.clock_us, raw, pcm, 0)
        wait_until(lambda: bool(heard.pieces))
    [(_, piece)] = heard.pieces
    assert (piece * 8388608).tolist() == samples


def test_concurrent_streams_share_one_complete_identity(tmp_path: Path) -> None:
    pytest.importorskip("aiosendspin")
    from aiosendspin.noise import Identity

    from ledfx.sendspin.identity import load_or_create_identity

    barrier = Barrier(2)
    generate = Identity.generate

    def generate_together() -> Identity:
        identity = generate()
        barrier.wait(timeout=5)
        return identity

    with (
        patch.object(Identity, "generate", side_effect=generate_together),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        identities = list(executor.map(load_or_create_identity, [tmp_path] * 2))

    assert identities[0].peer_id == identities[1].peer_id
    assert load_or_create_identity(tmp_path).peer_id == identities[0].peer_id
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sendspin_identity"]
    if os.name == "posix":
        assert (tmp_path / "sendspin_identity").stat().st_mode & 0o777 == 0o600


def test_corrupt_identity_is_replaced(tmp_path: Path) -> None:
    pytest.importorskip("aiosendspin")
    from ledfx.sendspin.identity import load_or_create_identity

    (tmp_path / "sendspin_identity").write_text("not a key", "ascii")
    identity = load_or_create_identity(tmp_path)
    assert load_or_create_identity(tmp_path).peer_id == identity.peer_id
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sendspin_identity"]


def test_identity_without_hard_link_support(tmp_path: Path) -> None:
    pytest.importorskip("aiosendspin")
    from ledfx.sendspin.identity import load_or_create_identity

    with patch("ledfx.sendspin.identity.os.link", side_effect=PermissionError):
        identity = load_or_create_identity(tmp_path)
    assert load_or_create_identity(tmp_path).peer_id == identity.peer_id
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sendspin_identity"]


def test_new_identity_is_made_durable(tmp_path: Path) -> None:
    pytest.importorskip("aiosendspin")
    from ledfx.sendspin import identity as identity_module

    synced: list[object] = []
    with patch.object(identity_module, "fsync_directory", synced.append):
        identity_module.load_or_create_identity(tmp_path)
    assert synced == [tmp_path]


def hellos_from(
    config_dir: Path | None, monkeypatch: pytest.MonkeyPatch, connections: int = 1
) -> list[Hello]:
    """What a stream tells a server of itself, each time it connects."""
    from tests.test_utilities.fake_sendspin import FakeServer, open_stream

    server = FakeServer(monkeypatch)
    ledfx = None if config_dir is None else MagicMock(config_dir=str(config_dir))
    with open_stream(server, ledfx=ledfx):
        for _ in range(connections - 1):
            server.tell("disconnect")
            server.wait_until_connected()
    return server.hellos


def test_reconnect_reuses_identity_and_pairing_store(
    aiosendspin: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = hellos_from(None, monkeypatch, connections=2)
    assert first.identity is second.identity
    assert first.pairing_store is second.pairing_store


async def test_unpaired_access_is_allowed(
    aiosendspin: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aiosendspin.noise import FileClientPairingStore

    [hello] = await asyncio.to_thread(hellos_from, tmp_path, monkeypatch)
    config = await hello.pairing_store.get_pairing_config()
    assert config.unpaired_access_enabled is True

    stored = await FileClientPairingStore.open(tmp_path / "sendspin_pairings.json")
    assert (await stored.get_pairing_config()).unpaired_access_enabled is True


def test_identity_load_failure_falls_back(
    aiosendspin: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aiosendspin.noise import FileClientPairingStore

    (tmp_path / "sendspin_identity").mkdir()  # can't be read as a file
    [hello] = hellos_from(tmp_path, monkeypatch)
    assert hello.identity.peer_id
    assert isinstance(hello.pairing_store, FileClientPairingStore)


def test_pairing_store_failure_falls_back(
    aiosendspin: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aiosendspin.noise import InMemoryClientPairingStore

    (tmp_path / "sendspin_pairings.json").write_text("{not json", "utf-8")
    [hello] = hellos_from(tmp_path, monkeypatch)
    assert isinstance(hello.pairing_store, InMemoryClientPairingStore)


async def test_pairings_that_cannot_be_saved_are_still_used(
    aiosendspin: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on a full disk."""
    from aiosendspin.noise import FileClientPairingStore

    from ledfx.sendspin.identity import load_or_create_identity

    load_or_create_identity(tmp_path)
    await FileClientPairingStore.open(tmp_path / "sendspin_pairings.json")

    def fails(*_paths: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("os.replace", fails)
    [hello] = await asyncio.to_thread(hellos_from, tmp_path, monkeypatch)

    assert isinstance(hello.pairing_store, FileClientPairingStore)
    config = await hello.pairing_store.get_pairing_config()
    assert config.unpaired_access_enabled is True
