"""JPEGs of a kind that no program makes."""

import io

from PIL import Image

START_OF_SCAN = b"\xff\xda"


def jpeg_with_scans(
    scans: int, size: tuple[int, int] = (32, 16), restart_marker_blocks: int = 0
) -> bytes:
    """A red progressive JPEG whose last scan is there again and again. It decodes to
    the same picture, only slower. With restart_marker_blocks, a marker stands within
    each scan after that many blocks."""
    data = io.BytesIO()
    Image.new("RGB", size, "red").save(
        data, "JPEG", progressive=True, restart_marker_blocks=restart_marker_blocks
    )
    whole, end = data.getvalue()[:-2], data.getvalue()[-2:]
    last_scan = whole[whole.rindex(START_OF_SCAN) :]
    return whole + last_scan * (scans - whole.count(START_OF_SCAN)) + end
