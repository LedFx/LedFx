"""Skips the audio analysis that nothing reads."""

# 4 s at 60 blocks a second.
READ_WITHIN_BLOCKS = 240


class Demand:
    """Whether something still reads the result of one analysis step.

    The step is worth computing for READ_WITHIN_BLOCKS blocks after a read.
    After that it has lapsed, until the next read. A new step starts lapsed.
    """

    def __init__(self) -> None:
        self._blocks_since_read = READ_WITHIN_BLOCKS + 1

    @property
    def lapsed(self) -> bool:
        return self._blocks_since_read > READ_WITHIN_BLOCKS

    def next_block(self) -> bool:
        """Count a block. True if the step should be computed for it."""
        self._blocks_since_read += 1
        return not self.lapsed

    def read(self) -> bool:
        """Note a read. True if the step had lapsed: its result is old, and
        the reader has to compute it for this block first."""
        had_lapsed = self.lapsed
        self._blocks_since_read = 0
        return had_lapsed
