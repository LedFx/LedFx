"""Keeps what an effect draws from flashing large areas too fast.

Fast flashing over a large area can set off seizures in people with
photosensitive epilepsy. FlashGuard aims to keep large areas to WCAG 2.3.1's
general flash limit: at most three in any second. It allows for some late and
lost frames (FLASH_WINDOW_S), not for any number of them. It is no guarantee,
medical or other."""

import numpy as np

FLASH_RISE = (
    0.1 - 1e-9
)  # of full, from the last low: a rise, until it falls as far again
FLASH_AREA = 0.25  # of the LEDs
FLASH_SPAN_S = 1 / 12  # LEDs that rise within this rise together,
GATHER_S = 0.15  # but frames reach the LEDs early and late: gathered for longer
FLASH_WINDOW_S = 1.05  # a second, and 50 ms for frames that come late or not at all
MAX_FLASHES = 3
ZONE_STEPS = 128  # a strip's quarters are followed this many steps apart, or an LED
LUMINANCE = np.array([0.2126, 0.7152, 0.0722]) / 255.0
DECIMALS = 6  # levels are compared to this many, so that a tenth is a tenth
CALM_S = 5.0  # with none to spare: one after this long without any, held or shown
DARK_S = 1.0  # or, once, after this long in which the effect drew the LEDs dark
HOLD = 0.09  # an LED that may not flash still shows this much over its last low


