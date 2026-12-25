"""What LedFx hears, as the sound effects of a WLED want to hear it.

WLED calls it audio sync: one device listens, and sends what it hears to the others.
LedFx sends version 2 of the packet, which every standard WLED since 0.14 reads (in
WLED's usermods/audioreactive: struct audioSyncPacket, and decodeAudioData, which
reads it).
"""

import struct
from ipaddress import IPv4Address

import numpy as np

from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import MIC_RATE
from ledfx.spectrum import clock, next_turn

WLED_SOUND_PORT = 11988
WLED_SOUND_GROUP = IPv4Address("239.0.0.1")

# WLED itself sends one every 20 ms or more, and reads one every 10 ms at most.
PACKETS_PER_SECOND = 40

_HEADER = b"00002\0"
_HEADER_BEFORE_0_14 = b"00001\0"  # WLED reads it still
# The header, the volume now and smoothed, whether there is a beat, how loud each of
# the 16 bands is, and how strong the strongest frequency is, and which it is. WLED's
# processors are little-endian, and it leaves gaps between some of them.
_PACKET = struct.Struct("<6s2xffBx16s2xff")
_SIZE_BEFORE_0_14 = 88

# Where the bands of WLED's own analysis begin, in Hz, and where the last one ends.
_BAND_EDGES_HZ = np.array(
    [43, 86, 129, 216, 301, 430, 560, 818, 1120, 1421, 1895, 2412, 3015, 3704, 4479]
    + [7106, 9259]
)
_BAND_CENTRES_HZ = np.sqrt(_BAND_EDGES_HZ[:-1] * _BAND_EDGES_HZ[1:])

# WLED's effects take volumes and bands up to 255, and draw nothing for a strongest
# frequency below 80 Hz. They divide its strength by up to 16 to get a brightness.
# Not 255: from that volume Gravimeter makes 256, which before WLED 16.1 is 0 in a byte,
# black. 254 is also the most that WLED sends for a band.
_LOUDEST = 254.0
_STRONGEST = 16 * _LOUDEST
_LOWEST_PEAK_HZ = 80
_HIGHEST_PEAK_HZ = _BAND_EDGES_HZ[-1]
# What is two thirds as loud as the loudest is at full volume: WLED's automatic gain
# lets the loudest go over the top too.
_GAIN = 1.5
# Points to look for the strongest frequency at: about one every 15 Hz.
_FFT_SIZE = 2048


def _packet(
    volume: float, smooth_volume: float, beat: bool, bands: bytes, strongest_hz: float
) -> bytes:
    """The volumes are from 0 to 1."""
    return _PACKET.pack(
        _HEADER,
        volume * _LOUDEST,
        smooth_volume * _LOUDEST,
        beat,
        bands,
        volume * _STRONGEST,
        strongest_hz,
    )


SILENCE = _packet(0, 0, False, bytes(16), 1)


def is_wled_sound(packet: bytes) -> bool:
    """Whether a WLED that receives would take this packet for sound."""
    return (packet[:6], len(packet)) in (
        (_HEADER, _PACKET.size),
        (_HEADER_BEFORE_0_14, _SIZE_BEFORE_0_14),
    )


class WledSound:
    """Makes the packets. Audio thread only: next_packet wants every block."""

    def __init__(self) -> None:
        self._due_at = clock()
        # The loudest of the last seconds is full volume, as with WLED's automatic
        # gain, so that a quiet input moves the lights too.
        self._loudest = ExpFilter(alpha_decay=0.002, alpha_rise=0.99)
        # About as smooth as WLED's own.
        self._smooth_volume = ExpFilter(0.0, alpha_decay=0.4, alpha_rise=0.4)
        self._beat_to_tell = False

    def next_packet(self, audio: AudioAnalysisSource) -> bytes | None:
        """The packet for this block of sound, or None when it is too early for
        another one."""
        volume = self._volume(audio)
        smooth_volume = self._smooth_volume.update(volume)
        # Also from a block without a packet: a beat is in one block only.
        self._beat_to_tell |= audio.kick_now()
        next_due_at = next_turn(self._due_at, 1 / PACKETS_PER_SECOND, clock())
        if next_due_at is None:
            return None
        self._due_at = next_due_at
        beat, self._beat_to_tell = self._beat_to_tell, False
        return _packet(volume, smooth_volume, beat, _bands(audio), _strongest_hz(audio))

    def _volume(self, audio: AudioAnalysisSource) -> float:
        volume = audio.volume(filtered=False)
        if volume is None or not is_loud(audio):
            return 0.0
        # LedFx has it in decibels: 1 for 0 dB, and 0 for -100 dB.
        amplitude = 10 ** (5 * (volume - 1))
        return min(1.0, _GAIN * amplitude / self._loudest.update(amplitude))


def is_loud(audio: AudioAnalysisSource) -> bool:
    """Whether this block counts as sound."""
    volume = audio.volume()
    return volume is not None and volume > audio.min_volume


def _bands(audio: AudioAnalysisSource) -> bytes:
    """How loud WLED's 16 bands are, from the melbank that reaches highest."""
    melbanks = audio.melbanks
    highest = len(melbanks.melbanks) - 1
    melbanks.want(highest)
    levels = np.interp(
        _BAND_CENTRES_HZ,
        melbanks.melbank_processors[highest].melbank_frequencies,
        melbanks.melbanks[highest],
    )
    # The square root is what WLED shows of its own bands, if nobody chose otherwise.
    return (np.sqrt(np.clip(levels, 0, 1)) * _LOUDEST).astype(np.uint8).tobytes()


def _strongest_hz(audio: AudioAnalysisSource) -> float:
    # Not from the spectrum that the melbanks take: the bass is turned down in it.
    sample = audio.audio_sample(raw=True)
    strengths = np.abs(np.fft.rfft(sample * np.hanning(len(sample)), _FFT_SIZE))
    hz_per_bin = MIC_RATE / _FFT_SIZE
    first = int(np.ceil(_LOWEST_PEAK_HZ / hz_per_bin))
    end = int(_HIGHEST_PEAK_HZ / hz_per_bin) + 1
    return (first + int(np.argmax(strengths[first:end]))) * hz_per_bin
