import logging
import math
import os
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ledfx.color import parse_color
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.utils.pose import Pose, biased_round

_LOGGER = logging.getLogger(__name__)

# In pixels at full size. Text that fills a matrix of 96 rows is this tall.
TALL_WORD = 96

FONT_MAPPINGS = {
    "Roboto Regular": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Roboto-Regular.ttf"),
    "Roboto Bold": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Roboto-Bold.ttf"),
    "Roboto Black": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Roboto-Black.ttf"),
    "Stop": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Stop.ttf"),
    "Technique": os.path.join(LEDFX_ASSETS_PATH, "fonts", "technique.ttf"),
    "8bitOperatorPlus8": os.path.join(
        LEDFX_ASSETS_PATH, "fonts", "8bitOperatorPlus8-Regular.ttf"
    ),
    "Press Start 2P": os.path.join(LEDFX_ASSETS_PATH, "fonts", "PressStart2P.ttf"),
    "Blade-5x8": os.path.join(LEDFX_ASSETS_PATH, "fonts", "Blade-5x8.ttf"),
}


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
        self.w_height = self.height / (disp_size[0] / 2)
        self.h_width = self.width / (disp_size[1] / 2)
        self.h_height = self.height / (disp_size[1] / 2)

        # word images are greyscale masks only
        self.image = Image.new("L", (self.width, self.height))  # , "grey")
        self.draw = ImageDraw.Draw(self.image)
        self.draw.text((0, 0), self.text, font=font, fill=color)
        self.pose = Pose(0, 0, 0, 1, 0, 1)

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

    def calculate_final_size(self):
        """
        Calculate the final size of the rendered text block
        Used to determine if the text block is off the display and can be clipped

        Returns
        -------
        tuple
            The final width and height of the rendered text block
        """

        # angle_rad = math.radians(self.pose.ang * 360)
        angle_rad = self.pose.ang * 2 * math.pi

        cos_angle = abs(math.cos(angle_rad))
        sin_angle = abs(math.sin(angle_rad))

        rotated_width = self.image.height * sin_angle + self.image.width * cos_angle
        rotated_height = self.image.height * cos_angle + self.image.width * sin_angle

        final_width = max(1, round(rotated_width * self.pose.size))
        final_height = max(1, round(rotated_height * self.pose.size))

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
        size = self.pose.size
        mask = self.image
        # To rotate a mask costs by its area. Shrunk first, a small word would
        # come out softer, but not a large one, which is what costs.
        shrink_first = size < 1 and self.height >= TALL_WORD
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


def reads_right_to_left(text: str) -> bool:
    """Whether the first letter with a direction is, say, Hebrew or Arabic."""
    directions = (unicodedata.bidirectional(character) for character in text)
    first = next((d for d in directions if d in ("L", "R", "AL")), "L")
    return first != "L"


class Sentence:
    # this class will construct and maintain a set of words,
    # spaces and animated dynamics for a sentence

    # TODO: Sentence render needs to be able to render in order from the focused
    # word backwards. Do this via walking outwards from the focus index to avoid
    # sorting costs
    # Focus word should be placed vertically according to slider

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
        self.points = points
        self.start_color = parse_color("white")
        self.font = ImageFont.truetype(self.font_path, self.points)
        self.wordblocks = []

        for word in self.text.split():
            wordblock = Textblock(word, self.font, disp_size)
            self.wordblocks.append(wordblock)
            _LOGGER.debug("Wordblock %s created", word)
        self.space_block = Textblock(" ", self.font, disp_size)
        self.wordcount = len(self.wordblocks)
        self.color_points = np.array(
            [idx / max(1, self.wordcount - 1) for idx in range(self.wordcount)]
        )

        self.word_focus_active = False
        self.word_focus = -1
        self.word_focused_on = -1
        self.d_word_focus = 1
        self.word_focus_callback = None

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
            # TODO: where should this callback be called?
            # at word or sentence level, what should we allow it to do?
            # update or render level?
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

        for i, word in enumerate(self.wordblocks):
            if self.word_focus_active and i == self.word_focused_on:
                focus_color = tuple(color[i % color_len])
            else:
                word.render(
                    target,
                    resize_method,
                    tuple(color[i % color_len]),
                    values,
                    values2,
                )

        # draw the focus word last
        if self.word_focus_active:
            self.wordblocks[self.word_focused_on].render(
                target,
                resize_method,
                focus_color,
                values,
                values2,
            )
