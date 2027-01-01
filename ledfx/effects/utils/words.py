import logging
import math
import os
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.utils.pose import Pose, biased_round

_LOGGER = logging.getLogger(__name__)

# In pixels at full size. Text that fills a matrix of 96 rows is this tall.
TALL_WORD = 96

# In pixels: a word as it is made, and as it is drawn, turned and grown with the sound.
# Larger ones, on a strip of thousands of LEDs that stands, take gigabytes.
LARGEST_WORD = 2**23
LARGEST_DRAWN = 2**25

FONT_MAPPINGS = {
    "Roboto Regular": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Roboto-Regular.ttf"),
    "Roboto Bold": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Roboto-Bold.ttf"),
    "Roboto Black": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Roboto-Black.ttf"),
    "Technique": os.path.join(LEDFX_ASSETS_PATH, "fonts", "technique.ttf"),
    "8bitOperatorPlus8": os.path.join(
        LEDFX_ASSETS_PATH, "fonts", "8bitOperatorPlus8-Regular.ttf"
    ),
    "Press Start 2P": os.path.join(LEDFX_ASSETS_PATH, "fonts", "PressStart2P.ttf"),
    "Blade-5x8": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Blade-5x8.ttf"),
}
# Those that LedFx had until 3.0.0rc1, and the most similar one that it has
_REPLACED_FONTS = {"Stop": "Roboto Black"}


def font_now(name: object) -> object:
    """The font that has replaced this one, if one has."""
    return _REPLACED_FONTS.get(name, name) if isinstance(name, str) else name


class Textblock:
    # this class is intended to establish a pillow image object with rendered text within it
    # text will be created from the passed font at the requested size
    # the pillow image will have an alpha channel, and will always be transparent
    # the text will be rendered in the color requested
    # the text will be centered in the image which is only big enough to contain the text
    # the Textblock instance will be merged into the main display image outside of this class
    # so TextBlock has no idea of position which will be handled externally to this class

    def __init__(self, text, font, disp_size, color="white"):
        """
        Create a new Textblock object

        Parameters
        ----------
        text : str
            The text to render
        font : ImageFont
            The font to render the text in
        disp_size : tuple
            The size of the display, used to guestimate a reasonable point size
            for the prerendered word blocks
        color : str
            The color of the text
        """
        self.text = text
        self.color = color
        self.ascent, self.descent = font.getmetrics()
        dummy_image = Image.new("L", (1, 1))
        dummy_draw = ImageDraw.Draw(dummy_image)
        left, _, right, _ = dummy_draw.textbbox((0, 0), text, font=font)
        self.width = right - left
        self.height = self.descent + self.ascent
        self.w_width = self.width / (disp_size[0] / 2)

        # word images are greyscale masks only
        self.image = Image.new("L", (self.width, self.height))  # , "grey")
        self.draw = ImageDraw.Draw(self.image)
        self.draw.text((0, 0), self.text, font=font, fill=color)
        self.pose = Pose(0, 0, 0, 1, 0, 1)

    @property
    def fitting_size(self) -> float:
        """The size at which it fits the width of the display: 1, or less for a
        long word. A pose has the display 2 wide."""
        return 1.0 if self.w_width <= 2 else 2 / self.w_width

    def update(self, dt):
        """
        Update the Textblock object characteristics proportional to the time delta

        Parameters
        ----------
        dt : float
            Seconds time delta since the last update
        """

        active = self.pose.update(dt)
        return active

    def _rotated_size(self) -> tuple[float, float]:
        """Its width and height once it is rotated, before it is resized."""
        angle_rad = self.pose.ang * 2 * math.pi

        cos_angle = abs(math.cos(angle_rad))
        sin_angle = abs(math.sin(angle_rad))

        return (
            self.image.height * sin_angle + self.image.width * cos_angle,
            self.image.height * cos_angle + self.image.width * sin_angle,
        )

    def _largest_scale(self) -> float:
        width, height = self._rotated_size()
        return math.sqrt(LARGEST_DRAWN / max(1, width * height))

    def calculate_final_size(self):
        """
        Calculate the final size of the rendered text block
        Used to determine if the text block is off the display and can be clipped

        Returns
        -------
        tuple
            The final width and height of the rendered text block
        """

        rotated_width, rotated_height = self._rotated_size()
        size = min(self.pose.size, self._largest_scale())

        final_width = max(1, round(rotated_width * size))
        final_height = max(1, round(rotated_height * size))

        return final_width, final_height

    def render(self, target, resize_method, color=None, values=None, values2=None):
        """
        Render the Textblock object to the target image

        Parameters
        ----------
        target : Image
            The target image to render the text block to
        resize_method : int
            The resampling method to use when resizing the text block
        color : tuple
            The color to render the text block in
        values : list
        values2: list
            Diagnostic value lists that can be populated with values for debugging
            TO BE REMOVED
        """
        if self.pose.life > 0 and self.pose.alpha > 0.0 and self.pose.size > 0.0:
            # pretty rambling calculation to get the rotated size of the image
            # and clip it out if off the display
            pose_x = self.pose.x
            pose_y = self.pose.y
            c_width, c_height = self.calculate_final_size()
            half_width = target.width / 2
            half_height = target.height / 2
            e_x = round(abs(pose_x) * half_width) - c_width / 2
            e_y = round(abs(pose_y) * half_height) - c_height / 2
            if e_x < half_width and e_y < half_height:
                resized = self._rotated_and_resized(resize_method)
                # self.pos is a scalar for x and y in the range -1 to 1
                # the pos position is for the center of the image
                # here we will convert it to a pixel position within target which is a PIL image object

                # biased rounding is an accepted technique to bump values off
                # the rounding cusp and to avoid unwanted glitches visible to
                # the end user this prevents text jumping up a line
                # unexpoectedly it does just move the issue, but FAR less likely
                # to express
                x = biased_round(((pose_x + 1) * half_width) - (resized.width / 2))
                y = biased_round(((pose_y + 1) * half_height) - (resized.height / 2))

                # _LOGGER.info(
                #     "Textblock %s x: %s y: %s %s %s ang: %s size: %s", self.text, self.pose.x, self.pose.y, x, y, self.pose.ang, self.pose.size)

                capped_alpha = min(1.0, max(0.0, self.pose.alpha))
                if capped_alpha < 1.0:
                    img_array = np.array(resized)
                    modified_array = np.clip(img_array * capped_alpha, 0, 255).astype(
                        np.uint8
                    )
                    resized = Image.fromarray(modified_array, mode="L")

                corners = (x, y, x + resized.width, y + resized.height)
                target.paste(resized if color is None else color, corners, resized)

    def _rotated_and_resized(self, resample: Image.Resampling) -> Image.Image:
        """The word's mask, at the angle and size of its pose."""
        largest = self._largest_scale()
        size = min(self.pose.size, largest)
        mask = self.image
        # To rotate a mask costs by its area. Shrunk first, a small word would
        # come out softer, but not a large one, which is what costs.
        shrink_first = size < 1 and (self.height >= TALL_WORD or largest < 1)
        if shrink_first:
            mask = _resized(mask, size, resample)
        mask = mask.rotate(self.pose.ang * 360, expand=True, resample=resample)
        return mask if shrink_first else _resized(mask, size, resample)


