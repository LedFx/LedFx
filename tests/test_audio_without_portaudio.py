"""
LedFx runs without local audio input when PortAudio cannot start.

sounddevice starts PortAudio on import, and Ubuntu 26.04's PortAudio fails
to start when no PulseAudio server is running. Each test imports LedFx in a
fresh interpreter with a stand-in sounddevice module first on the path.
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

# Fails until the flag file exists, then offers one fake host API. Says each time
# it is imported.
STUB = """
import os

print("sounddevice imported")
if not os.path.exists(os.environ["FAKE_PORTAUDIO_FLAG"]):
    raise OSError("PortAudio failed to start (test stand-in)")


class PortAudioError(Exception):
    pass


class default:
    device = {"input": -1, "output": -1}


def query_hostapis():
    return ({"name": "Fake PortAudio"},)


def query_devices():
    return ()
"""


def run_with_stub(tmp_path: Path, code: str) -> str:
    (tmp_path / "sounddevice.py").write_text(STUB, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(tmp_path), *filter(None, [env.get("PYTHONPATH")])]
    )
    env["FAKE_PORTAUDIO_FLAG"] = str(tmp_path / "portaudio-up")
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_sendspin_only_skips_working_portaudio_and_web_audio(tmp_path: Path) -> None:
    (tmp_path / "portaudio-up").touch()
    run_with_stub(
        tmp_path,
        """
        import os
        import sys
        os.environ["LEDFX_SENDSPIN_ONLY"] = "1"
        from ledfx import audio_devices
        from ledfx.effects import audio

        audio_devices.WEB_AUDIO_CLIENTS["browser-tab"] = None
        audio_devices.SENDSPIN_AVAILABLE = True
        audio_devices.SENDSPIN_SERVERS["test"] = {"server_url": "ws://test/sendspin"}
        assert audio._load_sounddevice() is None
        assert "sounddevice" not in sys.modules
        assert audio_devices.input_devices() == {0: "SENDSPIN: test"}
        """,
    )


def test_imports_and_lists_only_non_portaudio_sources(tmp_path: Path) -> None:
    out = run_with_stub(
        tmp_path,
        """
        from ledfx import audio_devices
        from ledfx.effects import audio
        from ledfx.effects.audio import AudioInputSource

        assert audio.sd is None
        # The import counts as the first failed try.
        assert audio._portaudio_retry._not_before is not None
        names = [h["name"] for h in audio_devices.query_hostapis()]
        assert names[0] == "WEB AUDIO", names
        assert set(names) <= {"WEB AUDIO", "SENDSPIN", "SNAPCAST"}, names
        for device in audio_devices.query_devices():
            assert names[device["hostapi"]] in {"WEB AUDIO", "SENDSPIN", "SNAPCAST"}
        assert audio_devices.default_device_index() is None
        print("ok")
        """,
    )
    assert out.strip().endswith("ok")


def test_default_device_is_first_valid_source(tmp_path: Path) -> None:
    out = run_with_stub(
        tmp_path,
        """
        from ledfx import audio_devices
        from ledfx.api.websocket import WEB_AUDIO_CLIENTS
        import ledfx.effects.audio  # noqa: F401

        WEB_AUDIO_CLIENTS["browser-tab"] = None
        devices = audio_devices.query_devices()
        index = audio_devices.default_device_index()
        assert index is not None, devices
        assert devices[index]["name"] == "browser-tab", devices
        print("ok")
        """,
    )
    assert out.strip().endswith("ok")


def test_portaudio_is_tried_again_once_it_can_start(tmp_path: Path) -> None:
    out = run_with_stub(
        tmp_path,
        """
        import os
        import pathlib

        from ledfx import audio_devices
        from ledfx.effects import audio
        from ledfx.effects.audio import AudioInputSource

        # However long the import of LedFx took, the wait begins now.
        audio._portaudio_retry.start_over()
        audio._portaudio_retry.failed()
        assert audio._load_sounddevice() is None
        pathlib.Path(os.environ["FAKE_PORTAUDIO_FLAG"]).touch()
        assert audio._load_sounddevice() is None
        AudioInputSource.let_portaudio_try_again()
        assert audio._load_sounddevice() is audio.sd is not None
        names = [h["name"] for h in audio_devices.query_hostapis()]
        assert names[:2] == ["Fake PortAudio", "WEB AUDIO"], names
        print("ok")
        """,
    )
    assert out.strip().endswith("ok")
    assert out.count("sounddevice imported") == 2
