"""Tests for persistent LedFx instance_id and Sendspin client_id construction."""

import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import LedFxConfig

# ---------------------------------------------------------------------------
# Config model: instance_id (LedFxCore fills an empty one with a UUID at start)
# ---------------------------------------------------------------------------


class TestInstanceIdField:
    def test_model_accepts_instance_id(self) -> None:
        test_id = str(uuid.uuid4())
        assert LedFxConfig(instance_id=test_id).instance_id == test_id

    def test_model_defaults_instance_id_to_empty(self) -> None:
        assert LedFxConfig().instance_id == ""

    def test_old_config_without_instance_id_loads(self) -> None:
        old_config = {
            "host": "127.0.0.1",
            "port": 8888,
            "sendspin_servers": {"MyServer": {"server_url": "ws://host:1234"}},
        }
        assert LedFxConfig.model_validate(old_config).instance_id == ""


# ---------------------------------------------------------------------------
# Sendspin persistent identity construction
# ---------------------------------------------------------------------------


class TestSendspinIdentity:
    """Tests for the persistent identity passed to SendspinClient."""

    @pytest.fixture(autouse=True)
    def _skip_if_no_aiosendspin(self) -> None:
        pytest.importorskip("aiosendspin.client", exc_type=ImportError)

    def _peer_id(self, config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> str:
        """What a stream calls itself when it connects."""
        from tests.test_utilities.fake_sendspin import FakeServer, open_stream

        server = FakeServer(monkeypatch)
        with open_stream(server, ledfx=MagicMock(config_dir=str(config_dir))):
            [hello] = server.hellos
        return hello.identity.peer_id

    def test_client_identity_is_kept_in_the_config_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        peer_id = self._peer_id(tmp_path, monkeypatch)
        assert peer_id
        assert (tmp_path / "sendspin_identity").exists()
        assert self._peer_id(tmp_path, monkeypatch) == peer_id

    def test_client_identity_differs_across_config_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = self._peer_id(tmp_path / "one", monkeypatch)
        assert self._peer_id(tmp_path / "two", monkeypatch) != first

    def test_a_stream_needs_an_instance_id(self) -> None:
        from ledfx.sendspin.stream import SendspinAudioStream

        with pytest.raises(ValueError, match="instance_id"):
            SendspinAudioStream(config={}, callback=print)
