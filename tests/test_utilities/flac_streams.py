"""FLAC streams as a server sends them."""

import io
import re

import numpy as np
import soundfile
from numpy.typing import NDArray

RATE = 48000
BLOCK = 1152  # the samples in a frame, as snapserver has it


def flac_stream(
    samples: NDArray[np.int16] | NDArray[np.int32],
    bits: int = 16,
    rate: int = RATE,
) -> tuple[bytes, list[bytes]]:
    """The header and the frames of a stream. 24-bit samples are the upper 3
    bytes of an int32."""
    file = io.BytesIO()
    soundfile.write(
        file, samples, rate, f"PCM_{bits}", format="FLAC", compression_level=0
    )
    stream = file.getvalue()
    first = 4  # after "fLaC" come blocks with 1 byte of type, and 3 of size
    last_block = False
    while not last_block:
        last_block = stream[first] >= 0x80
        first += 4 + int.from_bytes(stream[first + 1 : first + 4], "big")
    starts = [first]
    for number in range(1, -(-len(samples) // BLOCK)):
        # A frame's number is coded as UTF-8 codes a character.
        start = b"\xff\xf8.." + re.escape(chr(number).encode())
        found = re.compile(start, re.DOTALL).search(stream, starts[-1] + 5)
        assert found is not None
        starts.append(found.start())
    ends = [*starts[1:], len(stream)]
    return stream[:first], [
        stream[start:end] for start, end in zip(starts, ends, strict=True)
    ]
