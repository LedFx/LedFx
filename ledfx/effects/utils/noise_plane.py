"""Where in a field of noise each pixel of a matrix looks."""

import numpy as np
from numpy.typing import NDArray


def noise_plane(
    width: int, height: int, span: float, centre: tuple[float, float, float]
) -> NDArray[np.float32]:
    """The points of a flat piece of 3D noise, one for each pixel, row by row,
    as FastNoiseLite.gen_from_coords takes them: 3 x (width * height).

    span is how much of the noise the matrix's longer side covers. The shorter
    side covers less in proportion, so the noise is never stretched. centre is
    the point in the middle of the matrix.
    """
    centre_x, centre_y, z = centre
    step = span / max(width, height)
    columns = centre_x + step * (np.arange(width) - (width - 1) / 2)
    rows = centre_y + step * (np.arange(height) - (height - 1) / 2)
    x, y = np.meshgrid(columns, rows)
    return np.stack([x.ravel(), y.ravel(), np.full(x.size, z)]).astype(np.float32)
