"""PCM audio as Sendspin servers send it."""

import numpy as np
from aiosendspin.client.models import AudioFormat
from aiosendspin.models import AudioCodec
from numpy.typing import NDArray


def to_float32_mono(data: bytes, audio_format: AudioFormat) -> NDArray[np.float32]:
    """
    Convert Sendspin PCM audio to LedFx format (float32 mono).

    Args:
        data: Raw audio bytes
        audio_format: Audio format information from Sendspin

    Returns:
        numpy array of float32 mono audio samples
    """
    codec = audio_format.codec
    pcm = audio_format.pcm_format
    bit_depth = pcm.bit_depth
    channels = pcm.channels

    # Handle PCM (most common)
    if codec == AudioCodec.PCM:
        if bit_depth == 16:
            # int16 PCM
            audio = np.frombuffer(data, dtype=np.int16)
            audio_float = audio.astype(np.float32) / 32768.0
        elif bit_depth == 24:
            # 24-bit packed as 3 bytes per sample
            audio = _unpack_int24(data)
            audio_float = audio.astype(np.float32) / 8388608.0
        elif bit_depth == 32:
            # int32 PCM
            audio = np.frombuffer(data, dtype=np.int32)
            audio_float = audio.astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported bit depth: {bit_depth}")

    else:
        raise ValueError(f"Unsupported codec: {codec}")

    # Convert stereo to mono if needed
    if channels == 2:
        # Reshape to (samples, 2) and average across channels
        audio_float = np.mean(audio_float.reshape(-1, 2), axis=1)
    elif channels > 2:
        # Multi-channel: take first channel
        audio_float = audio_float[::channels]

    return audio_float.astype(np.float32)


def _unpack_int24(data: bytes) -> NDArray[np.int32]:
    """
    Unpack 24-bit little-endian signed integers.

    Args:
        data: Bytes containing packed 24-bit samples

    Returns:
        numpy array of int32 values
    """
    # Reshape to (n_samples, 3) for vectorized processing
    raw = np.frombuffer(data, dtype=np.uint8)
    raw = raw[: len(raw) - len(raw) % 3].reshape(-1, 3)
    # Combine bytes: little-endian 24-bit
    samples = (
        raw[:, 0].astype(np.int32)
        | (raw[:, 1].astype(np.int32) << 8)
        | (raw[:, 2].astype(np.int32) << 16)
    )
    # Sign-extend from 24-bit
    samples = (samples ^ 0x800000) - 0x800000
    return samples.astype(np.int32)
