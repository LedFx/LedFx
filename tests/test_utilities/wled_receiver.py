"""A WLED whose audio sync receives, without the WLED: it takes the packets as
receiveAudioData and decodeAudioData do in WLED's usermods/audioreactive."""

import socket
import struct
import sys
from dataclasses import dataclass

WLED_GROUP = "239.0.0.1"

# struct audioSyncPacket, with the offsets that its comments give.
PACKET_SIZE = 44
MAX_PACKET = 88
FLOATS_AT = {"volume_raw": 8, "volume_smooth": 12, "magnitude": 36, "major_peak": 40}
SAMPLE_PEAK_AT = 16
FFT_RESULT_AT = 18


@dataclass(frozen=True)
class Heard:
    """What the effects of the WLED get to know."""

    volume_raw: float
    volume_smooth: float
    sample_peak: bool
    fft_result: list[int]
    magnitude: float
    major_peak: float

    def is_silence(self) -> bool:
        return self == Heard(0, 0, False, [0] * 16, 0, 1)


def decode(packet: bytes) -> Heard | None:
    """None for a packet that WLED ignores."""
    if len(packet) > MAX_PACKET or len(packet) != PACKET_SIZE:
        return None
    if packet[:6] != b"00002\0":
        return None
    floats = {
        name: struct.unpack_from("<f", packet, offset)[0]
        for name, offset in FLOATS_AT.items()
    }
    return Heard(
        volume_raw=max(floats["volume_raw"], 0.0),
        volume_smooth=max(floats["volume_smooth"], 0.0),
        sample_peak=packet[SAMPLE_PEAK_AT] > 0,
        fft_result=list(packet[FFT_RESULT_AT : FFT_RESULT_AT + 16]),
        magnitude=max(floats["magnitude"], 0.0),
        major_peak=min(max(floats["major_peak"], 1.0), 11025.0),
    )


class WledReceiver:
    """Hears the group, on loopback only. With an address, one of this computer's
    loopback addresses, it hears only what is sent to that."""

    def __init__(self, port: int, address: str | None = None) -> None:
        self._packets: list[bytes] = []
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # LedFx listens on the port too.
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if sys.platform == "darwin":
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self._socket.setblocking(False)
        self._socket.bind((address or "", port))
        if address is None:
            self._socket.setsockopt(
                socket.IPPROTO_IP,
                socket.IP_ADD_MEMBERSHIP,
                socket.inet_aton(WLED_GROUP) + socket.inet_aton("127.0.0.1"),
            )

    @property
    def heard(self) -> list[Heard]:
        """All since the start, or since forget."""
        while True:
            try:
                self._packets.append(self._socket.recv(2048))
            except BlockingIOError:
                break
        heard = [decode(packet) for packet in self._packets]
        assert None not in heard, "a packet that WLED ignores"
        return [each for each in heard if each is not None]

    def forget(self) -> None:
        assert self.heard is not None  # reads what is there
        self._packets.clear()

    def close(self) -> None:
        self._socket.close()
