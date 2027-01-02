"""What an effect is drawn on without a light, for people to see on a screen."""

from dataclasses import dataclass

from ledfx.configuration.models import VirtualConfig
from ledfx.devices import MatrixShape
from ledfx.effect_builder.effect import Canvas, grid_of
from ledfx.effects.melbank import FrequencyRange

SCREEN_FPS = 60
# Also for a preview that wants fewer: a frame moves the time of an effect on by a fifth
# of a second at most (LONGEST_STEP_SECONDS), so with fewer it would run too slowly.
LOWEST_FPS = 10


@dataclass(frozen=True)
class Shape:
    """How many pixels, in how many rows. Those after the last full row aren't drawn."""

    pixel_count: int
    rows: int


def shape_of(canvas: Canvas) -> Shape:
    """As it hangs on the wall, whichever way the light is turned."""
    grid = grid_of(canvas)
    return Shape(grid.rows * grid.columns, grid.rows)


class Screen:
    """Stands in for a light of this shape, with the settings that a new one has."""

    def __init__(self, shape: Shape) -> None:
        self.log_name = "(screen)"
        self.refresh_rate = SCREEN_FPS
        # Nothing says when a frame of it is due: it is drawn when somebody watches it.
        self.frame_at: float | None = None
        # In a row, up to the last frame.
        self.long_frames = 0
        self.effective_pixel_count = shape.pixel_count
        self.shape = MatrixShape(shape.rows, shape.pixel_count // shape.rows)
        self.config = VirtualConfig(name="Screen", rows=shape.rows)
        self.frequency_range = FrequencyRange(
            self.config.frequency_min, self.config.frequency_max
        )
