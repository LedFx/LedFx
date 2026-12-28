"""The blur of a light, for many LEDs much faster than np.convolve."""

import platform
from functools import lru_cache

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

# One product of matrices is this many multiplications at most. For larger ones,
# OpenBLAS, which numpy multiplies with, starts threads of its own: from 125,000 on
# with some processors. They take the cores that the other lights need, and all
# lights get fewer frames.
MOST_MULTIPLICATIONS = 100_000

# A row of a product is this many LEDs.
LEDS_A_ROW = 16

# Devices cut a color to whole numbers, and the rounding in the sums could make 200 into
# 199.99999999999997, which is sent as 199. So the weights add up to this. It is more
# than the rounding takes away, and raises no color by more than 0.0005.
SUM_OF_WEIGHTS = 1 + 2**-19

# On ARM, products of matrices were faster than np.convolve on one computer, and took up
# to twice as long on another with the same processor. The cause isn't known. With
# OpenBLAS's code for older ARM processors they were slower too, for a small blur.
MATRICES_ARE_FASTER = platform.machine().lower() in ("x86_64", "amd64")

# np.convolve is faster for few LEDs, and for a narrow kernel.
FEW_LEDS = 1000
NARROW = 11


def blur(pixels: NDArray[np.floating], kernel: NDArray[np.float64]) -> None:
    """Change each color to np.convolve(color, kernel, mode="same"). For many LEDs
    a color can differ by up to 0.0005 (SUM_OF_WEIGHTS).
    The kernel is of an odd length, and not longer than pixels."""
    many = len(pixels) >= FEW_LEDS and len(kernel) > NARROW
    if not (many and MATRICES_ARE_FASTER):
        for color in pixels.T:
            color[:] = np.convolve(color, kernel, mode="same")
        return

    matrix = _matrix_of(kernel.tobytes())
    rows = -(-len(pixels) // LEDS_A_ROW)
    at_once = MOST_MULTIPLICATIONS // matrix.size
    side = len(kernel) // 2
    # The light is dark beyond both ends, and up to the end of the last row.
    line = np.zeros(side + rows * LEDS_A_ROW + side)
    # Each row, with the LEDs on both sides that shine on it.
    windows = sliding_window_view(line, len(matrix))[::LEDS_A_ROW]
    blurred = np.empty((rows, LEDS_A_ROW))
    for color in pixels.T:
        line[side : side + len(color)] = color
        for i in range(0, rows, at_once):
            # A copy, as OpenBLAS doesn't take rows that overlap.
            some = windows[i : i + at_once].copy()
            np.matmul(some, matrix, out=blurred[i : i + at_once])
        color[:] = blurred.reshape(-1)[: len(color)]


@lru_cache(maxsize=64)
def _matrix_of(kernel: bytes) -> NDArray[np.float64]:
    """What a row and the LEDs on both sides of it are multiplied with."""
    weights = np.frombuffer(kernel)[::-1] * SUM_OF_WEIGHTS
    matrix = np.zeros((LEDS_A_ROW + len(weights) - 1, LEDS_A_ROW))
    for led in range(LEDS_A_ROW):
        matrix[led : led + len(weights), led] = weights
    return matrix