def _resized(
    image: Image.Image, scale: float, resample: Image.Resampling
) -> Image.Image:
    size = (
        max(1, round(image.width * scale)),
        max(1, round(image.height * scale)),
    )
    return image.resize(size, resample=resample)


def _points_that_fit(font_path: str, points: int, words: list[str]) -> int:
    """points, or fewer if one of the words would be larger than LARGEST_WORD."""
    font = ImageFont.truetype(font_path, points)
    widest = max((font.getlength(word) for word in words), default=0)
    pixels = widest * sum(font.getmetrics())
    if pixels <= LARGEST_WORD:
        return points
    return max(1, int(points * math.sqrt(LARGEST_WORD / pixels)))


def reads_right_to_left(text: str) -> bool:
    """Whether the first letter with a direction is, say, Hebrew or Arabic."""
    directions = (unicodedata.bidirectional(character) for character in text)
    first = next((d for d in directions if d in ("L", "R", "AL")), "L")
    return first != "L"


class Sentence:
    # this class will construct and maintain a set of words,
    # spaces and animated dynamics for a sentence

    def __init__(self, text, font_name, points, disp_size):
        """
        Create a new Sentence object

        Parameters
        ----------
        text : str
            The text from which to construct the sentence object
        font_name : str
            The name of the font to use
        points : int
            The point size of the font
        disp_size : tuple
            The size of the display, used to guestimate a reasonable point size
            for the prerendered word blocks
        """
        self.text = text
        self.font_path = FONT_MAPPINGS[font_name]
        words = self.text.split()
        self.points = _points_that_fit(self.font_path, points, words)
        self.font = ImageFont.truetype(self.font_path, self.points)
        self.wordblocks = []

        for word in words:
            wordblock = Textblock(word, self.font, disp_size)
            self.wordblocks.append(wordblock)
        self.space_block = Textblock(" ", self.font, disp_size)
        self.wordcount = len(self.wordblocks)
        _LOGGER.debug("%d words are ready to be drawn", self.wordcount)
        self.color_points = np.array(
            [idx / max(1, self.wordcount - 1) for idx in range(self.wordcount)]
        )

        self.word_focus_active = False
        self.word_focus = -1
        self.word_focused_on = -1
        self.d_word_focus: float = 1
        # The last one is drawn over the others. None: as in the text, and the word in
        # focus last.
        self.drawing_order: list[int] | None = None

    def words_left_to_right(self) -> list[Textblock]:
        """The words in the order they stand in on the display."""
        if reads_right_to_left(self.text):
            return self.wordblocks[::-1]
        return self.wordblocks

    def update(self, dt):
        """
        Update the Sentence object characteristics proportional to the time delta

        Parameters
        ----------
        dt : float
            Seconds time delta since the last update
        """

        if self.word_focus_active:
            # allow this to go out of range for theshold testing elsewhere
            # clip at point of application
            self.word_focus += self.d_word_focus * dt
            if self.word_focus >= 1.0:
                # move onto next word and restart counters
                self.word_focused_on = (self.word_focused_on + 1) % self.wordcount
                self.word_focus %= 1.0

        for word in self.wordblocks:
            word.update(dt)

    def render(self, target, resize_method, color, values=None, values2=None):
        """
        Render the Sentence object to the target image

        Parameters
        ----------
        target : Image
            The target image to render the sentence to
        resize_method : int
            The resampling method to use when resizing the text block
        color : list
            The colors to render the text blocks in
        values : list
        values2: list
            Diagnostic value lists that can be populated with values for debugging
            TO BE REMOVED
        """
        color_len = len(color)

        # TODO: allow focus color override

        order = self.drawing_order
        if order is None:
            order = list(range(self.wordcount))
            if self.word_focus_active:
                order.append(order.pop(self.word_focused_on))

        for i in order:
            self.wordblocks[i].render(
                target,
                resize_method,
                tuple(color[i % color_len]),
                values,
                values2,
            )
