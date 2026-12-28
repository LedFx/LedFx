import logging
import math
import timeit
from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field
from pyfastnoiselite import pyfastnoiselite as fnl

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import STEPS_A_SECOND, USUAL_FRAME_RATE, USUAL_FRAMES_IN_A_STEP
from ledfx.effects.audio import FrequencyRange
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.math import mod_1
from ledfx.effects.twod import Twod

_LOGGER = logging.getLogger(__name__)

# How long a frame may smear, when it is due several smears. The smear is most of
# the work: a slow light must not get slower by it.
MOST_SMEAR_SECONDS = 1 / USUAL_FRAME_RATE

# Up to this many times the usual pause after the last one, a frame is on time. One
# that is later doesn't make up for the rest: one thread draws all lights, and with
# many of them, each would make the others later still.
STILL_ON_TIME = 1.1


class Soap2D(Twod, GradientEffect):
    NAME = "Soap"
    CATEGORY = "Matrix"
    SUMMARY = "Colors that smear and swirl like a film of soap, faster with the bass."
    SEARCH_WORDS = ("bubble", "liquid", "oil", "marble", "psychedelic")
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + []
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "background_color",
        "background_brightness",
        "background_mode",
        "gradient_roll",
        "gradient_roll_bass",
        "test",
    ]

    class Config(Twod.Config, GradientEffect.Config):
        density: Annotated[
            CoercedFloat,
            InForms(
                title="Smear", help="How far the colors are pulled along.", percent_of=1
            ),
        ] = Field(0.5, description="Smear amplitude [0..1]", ge=0.0, le=1.0)
        speed: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the colors flow: twice the number is four times as "
                "fast. Without sound they stand still, unless Reactivity is 0."
            ),
        ] = Field(
            0.5, description="Motion speed (time-invariant) [0..1]", ge=0.0, le=1.0
        )
        intensity: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much the sound drives the colors. At 0 they flow by "
                "themselves.",
            ),
        ] = Field(
            1.0,
            description="Audio injection to speed [0..2] 0 = free run",
            ge=0.0,
            le=2.0,
        )
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range for the audio impulse"
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # noise library
        self._fnl = None  # fastnoiselite instance
        # noise state
        self._phase = None  # x,y drift (2D)
        self._noise = None  # (H,W) float32 [0..1]
        # persistent pixels
        self._pixels_prev = None  # (H,W,3) float32 0..255
        # dims
        self._h = 0
        self._w = 0
        # tuning
        self._freq = 3.0

        self._need_seed = True
        self.impulse = 0.0
        # How long one smear took in the last frame that had one. Until that is
        # known, a frame does one.
        self._smear_seconds = MOST_SMEAR_SECONDS

        # cached ramps (per resolution)
        self._x_ramp = None  # (W,) float32 0..W-1
        self._y_ramp = None  # (H,) float32 0..H-1

    def config_updated(self, config):
        super().config_updated(config)
        self.smooth = 0.5  # removed slider, not worth it
        self.density = self.config.density
        self.speed = self.config.speed
        self.intensity = self.config.intensity
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]

    # ---------- lifecycle ----------

    def audio_data_updated(self, data):
        # simple bass injection
        self.impulse = getattr(data, self.power_func)() * 6.0

    def do_once(self):
        super().do_once()
        # Ensure buffers exist / are sized; do not force a reset here
        resized = self._ensure_buffers()

        # Track whether we initialized these now so we only reseed when needed
        noise_was_none = False
        phase_was_none = self._phase is None

        # Initialize the noise library
        if self._fnl is None:
            self._fnl = fnl.FastNoiseLite()
            self._fnl.noise_type = fnl.NoiseType.NoiseType_OpenSimplex2
            # Lower frequency for Soap due to additional freq scaling (self._freq=3.0)
            self._fnl.frequency = 0.3
            noise_was_none = True

        if phase_was_none:
            r = np.random.RandomState()
            self._phase = np.array([r.rand() * 256, r.rand() * 256], dtype=np.float32)

        # Only request seeding if buffers were created/resized or we just initialized noise/phase
        if resized or noise_was_none or phase_was_none:
            self._need_seed = True

    def _ensure_buffers(self, force: bool = False) -> bool:
        H, W = self.r_height, self.r_width
        if H <= 0 or W <= 0:
            return False
        if not force and H == self._h and W == self._w:
            return False

        resized = (H != self._h) or (W != self._w)
        self._h, self._w = H, W
        self._noise = np.zeros((H, W), dtype=np.float32)
        self._pixels_prev = np.zeros((H, W, 3), dtype=np.float32)

        # cache ramps once per resolution
        self._x_ramp = np.arange(W, dtype=np.float32)
        self._y_ramp = np.arange(H, dtype=np.float32)

        self._need_seed = True
        return resized

    # ---------- noise ----------

    def _gen_noise_field01(self, freq: float) -> np.ndarray:
        """
        Generate (H,W) noise in [0,1] using cached 1D ramps (no per-frame linspace alloc).
        2D noise; motion from drifting x/y.
        """
        H, W = self._h, self._w
        span_x = freq * 2.0
        span_y = freq * 2.0

        step_x = span_x / max(W - 1, 1)
        step_y = span_y / max(H - 1, 1)

        x0 = self._phase[0] - span_x * 0.5
        y0 = self._phase[1] - span_y * 0.5

        x = x0 + step_x * self._x_ramp
        y = y0 + step_y * self._y_ramp

        # FastNoiseLite uses gen_from_coords for vectorized generation
        # Create meshgrid for 2D coordinates
        x_grid, y_grid = np.meshgrid(x, y, indexing="xy")
        # Flatten coordinates
        x_flat = x_grid.flatten()
        y_flat = y_grid.flatten()
        # Stack as rows: [all_x, all_y] with shape (2, N)
        coords = np.stack([x_flat, y_flat], axis=0).astype(np.float32)

        # Generate noise for all points at once (vectorized)
        noise_flat = self._fnl.gen_from_coords(coords)

        # Reshape back to 2D array (H, W)
        n2 = noise_flat.reshape(H, W).astype(np.float32)

        return (n2 + 1.0) * 0.5

    # ---------- smear (WLED-style: pixels for in-bounds, palette for OOB) ----------

    def _smear_axis_signed_oob(
        self,
        pixels_prev: np.ndarray,
        palette_rgb: np.ndarray,
        amount: np.ndarray,
        axis: int,
    ) -> np.ndarray:
        """
        Optimized smear using direct indexing instead of take_along_axis.
        In-bounds taps come from `pixels_prev`; OOB taps come from `palette_rgb`.
        axis: 1 -> smear across X (rows), 0 -> smear across Y (cols)
        returns new (H,W,3) float32
        """
        H, W, _ = pixels_prev.shape

        # Slicing amortizes Python's per-line overhead on larger matrices.
        # Keep the indexed path for small matrices and narrow strips.
        if pixels_prev.shape[axis] >= 128 and H * W >= 16384:
            return self._smear_axis_sliced(pixels_prev, palette_rgb, amount, axis)

        # Pre-compute shift parameters
        sgn = np.sign(amount).astype(np.int32)
        mag = np.abs(amount)
        d_i = np.floor(mag).astype(np.int32)
        frac = (mag - d_i).astype(np.float32)
        # Smoothstep easing
        wB = frac * frac * (3.0 - 2.0 * frac)

        if axis == 1:
            # Smear across X (horizontal)
            # Create index arrays: rows stay fixed, columns shift
            row_idx = np.arange(H)[:, None]  # (H, 1)
            col_base = np.arange(W)[None, :]  # (1, W)

            # Calculate shifted indices
            zD = col_base + sgn[:, None] * d_i[:, None]
            zF = zD + sgn[:, None]

            # Clamp indices and check bounds
            a_idx = np.clip(zD, 0, W - 1)
            b_idx = np.clip(zF, 0, W - 1)
            inA = (zD >= 0) & (zD < W)
            inB = (zF >= 0) & (zF < W)

            # Pre-allocate output
            out = np.empty((H, W, 3), dtype=np.float32)

            # Process each color channel
            for c in range(3):
                # Gather pixel values using fancy indexing
                A_pix = pixels_prev[row_idx, a_idx, c]
                B_pix = pixels_prev[row_idx, b_idx, c]
                A_pal = palette_rgb[row_idx, a_idx, c]
                B_pal = palette_rgb[row_idx, b_idx, c]

                # Blend based on bounds (faster to compute per-channel)
                A = np.where(inA, A_pix, A_pal)
                B = np.where(inB, B_pix, B_pal)
                out[:, :, c] = A * (1.0 - wB[:, None]) + B * wB[:, None]
        else:
            # Smear across Y (vertical)
            col_idx = np.arange(W)[None, :]  # (1, W)
            row_base = np.arange(H)[:, None]  # (H, 1)

            # Calculate shifted indices
            zD = row_base + sgn[None, :] * d_i[None, :]
            zF = zD + sgn[None, :]

            # Clamp indices and check bounds
            a_idx = np.clip(zD, 0, H - 1)
            b_idx = np.clip(zF, 0, H - 1)
            inA = (zD >= 0) & (zD < H)
            inB = (zF >= 0) & (zF < H)

            # Pre-allocate output
            out = np.empty((H, W, 3), dtype=np.float32)

            # Process each color channel
            for c in range(3):
                # Gather pixel values using fancy indexing
                A_pix = pixels_prev[a_idx, col_idx, c]
                B_pix = pixels_prev[b_idx, col_idx, c]
                A_pal = palette_rgb[a_idx, col_idx, c]
                B_pal = palette_rgb[b_idx, col_idx, c]

                # Blend based on bounds
                A = np.where(inA, A_pix, A_pal)
                B = np.where(inB, B_pix, B_pal)
                out[:, :, c] = A * (1.0 - wB[None, :]) + B * wB[None, :]

        return out

    @staticmethod
    def _smear_axis_sliced(
        pixels_prev: np.ndarray, palette_rgb: np.ndarray, amount: np.ndarray, axis: int
    ) -> np.ndarray:
        """Shift whole line slices; only out-of-bounds taps use palette edges."""
        pixels = np.moveaxis(pixels_prev, axis, 1)
        palette = np.moveaxis(palette_rgb, axis, 1)
        lines, length, channels = pixels.shape
        sign = np.sign(amount).astype(np.int32)
        magnitude = np.abs(amount)
        whole = np.floor(magnitude).astype(np.int32)
        fraction = (magnitude - whole).astype(np.float32)
        weight_b = fraction * fraction * (3.0 - 2.0 * fraction)
        weight_a = 1.0 - weight_b
        output = np.empty(pixels.shape, dtype=np.float32)
        tap_a = np.empty((length, channels), dtype=np.result_type(pixels, palette))
        tap_b = np.empty_like(tap_a)

        def fill_tap(
            target: np.ndarray, row: np.ndarray, edge_palette: np.ndarray, shift: int
        ) -> None:
            if shift >= length:
                target[:] = edge_palette[-1]
            elif shift <= -length:
                target[:] = edge_palette[0]
            elif shift > 0:
                target[:-shift] = row[shift:]
                target[-shift:] = edge_palette[-1]
            elif shift < 0:
                target[-shift:] = row[:shift]
                target[:-shift] = edge_palette[0]
            else:
                target[:] = row

        for line in range(lines):
            shift = int(sign[line] * whole[line])
            fill_tap(tap_a, pixels[line], palette[line], shift)
            fill_tap(tap_b, pixels[line], palette[line], shift + int(sign[line]))
            output[line] = tap_a * weight_a[line] + tap_b * weight_b[line]
        return np.moveaxis(output, 1, axis)

    # ---------- render ----------

    def draw(self):
        self._ensure_buffers()
        H, W = self._h, self._w
        pixels = self._pixels_prev
        if H == 0 or W == 0 or pixels is None:
            return

        # audio-modulated speed (free-run if intensity==0)
        audio_speed = (
            self.speed
            if self.intensity == 0
            else (self.speed * self.impulse * self.intensity)
        )

        # time-invariant drift using self.passed; gentle curve at low end
        move = (audio_speed**2) * 0.5 * float(self.passed or 0.0)
        self._phase += move

        # noise + EMA smoothing
        new_field = self._gen_noise_field01(self._freq)
        assert self._virtual is not None  # it draws only while it is on a light
        refresh_rate = self._virtual.refresh_rate or USUAL_FRAME_RATE
        steps_on_time = STEPS_A_SECOND / refresh_rate
        # Rounded up: at 40 frames a second they are one and two in turns.
        steps = self.whole_steps(
            at_most=max(math.ceil(steps_on_time), steps_on_time * STILL_ON_TIME)
        )
        if steps * self._smear_seconds > MOST_SMEAR_SECONDS:
            steps = max(1, int(MOST_SMEAR_SECONDS / self._smear_seconds))
        smooth = self.smooth ** (steps * USUAL_FRAMES_IN_A_STEP)
        self._noise = self._noise * smooth + new_field * (1.0 - smooth)

        # palette wrap like WLED (~3x) to use more of the gradient
        pal_idx = mod_1((1.0 - self._noise) * 3.0)
        palette_rgb = self.get_gradient_color_vectorized2d(pal_idx).astype(np.float32)

        # seed persistent pixels once from palette so motion has history
        if self._need_seed:
            pixels[...] = palette_rgb
            self._need_seed = False

        # smear amplitude: base ~(len-8)/8 scaled by self.density 0..1 -> 1..8×
        amp_factor = 1.0 + 7.0 * self.density
        base_amp_x = max(1.0, (W - 8) / 8.0) * amp_factor
        base_amp_y = max(1.0, (H - 8) / 8.0) * amp_factor

        # per-line signed shifts from first sample of each line (WLED style)
        amt_rows = (self._noise[:, 0] - 0.5) * base_amp_x  # (H,)
        amt_cols = (self._noise[0, :] - 0.5) * base_amp_y  # (W,)

        # smear rows then columns, using previous pixels as in-bounds taps,
        # and current palette as OOB taps (matches WLED soapPixels)
        started = timeit.default_timer()
        for _ in range(steps):
            after_rows = self._smear_axis_signed_oob(
                pixels, palette_rgb, amt_rows, axis=1
            )
            # store for the next step (persistence)
            pixels[...] = self._smear_axis_signed_oob(
                after_rows, palette_rgb, amt_cols, axis=0
            )

        if steps:
            self._smear_seconds = (timeit.default_timer() - started) / steps

        # hand back an image
        self.matrix = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB")
