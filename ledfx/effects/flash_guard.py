"""Keeps what an effect draws from flashing large areas too fast.

Fast flashing over a large area can set off seizures in people with
photosensitive epilepsy. FlashGuard follows WCAG 2.3.1's general flash: at most
three in any second. It is a guideline limit, not a medical guarantee."""

import numpy as np

# A flash is FLASH_AREA of the LEDs brightening by a tenth of full from their
# last low within FLASH_SPAN_S of each other; at most MAX_FLASHES in any second.
# A LED is held at FLASH_HOLD over its low or let past FLASH_RISE, so none stops
# near the tenth
FLASH_RISE = 0.11
FLASH_HOLD = 0.08
FLASH_FALL = 0.09
FLASH_AREA = 0.25
FLASH_SPAN_S = 0.12
FLASH_WINDOW_S = 1.02  # a second, and a frame to spare
MAX_FLASHES = 3
ZONE_STEPS = 64  # a strip's quarters are followed a 64th of their size apart
LUMINANCE = np.array([0.2126, 0.7152, 0.0722]) / 255.0


class FlashGuard:
    """Holds back brightening that would make a large area flash more than
    MAX_FLASHES times in any second. Fast flashing over a large area can set
    off seizures in people with photosensitive epilepsy.

    Each LED is followed by its luminance and by its brightest channel (a
    saturated red flash has little luminance). A LED rises when it goes
    clearly over its last low, or jumps on from where it was. Any number of
    LEDs may rise together in a flash; between flashes only as many as stay
    under area (a share of them) in FLASH_SPAN_S may, those nearest the middle
    first, and the rest are held just over their low.

    Those few could still make one solid block flash, so the mean of every
    quarter of the strip, of every block a quarter the size of a matrix of rows
    rows, and of the whole, is held to the same count."""

    def __init__(self, idx: np.ndarray, area: float, rows: int = 1) -> None:
        n = len(idx)
        self.order = np.argsort(idx, kind="stable")
        self.room = max(1, int(np.ceil(area * n)) - 1)
        self.up = np.zeros((2, n), dtype=bool)
        self.turn = np.zeros((2, n))  # the last low while down, high while up
        self.base = np.zeros((2, n))  # where a jump is measured from
        self.rose_t = np.full(n, -9.0)  # when each LED last rose
        self.in_flash = np.zeros(n, dtype=bool)  # and if it was in the last flash
        self.flashes: list[float] = []  # when the last second's flashes began
        # the zones, as the LEDs in each, and the weights that take their mean
        leds = np.arange(n)
        width = max(1, round(n * FLASH_AREA))
        starts = range(0, n - width + 1, int(np.ceil(width / ZONE_STEPS)))
        self.spans = [leds[a : a + width] for a in (*starts, n - width)]
        if rows > 1 and n % rows == 0:  # a matrix: every quarter-sized block of it
            grid = leds.reshape(rows, -1)
            high, wide = (max(1, round(x / 2)) for x in grid.shape)
            for top in range(0, grid.shape[0] - high + 1, max(1, high // 8)):
                for left in range(0, grid.shape[1] - wide + 1, max(1, wide // 8)):
                    block = grid[top : top + high, left : left + wide]
                    self.spans.append(block.ravel())
        self.spans.append(leds)
        self.zones = np.zeros((len(self.spans), n))
        for row, span in zip(self.zones, self.spans):
            row[span] = 1 / len(span)
        shape = (2, len(self.spans))
        self.zone_up = np.zeros(shape, dtype=bool)
        self.zone_turn = np.zeros(shape)
        self.zone_from = np.zeros(shape)  # the low the last rise started from
        self.zone_rose = np.full((MAX_FLASHES, *shape), -9.0)  # oldest first

    def apply(
        self, pixels: np.ndarray, now: float, most: int, hit: bool = False
    ) -> np.ndarray:
        """pixels, held back where they would flash too often: a flash may
        start while there are fewer than most in the last second. hit: the
        drop, which need not wait for the flash before it to pass."""
        pixels = self._hold_zones(np.clip(pixels, 0.0, 255.0), now, most)
        self.flashes = [t for t in self.flashes if now - t <= FLASH_WINDOW_S]
        signals = np.stack([pixels @ LUMINANCE, pixels.max(-1) / 255.0])
        just_rose = now - self.rose_t < FLASH_SPAN_S
        crosses = ~self.up & (signals > self.turn + FLASH_HOLD)
        clearly = (~self.up & (signals > self.turn + FLASH_RISE)).any(0)
        jumps = (self.up & (signals > self.base + FLASH_RISE)).any(0) & ~just_rose
        wants = clearly | jumps
        recent = just_rose & ~self.in_flash
        allowed = wants
        flash = False
        if np.count_nonzero(wants | recent) > self.room:
            rested = not self.flashes or now - self.flashes[-1] >= FLASH_SPAN_S
            flash = (rested or hit) and len(self.flashes) < min(most, MAX_FLASHES)
            if flash:
                self.flashes.append(now)
            else:
                ranked = self.order[(wants & ~recent)[self.order]]
                room = self.room - np.count_nonzero(recent)
                allowed = wants & recent & (room >= 0)
                allowed[ranked[: max(0, room)]] = True
        # hold every LED that would rise and may not
        held = (crosses.any(0) | jumps) & ~allowed
        limit = np.where(
            self.up,
            np.where(jumps, self.base + FLASH_HOLD, np.inf),
            self.turn + FLASH_HOLD,
        )
        scale = np.min(limit / np.maximum(signals, 1e-6), axis=0)
        scale = np.where(held, np.minimum(scale, 1.0), 1.0)
        pixels = pixels * scale[:, None]
        signals = signals * scale

        self.rose_t[allowed] = now
        # a flash made up partly of LEDs that rose before it has no room left
        whole = flash and np.count_nonzero(clearly) > self.room
        self.in_flash = (self.in_flash & ~allowed) | (allowed & whole)
        rose = ~self.up & allowed & (signals > self.turn + FLASH_RISE)
        fell = self.up & (signals < self.turn - FLASH_FALL)
        self.up = (self.up | rose) & ~fell
        further = np.where(
            self.up, np.maximum(self.turn, signals), np.minimum(self.turn, signals)
        )
        self.turn = np.where(rose | fell, signals, further)
        follow = allowed | just_rose
        self.base = np.where(follow, signals, np.minimum(self.base, signals))
        self._follow_zones(pixels, now)
        return pixels

    def _zone_means(self, pixels: np.ndarray) -> np.ndarray:
        signals = np.stack([pixels @ LUMINANCE, pixels.max(-1) / 255.0])
        return signals @ self.zones.T

    def _hold_zones(self, pixels: np.ndarray, now: float, most: int) -> np.ndarray:
        """pixels, dimmed in each zone that has flashed most times in the last
        second and would brighten again."""
        means = self._zone_means(pixels)
        spent = now - self.zone_rose[-min(most, MAX_FLASHES)] <= FLASH_WINDOW_S
        limit = self.zone_turn + FLASH_HOLD
        held = ~self.zone_up & spent & (means > limit)
        if not held.any():
            return pixels
        share = np.where(held, limit / np.maximum(means, 1e-6), 1.0).min(0)
        within = np.ones(len(pixels))
        for zone in np.flatnonzero(share < 1.0):
            span = self.spans[zone]
            within[span] = np.minimum(within[span], share[zone])
        return pixels * within[:, None]

    def _follow_zones(self, pixels: np.ndarray, now: float) -> None:
        means = self._zone_means(pixels)
        rose = ~self.zone_up & (means > self.zone_turn + FLASH_HOLD + 1e-6)
        fell = self.zone_up & (means < self.zone_turn - FLASH_FALL)
        self.zone_rose = np.where(
            rose,
            np.concatenate([self.zone_rose[1:], np.full((1, *rose.shape), now)]),
            self.zone_rose,
        )
        self.zone_up = (self.zone_up | rose) & ~fell
        further = np.where(
            self.zone_up,
            np.maximum(self.zone_turn, means),
            np.minimum(self.zone_turn, means),
        )
        self.zone_from = np.where(rose, self.zone_turn, self.zone_from)
        self.zone_turn = np.where(rose | fell, means, further)
        # a slow rise is a flash when it reaches a tenth, not when it starts
        slow = self.zone_up & (self.zone_turn < self.zone_from + FLASH_RISE)
        self.zone_rose[-1] = np.where(slow, now, self.zone_rose[-1])
