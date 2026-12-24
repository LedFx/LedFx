"""ledfx.flac decodes the chunks of a stream one by one."""

import numpy as np
import pytest

from ledfx import flac
from tests.test_utilities.flac_streams import BLOCK, RATE, flac_stream


def ramp(count: int, channels: int = 1) -> np.ndarray:
    """Audio whose values tell their place, for as long as 16 bits can."""
    values = (np.arange(count) % 60000 - 30000).astype(np.int16)
    return np.column_stack([values] * channels)


def test_each_chunk_gives_its_own_samples() -> None:
    samples = ramp(5 * BLOCK)
    header, frames = flac_stream(samples)
    assert len(frames) == 5
    for number, frame in enumerate(frames):
        audio = flac.decode(header, frame)
        assert audio.dtype == np.float32
        there = samples[number * BLOCK : (number + 1) * BLOCK, 0]
        assert audio.tolist() == (there / 32768).tolist()


def test_the_channels_are_averaged() -> None:
    left = ramp(BLOCK)[:, 0]
    header, [frame] = flac_stream(np.column_stack([left, np.zeros_like(left)]))
    assert flac.decode(header, frame) == pytest.approx(left / 65536)


def test_24_bits() -> None:
    samples = np.arange(-BLOCK, BLOCK, 2, dtype=np.int32) * 5000 << 8
    header, [frame] = flac_stream(samples, bits=24)
    assert flac.decode(header, frame).tolist() == (samples / 2**31).tolist()


def test_only_the_streaminfo_as_header() -> None:
    header, [frame] = flac_stream(ramp(BLOCK))
    assert len(flac.decode(header[8:42], frame)) == BLOCK


# They are coded in several ways: by a code of their own, in 1 byte and in 2.
@pytest.mark.parametrize("last", [100, 192, 256, 576, 1000, 1024])
def test_a_last_frame_that_is_shorter(last: int) -> None:
    samples = ramp(BLOCK + last)
    header, frames = flac_stream(samples)
    audio = flac.decode(header, frames[1])
    assert audio.tolist() == (samples[BLOCK:, 0] / 32768).tolist()
    assert len(flac.decode(header, b"".join(frames))) == BLOCK + last


@pytest.mark.parametrize("rate", [44100, 48000, 11000, 11025, 12340])
def test_sample_rates_that_are_coded_in_other_ways(rate: int) -> None:
    header, frames = flac_stream(ramp(2 * BLOCK), rate=rate)
    assert len(flac.decode(header, b"".join(frames))) == 2 * BLOCK


def test_numbers_of_a_long_stream() -> None:
    """They take more bytes the longer it runs."""
    samples = ramp(2050 * BLOCK)
    header, frames = flac_stream(samples)
    for number in (126, 127, 2046, 2047):
        audio = flac.decode(header, b"".join(frames[number : number + 3]))
        there = samples[number * BLOCK : (number + 3) * BLOCK, 0]
        assert audio.tolist() == (there / 32768).tolist()


@pytest.mark.parametrize(
    "fake",
    [
        "ff f8 1a 08 01 00",  # the next frame, with 192 samples
        "ff f8 1a 08 07 12",
    ],
)
def test_sound_that_looks_like_a_frame(fake: str) -> None:
    # Noise isn't compressed, so these samples are in the frame as they are.
    noise = np.random.default_rng(1).integers(-32768, 32767, 2 * BLOCK, np.int16)
    noise[500:503] = np.frombuffer(bytes.fromhex(fake), dtype=">i2")
    header, [first] = flac_stream(noise[:BLOCK])
    assert bytes.fromhex(fake) in first
    # The second as the helper finds it when the first can't mislead it.
    plain = np.concatenate([np.zeros(BLOCK, np.int16), noise[BLOCK:]])
    _, [_, second] = flac_stream(plain)
    assert len(flac.decode(header, first)) == BLOCK
    assert flac.decode(header, first + second).tolist() == (noise / 32768).tolist()


