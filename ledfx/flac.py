"""FLAC audio that arrives in chunks of whole frames, as Sendspin and Snapcast
servers send it."""

import io

import numpy as np
from numpy.typing import NDArray

try:
    import soundfile
except (ImportError, OSError):  # OSError: there is no libsndfile
    soundfile = None

FLAC_AVAILABLE = soundfile is not None

_STREAMINFO_SIZE = 34
# Marks a file's only metadata block, a STREAMINFO.
_FILE_START = b"fLaC" + bytes([0x80, 0, 0, _STREAMINFO_SIZE])
# How a frame starts when all but the last have the same size, as encoders for
# streams make them.
_SYNC = b"\xff\xf8"
# No server sends so much at once: 22 seconds at 48 kHz. Silence takes so few
# bytes that a chunk could hold hours of it.
_MAX_SAMPLES = 2**20


class FlacError(ValueError):
    """The audio is damaged, or no FLAC."""


def decode(header: bytes, chunk: bytes) -> NDArray[np.float32]:
    """The audio of a chunk of whole frames, from -1 to 1, with its channels
    averaged. header is the start of the stream up to its first frame, or only
    the STREAMINFO in it. Raises FlacError."""
    if soundfile is None:
        raise FlacError("soundfile is not installed")
    file = io.BytesIO(_file_start(header, _samples_in(chunk)) + chunk)
    try:
        with soundfile.SoundFile(file) as flac:
            audio = flac.read(dtype="float32", always_2d=True)
    except soundfile.LibsndfileError as err:
        raise FlacError(f"unreadable flac data: {err.error_string}") from err
    return np.mean(audio, axis=1, dtype=np.float32)


def _file_start(header: bytes, samples: int) -> bytes:
    """The start of a file with this many samples. libsndfile has to know."""
    info = header[len(_FILE_START) :] if header.startswith(b"fLaC") else header
    if len(info) < _STREAMINFO_SIZE:
        raise FlacError("the flac header has no STREAMINFO")
    # Bytes 10 to 17 end in 36 bits for the number of samples.
    packed = int.from_bytes(info[10:18], "big") >> 36 << 36 | samples
    after = info[18:_STREAMINFO_SIZE]
    return _FILE_START + info[:10] + packed.to_bytes(8, "big") + after


def _samples_in(chunk: bytes) -> int:
    """The samples of each channel, by the headers of the frames."""
    frame = _frame_at(chunk, 0)
    if frame is None:
        raise FlacError("a chunk of the flac stream does not start with a frame")
    number, samples = frame
    crc = checked = 0
    start = chunk.find(_SYNC, len(_SYNC))
    while start != -1:
        frame = _frame_at(chunk, start)
        if frame is not None and frame[0] == number + 1:
            # Sound can look like a frame, but then no frame ends before it.
            crc = _crc16(chunk[checked:start], crc)
            checked = start
            if crc == 0:
                number += 1
                samples += frame[1]
        start = chunk.find(_SYNC, start + len(_SYNC))
    if samples > _MAX_SAMPLES:
        raise FlacError(f"a chunk of the flac stream has {samples} samples")
    return samples


def _frame_at(chunk: bytes, start: int) -> tuple[int, int] | None:
    """The number and the size of the frame that starts here, if one can."""
    # 4 bytes, the number, and up to 2 bytes of the size.
    head = chunk[start : start + 13]
    if len(head) < 6 or not head.startswith(_SYNC):
        return None
    # The number is coded as UTF-8 codes a character, in up to 7 bytes.
    leading_ones = 8 - (head[4] ^ 0xFF).bit_length()
    number = head[4] & (0x7F >> leading_ones)
    end = 4 + max(leading_ones, 1)
    for byte in head[5:end]:
        number = number << 6 | byte & 0x3F
    size_code = head[2] >> 4
    if size_code == 0:
        return None
    if size_code == 1:
        size = 192
    elif size_code <= 5:
        size = 576 << size_code - 2
    elif size_code <= 7:  # written after the number, in 1 or 2 bytes
        size = int.from_bytes(head[end : end + size_code - 5], "big") + 1
    else:
        size = 256 << size_code - 8
    return number, size


def _crc16_of_byte(byte: int) -> int:
    crc = byte << 8
    for _ in range(8):
        crc = crc << 1 ^ (0x18005 if crc & 0x8000 else 0)
    return crc


_CRC16_OF_BYTE = [_crc16_of_byte(byte) for byte in range(256)]


def _crc16(data: bytes, crc: int) -> int:
    """The CRC of what gave crc, and then data. It is 0 after a whole frame, whose
    last 2 bytes are the CRC of the others."""
    for byte in data:
        crc = crc << 8 & 0xFFFF ^ _CRC16_OF_BYTE[crc >> 8 ^ byte]
    return crc