class FlashGuard:
    """Counts the flashes in what is drawn, and lets no frame out that would
    make one too many by that count.

    A flash is counted by luminance and by the brightest channel (a saturated
    red flash has little luminance), two ways:

    - a quarter of the LEDs, wherever they are, rising together. All that rose
      since the last flash count, over a longer span than makes a flash, so that
      frames sent unevenly cannot gather into one the guard has not counted;
    - the mean of a zone rising: the whole, any solid quarter of the strip, or
      any block a quarter the size of a matrix of rows rows. A zone that goes on
      brightening without dimming first is still in the same rise, at its later
      time.

    Each frame is counted before it goes out. Where it would make a flash too
    many, the LEDs that would are held at the last frame or below: an LED that
    does not brighten takes part in no flash. FLASH_WINDOW_S leaves 50 ms for
    frames that reach the LEDs late, or not at all. A few scattered LEDs may
    sparkle as they like."""

    def __init__(self, n: int, rows: int = 1) -> None:
        self.last = np.zeros((n, 3))  # what went out last
        self.up = np.zeros((2, n), dtype=bool)
        self.turn = np.zeros((2, n))  # each LED's last low while down, high while up
        self.rose_t = np.full((2, n), -9.0)
        self.flashed_t = np.full(2, -9.0)  # by each signal: the last flash,
        self.flashes: list[list[float]] = [[], []]  # and the latest each can be seen
        self.tried_t = -9.0  # when the last flash was shown, or began to be held
        self.holding = False
        self.none_before = False
        self.lit_t = -9.0  # when the effect last drew a large area lit
        self.calm_t = 0.0  # with none to spare, flashes count from here on

        # the zones: solid quarters of the strip, blocks of a matrix, the whole
        leds = np.arange(n)
        self.width = width = max(1, round(n * FLASH_AREA))
        step = int(np.ceil(width / ZONE_STEPS))
        self.starts = np.r_[np.arange(0, n - width + 1, step), n - width]
        self.zones = [leds[a : a + width] for a in self.starts]
        self.grid = (rows, n // rows) if rows > 1 and n % rows == 0 else None
        if self.grid:
            self.block = high, wide = tuple(max(1, round(x / 2)) for x in self.grid)
            down = np.arange(0, rows - high + 1, max(1, high // 8))
            along = np.arange(0, self.grid[1] - wide + 1, max(1, wide // 8))
            self.tops, self.lefts = (x.ravel() for x in np.meshgrid(down, along))
            grid = leds.reshape(self.grid)
            for a, b in zip(self.tops, self.lefts):
                self.zones.append(grid[a : a + high, b : b + wide].ravel())
        self.zones.append(leds)
        shape = (2, len(self.zones))
        self.zone_up = np.zeros(shape, dtype=bool)
        self.zone_turn = np.zeros(shape)
        self.zone_mark = np.zeros(shape)  # where its rise had got to when last timed
        self.zone_rose = np.full((MAX_FLASHES + 1, *shape), -9.0)  # oldest first

    def apply(self, pixels: np.ndarray, now: float, most: int) -> np.ndarray:
        """pixels, held back where they would make more than most flashes in the
        second up to now. With most 0, one gets through after CALM_S in which
        none did or tried to: light that comes up to stay counts as one too. So
        does light that comes back after DARK_S of dark, which is let through."""
        out = np.clip(pixels, 0.0, 255.0)
        dark_s = now - self.lit_t
        if np.mean(out.max(-1) >= 255.0 * FLASH_RISE) >= FLASH_AREA:
            self.lit_t = now
        most, window, none = min(most, MAX_FLASHES), FLASH_WINDOW_S, most < 1
        if none:
            if not self.none_before or (self.lit_t == now and dark_s > DARK_S):
                self.calm_t = now
            elif now - self.tried_t > CALM_S:
                self.calm_t = now - CALM_S
            most, window = 1, max(now - self.calm_t, FLASH_WINDOW_S)
        self.none_before = none
        held_before, self.holding = self.holding, False
        for attempt in range(4):
            held = self._too_many(out, now, most, window)
            if not held.any():
                break
            self.holding = True
            if not held_before:  # a new try, not the same light still held back
                self.tried_t = now
            quiet = np.minimum(out, self.last) if attempt else self._hint(out)
            out = np.where(held[:, None], quiet, out)
        else:
            out = np.minimum(out, self.last)
        self._count(out, now)
        self.last = out
        return out

    def _hint(self, pixels: np.ndarray) -> np.ndarray:
        """pixels, as bright as they may be without any LED rising."""
        leds, _ = self._signals(pixels)
        room = np.where(self.up, 0.0, self.turn + HOLD)
        scale = np.min(room / np.maximum(leds, 1e-6), axis=0)
        dimmed = pixels * np.minimum(scale, 1.0)[:, None]
        return np.maximum(dimmed, np.minimum(pixels, self.last))

    def _signals(self, pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The LEDs' levels and the zones' means, in the whole steps LEDs get."""
        steps = np.floor(pixels)
        leds = np.stack([steps @ LUMINANCE, steps.max(-1) / 255.0])
        sums = np.pad(np.cumsum(leds, axis=1), ((0, 0), (1, 0)))
        strips = sums[:, self.starts + self.width] - sums[:, self.starts]
        means = [strips / self.width]
        if self.grid:
            (high, wide), a, b = self.block, self.tops, self.lefts
            total = leds.reshape(2, *self.grid).cumsum(1).cumsum(2)
            total = np.pad(total, ((0, 0), (1, 0), (1, 0)))
            blocks = total[:, a + high, b + wide] - total[:, a, b + wide]
            blocks += total[:, a, b] - total[:, a + high, b]
            means.append(blocks / (high * wide))
        means.append(sums[:, -1:] / leds.shape[1])
        return np.round(leds, DECIMALS), np.round(np.hstack(means), DECIMALS)

    def _too_many(
        self, pixels: np.ndarray, now: float, most: int, window: float
    ) -> np.ndarray:
        """The LEDs that would make more than most flashes in the window (s)."""
        leds, means = self._signals(pixels)
        held = np.zeros(len(pixels), dtype=bool)
        for signal, level in enumerate(leds):
            flashes = [t for t in self.flashes[signal] if now - t <= window]
            if len(flashes) < most:
                continue
            rises = ~self.up[signal] & (level - self.turn[signal] >= FLASH_RISE)
            if np.mean(rises | self._gathered(signal, now)) >= FLASH_AREA:
                held |= rises
        recent = now - self.zone_rose <= window
        rises = ~self.zone_up & (means - self.zone_turn >= FLASH_RISE)
        goes_on = self.zone_up & (means - self.zone_mark >= FLASH_RISE)
        over = (rises & recent[-most]) | (goes_on & recent[-most - 1])
        for zone in np.flatnonzero(over.any(0)):
            held[self.zones[zone]] = True
        return held

    def _gathered(self, signal: int, now: float) -> np.ndarray:
        """The LEDs that rose since the last flash: they make the next one."""
        rose_t = self.rose_t[signal]
        return (rose_t > self.flashed_t[signal]) & (now - rose_t <= GATHER_S)

    def _count(self, pixels: np.ndarray, now: float) -> None:
        leds, means = self._signals(pixels)
        rises, _ = _follow(self.up, self.turn, leds)
        self.rose_t[rises] = now
        for signal, flashes in enumerate(self.flashes):
            del flashes[:-MAX_FLASHES]
            if np.mean(self._gathered(signal, now)) < FLASH_AREA:
                continue
            # all at once, it is seen now; gathered, or soon after another, later
            at_once = np.mean(rises[signal]) >= FLASH_AREA
            seen = now if at_once else now + FLASH_SPAN_S
            flashes.append(max(seen, flashes[-1] + FLASH_SPAN_S if flashes else seen))
            self.flashed_t[signal] = self.tried_t = now

        goes_on = self.zone_up & (means - self.zone_mark >= FLASH_RISE)
        rises, _ = _follow(self.zone_up, self.zone_turn, means)
        self.zone_rose[:, rises] = np.roll(self.zone_rose[:, rises], -1, axis=0)
        self.zone_rose[-1, rises | goes_on] = now
        if (rises | goes_on).any():
            self.tried_t = now
        self.zone_mark = np.where(rises | goes_on, means, self.zone_mark)


def _follow(
    up: np.ndarray, turn: np.ndarray, now: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Moves up and turn on to the levels now; which rose, and which fell."""
    rises = ~up & (now - turn >= FLASH_RISE)
    falls = up & (turn - now >= FLASH_RISE)
    up ^= rises | falls
    further = np.where(up, np.maximum(turn, now), np.minimum(turn, now))
    turn[...] = np.where(rises | falls, now, further)
    return rises, falls