def crc(data: bytes, bits: int, polynomial: int) -> bytes:
    value = 0
    for byte in data:
        value ^= byte << bits - 8
        for _ in range(8):
            value = value << 1 ^ (polynomial if value >> bits - 1 else 0)
    return value.to_bytes(bits // 8, "big")


def crc16(data: bytes) -> bytes:
    return crc(data, 16, 0x18005)


def renumbered(frame: bytes, number: int) -> bytes:
    """Frame 0 of a stream with another number, which takes 2 to 6 bytes."""
    others: list[int] = []
    while number >= 1 << 6 - len(others):
        others.insert(0, 0x80 | number & 0x3F)
        number >>= 6
    first = 0xFF00 >> len(others) + 1 & 0xFF | number
    header = frame[:4] + bytes([first, *others])
    content = header + crc(header, 8, 0x107) + frame[6:-2]
    return content + crc16(content)


@pytest.mark.parametrize("number", [2**16 - 1, 2**21 - 1, 2**26 - 1, 2**31 - 2])
def test_numbers_of_a_stream_that_runs_for_hours(number: int) -> None:
    samples = ramp(BLOCK)
    header, [frame] = flac_stream(samples)
    chunk = renumbered(frame, number) + renumbered(frame, number + 1)
    assert flac.decode(header, chunk).tolist() == (
        [*(samples[:, 0] / 32768), *(samples[:, 0] / 32768)]
    )


def test_seconds_of_audio_in_one_chunk() -> None:
    samples = ramp(5 * RATE)
    header, frames = flac_stream(samples)
    assert len(flac.decode(header, b"".join(frames))) == 5 * RATE


def test_sound_that_looks_like_the_end_of_a_frame_and_a_later_one() -> None:
    noise = np.random.default_rng(1).integers(-32768, 32767, BLOCK, np.int16)
    fake = bytes.fromhex("ff f8 1a 08 07 12")
    noise[500:503] = np.frombuffer(fake, dtype=">i2")
    header, [frame] = flac_stream(noise)
    checksum = crc16(frame[: frame.index(fake) - 2])
    noise[499:500] = np.frombuffer(checksum, dtype=">i2")
    header, [frame] = flac_stream(noise)
    assert crc16(frame[: frame.index(fake)]) == bytes(2)
    assert flac.decode(header, frame).tolist() == (noise / 32768).tolist()


@pytest.mark.parametrize("place", [2, 5, 100])
def test_damage_in_a_later_frame_is_an_error(place: int) -> None:
    """In the size, the checksum of the header, and the sound."""
    noise = np.random.default_rng(1).integers(-32768, 32767, 2 * BLOCK, np.int16)
    header, [first, second] = flac_stream(noise)
    damaged = bytearray(second)
    damaged[place] ^= 0x10
    with pytest.raises(flac.FlacError):
        flac.decode(header, first + bytes(damaged))


def test_a_chunk_with_minutes_of_silence_is_an_error() -> None:
    """It takes few bytes, and would fill the memory."""
    header, frames = flac_stream(np.zeros(120 * RATE, np.int16))
    chunk = b"".join(frames)
    assert len(chunk) < 100_000
    with pytest.raises(flac.FlacError, match="5760000 samples"):
        flac.decode(header, chunk)


def test_damaged_audio_is_an_error() -> None:
    header, [frame] = flac_stream(ramp(BLOCK))
    middle = len(frame) // 2
    for damaged in (
        b"",
        b"\xff\xf8",
        bytes(300),
        header,
        frame[:middle],
        frame[:middle] + bytes(20) + frame[middle + 20 :],
    ):
        with pytest.raises(flac.FlacError):
            flac.decode(header, damaged)


@pytest.mark.parametrize("header", [b"", b"fLaC", bytes(34)])
def test_a_bad_header_is_an_error(header: bytes) -> None:
    _, [frame] = flac_stream(ramp(BLOCK))
    with pytest.raises(flac.FlacError):
        flac.decode(header, frame)
