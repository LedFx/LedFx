"""Tells whether a quiet stream of one of PortAudio's inputs has stalled.

On Linux it can be well: PipeWire sends nothing to a stream that nobody has linked
to a source. It must not be opened again then, as PipeWire would link the new one
to the default source, a microphone, say, that nobody chose. So a quiet stream has
stalled only where LedFx knows that PipeWire has no part in it. ALSA's "pulse" and
"default" don't need that: their streams end when their server goes.
"""

import os
import re
import sys
from contextlib import suppress
from pathlib import Path

PROC = Path("/proc")
SYSTEM_CLIENT_CONF = "/etc/pulse/client.conf"


def is_stalled_when_quiet(host_api: str, name: str) -> bool:
    """Whether a stream on this input has stalled if it is open and sends nothing.
    Ask once it is open: what is behind a name can change."""
    if sys.platform != "linux":
        return sys.platform in ("win32", "darwin")
    if host_api == "PulseAudio":
        return _is_served_by_pulseaudio()
    # PortAudio names a sound card itself like this.
    return host_api == "ALSA" and "(hw:" in name


def _is_served_by_pulseaudio() -> bool:
    """Whether PulseAudio's clients reach a real PulseAudio of this user on this
    computer. pipewire-pulse leaves its pid in the same file."""
    if os.environ.get("PULSE_SERVER"):
        return False
    try:
        for conf in (
            os.environ.get("PULSE_CLIENTCONFIG", ""),
            "~/.pulse/client.conf",
            "~/.config/pulse/client.conf",
            SYSTEM_CLIENT_CONF,
        ):
            with suppress(FileNotFoundError):
                text = Path(os.path.expanduser(conf)).read_text() if conf else ""
                if re.search(r"^\s*default-server", text, re.MULTILINE):
                    return False
        folder = os.environ.get("PULSE_RUNTIME_PATH") or os.path.join(
            os.environ["XDG_RUNTIME_DIR"], "pulse"
        )
        pid = int(Path(folder, "pid").read_text())
        return (PROC / str(pid) / "comm").read_text().strip() == "pulseaudio"
    except (KeyError, OSError, ValueError):
        return False
