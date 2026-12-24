"""PCM audio as Sendspin servers send it."""

import numpy as np
from aiosendspin.client.models import PCMFormat
from numpy.typing import NDArray


def to_float32_mono(data: bytes, pcm: PCMFormat) -> NDArray[np.float32]:
    """The audio from -1 to 1. Two channels are averaged, of more the first is taken."""
    if pcm.bit_depth == 16:
        samples = np.frombuffer(data, dtype=np.int16)
    elif pcm.bit_depth == 24:
        samples = _unpack_int24(data)
    elif pcm.bit_depth == 32:
        samples = np.frombuffer(data, dtype=np.int32)
    else:
        raise ValueError(f"Unsupported bit depth: {pcm.bit_depth}")
    audio = samples.astype(np.float32) / float(1 << (pcm.bit_depth - 1))
    if pcm.channels == 2:
        audio = np.mean(audio.reshape(-1, 2), axis=1)
    elif pcm.channels > 2:
        audio = audio[:: pcm.channels]
    return audio.astype(np.float32)


def _unpack_int24(data: bytes) -> NDArray[np.int32]:
    """3 bytes a sample, the lowest first. Leaves out a partial sample at the end."""
    raw = np.frombuffer(data, dtype=np.uint8)
    raw = raw[: len(raw) - len(raw) % 3].reshape(-1, 3).astype(np.int32)
    samples = raw[:, 0] | raw[:, 1] << 8 | raw[:, 2] << 16
    return (samples ^ 0x800000) - 0x800000  # the upper bit is the sign
