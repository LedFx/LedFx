import logging
import math
import random
from collections import deque
from enum import Enum
from typing import Annotated, Literal

import numpy as np
from PIL import Image
from pydantic import BeforeValidator, Field
from typing_extensions import override

from ledfx.color import parse_color
from ledfx.configuration.fields import (
    HIDDEN,
    CoercedFloat,
    CoercedInt,
    Color,
    InForms,
    OneOf,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import BeatFade, DimsWithSound
from ledfx.effects.twod import Twod
from ledfx.effects.utils.overlay import Overlay
from ledfx.effects.utils.pose import interpolate_to_length, tween
from ledfx.effects.utils.song_text import names_the_song
from ledfx.effects.utils.words import (
    FONT_MAPPINGS,
    Sentence,
    font_now,
    reads_right_to_left,
)
from ledfx.events import EffectCycleCompleteEvent

_LOGGER = logging.getLogger(__name__)


# These are different from gif resize methods, LANCZOS is not supported
class ResizeMethods(Enum):
    # https://pillow.readthedocs.io/en/stable/handbook/concepts.html#filters-comparison-table
    NEAREST = "Fastest"
    BILINEAR = "Fast"
    BICUBIC = "Slow"


RESIZE_METHOD_MAPPING = {
    ResizeMethods.NEAREST.value: Image.NEAREST,
    ResizeMethods.BILINEAR.value: Image.BILINEAR,
    ResizeMethods.BICUBIC.value: Image.BICUBIC,
}


# In Carousel, Pulse and Fade the words take turns. Each has this long at least, so that
# they change twice a second at most.
SHORTEST_TURN_S = 0.5
# The ring changes the whole display as it turns, so it takes more time.
SHORTEST_CAROUSEL_TURN_S = 1
# The longest that "Time per word" can ask for.
LONGEST_TURN_S = 5
# The part of its turn in which a word gives way to the next one.
CHANGING = 0.4
# Pulse's word shrinks from its full size to its smallest in this time.
SHRINKS_IN_S = 0.6

TEXT_EFFECT_MAPPING = {
    "Side Scroll": {"init": "side_scroll_init", "func": "side_scroll_func"},
    "Spokes": {"init": "spokes_init", "func": "spokes_func"},
    "Carousel": {"init": "carousel_init", "func": "carousel_func"},
    "Wave": {"init": "wave_init", "func": "wave_func"},
    "Pulse": {"init": "pulse_init", "func": "pulse_func"},
    "Fade": {"init": "fade_init", "func": "fade_func"},
}


class Texter2d(Twod, GradientEffect):
    NAME = "Texter"
    CATEGORY = "Matrix"
    SUMMARY = "Shows your text, which scrolls on its own or moves with the music."
    SEARCH_WORDS = ("words", "message", "banner", "ticker", "letters", "sign")
    # add keys you want hidden or in advanced here
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + []
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + ["resize_method", "deep_diag"]

    class Config(Twod.Config, GradientEffect.Config):
        alpha: DimsWithSound = Field(False, description="apply alpha effect to text")
        option_1: Annotated[
            bool,
            InForms(
                help="Side scroll, Carousel, Pulse and Fade: the bass hurries the text "
                "along. Spokes: every other word turns the other way."
            ),
        ] = Field(False, description="Text effect specific option switch")
        option_2: Annotated[bool, HIDDEN] = Field(  # nothing reads it
            False, description="Text effect specific option switch"
        )
        value_option_1: Annotated[
            CoercedFloat,
            InForms(
                help="Spokes, Carousel, Pulse and Fade: how long each word is in front. "
                "1 is five seconds."
            ),
        ] = Field(
            0.5, description="general value slider for text effects", ge=0.0, le=1.0
        )
        font: Annotated[
            str,
            BeforeValidator(font_now),
            OneOf(list(FONT_MAPPINGS.keys())),
            InForms(help="What the letters look like."),
        ] = Field("Press Start 2P", description="Font to render text with")
        text: Annotated[
            str,
            InForms(
                help="What the light shows. {title}, {artist} and {album} are those of "
                "the song that's playing."
            ),
        ] = Field("Your text here", description="Your text to display")
        height_percent: Annotated[
            CoercedInt,
            InForms(
                title="Size of the text",
                help="Compared to the height of the light. Some fonts come out larger "
                "or smaller.",
                percent_of=100,
            ),
        ] = Field(
            100,
            description="Font size as a percentage of the display height, fonts are unpredictable!",
            ge=10,
            le=150,
        )
        text_color: Annotated[
            Color,
            InForms(
                title="Color of the text",
                help="It has no effect while Use the gradient is on.",
            ),
        ] = Field("#FFFFFF", description="Color of text")
        resize_method: Annotated[
            str,
            OneOf([resize_method.value for resize_method in ResizeMethods]),
            InForms(
                help="How the words are rotated and resized. The slower methods look "
                "smoother."
            ),
        ] = Field(
            ResizeMethods.BILINEAR.value,
            description="What aliasing strategy to use when manipulating text elements",
        )
        text_effect: Annotated[
            str,
            OneOf(list(TEXT_EFFECT_MAPPING.keys())),
            InForms(
                help="How the words move.",
                choice_help={
                    "Wave": "Each word drifts, and turns and grows with the sound.",
                    "Carousel": "The words sit in a turning ring. The one in front is "
                    "the largest.",
                    "Pulse": "One word at a time, which grows with the bass.",
                    "Fade": "One word at a time. Each one slowly blends into the next.",
                },
            ),
        ] = Field("Side Scroll", description="Text effect to apply to configuration")
        deep_diag: Annotated[
            bool,
            InForms(
                help="Draws the sound as a graph over the text, to help find out "
                "what's going wrong."
            ),
        ] = Field(False, description="Diagnostic overlayed on matrix")
        use_gradient: Annotated[
            bool,
            InForms(
                title="Use the gradient",
                help="The words take the gradient's colors. Off: they all have the "
                "text color.",
            ),
        ] = Field(False, description="Use gradient for word colors")
        impulse_decay: BeatFade = Field(
            0.1,
            description="Decay filter applied to the impulse for development",
            ge=0.01,
            le=0.3,
        )
        multiplier: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much the sound moves the words. At 0 it changes nothing.",
            ),
        ] = Field(1, description="multiplier of audio effect injection", ge=0.0, le=10)
        speed_option_1: Annotated[
            CoercedFloat,
            InForms(
                help="How fast Side scroll moves the text. At 0 it stands still in "
                "the middle."
            ),
        ] = Field(1, description="general speed slider for text effects", ge=0.0, le=3)
        scroll_direction: Annotated[
            Literal["Right to Left", "Left to Right"],
            InForms(help="Which way Side scroll moves the text."),
        ] = Field("Right to Left", description="Which way Side Scroll moves the text")

    config = TypedConfig(Config)

    lows_impulse = 0.0
    mids_impulse = 0.0
    high_impulse = 0.0
    _layout: tuple[object, ...] | None = None  # what the words were laid out for

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.bar = 0
        self.values = deque(maxlen=1024)
        self.values2 = deque(maxlen=1024)

    @override
    def on_activate(self, pixel_count: int) -> None:
        super().on_activate(pixel_count)
        self._layout = None  # begin anew

    def config_updated(self, config):
        super().config_updated(config)
        # copy over your configs here into variables
        self.names_song = names_the_song(self.config.text)
        self.alpha = self.config.alpha
        self.option_1 = self.config.option_1
        self.option_2 = self.config.option_2
        self.speed_option_1 = self.config.speed_option_1
        self.value_option_1 = self.config.value_option_1
        self.deep_diag = self.config.deep_diag
        self.use_gradient = self.config.use_gradient
        self.scrolls_right = self.config.scroll_direction == "Left to Right"
        # putting text_color into a list so that it can be treated the same as a gradient list
        self.text_color = [parse_color(self.config.text_color)]
        self.resize_method = RESIZE_METHOD_MAPPING[self.config.resize_method]
        self.multiplier = self.config.multiplier
        self.text_effect_funcs = TEXT_EFFECT_MAPPING[self.config.text_effect]

        self.lows_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )

        self.mids_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )

        self.high_impulse_filter = self.create_filter(
            alpha_decay=self.config.impulse_decay, alpha_rise=0.99
        )

    def do_once(self):
        super().do_once()
        # self.r_width and self.r_height should be used for the (r)ender space
        # as the self.matrix will not exist yet
        self._text_laid_out = self._text_to_show()
        # On a low light a small size rounds to 0, which no font can draw.
        points = max(1, round(self.r_height * self.config.height_percent / 100))
        size = (self.r_width, self.r_height)
        if self.deep_diag:
            self.overlay = Overlay(self.r_height, self.r_width)

        moves = (self.config.text_effect, self.scrolls_right, self.alpha, self.option_1)
        layout = (self._text_laid_out, self.config.font, points, size, *moves)
        if layout == self._layout:
            self._go_on_at_new_speed()
            return
        self._layout = layout
        self.sentence = Sentence(self._text_laid_out, self.config.font, points, size)
        if self.sentence.wordcount > 0:
            getattr(self, self.text_effect_funcs["init"])()

    def _go_on_at_new_speed(self) -> None:
        """Another setting has changed: the words go on from where they are."""
        if self.sentence.wordcount == 0:
            return
        if self.config.text_effect == "Spokes":
            self._set_spokes_turns()
        elif self.config.text_effect == "Side Scroll":
            if 0 in (self.base_speed, self.speed_option_1):
                self.side_scroll_init()  # it stands in the middle, or did
            else:
                self._set_scroll_speed()
                for word in self.sentence.wordblocks:
                    word.pose.d_pos = self.scroll_velocity

    def audio_data_updated(self, data):
        # Grab your audio input here, such as bar oscillator
        self.bar = data.bar_oscillator()

        self.lows_impulse = self.lows_impulse_filter.update(
            data.lows_power(filtered=False)
        )
        self.mids_impulse = self.mids_impulse_filter.update(
            data.mids_power(filtered=False)
        )
        self.high_impulse = self.high_impulse_filter.update(
            data.high_power(filtered=False)
        )

    #        _LOGGER.info("lows: %s mids: %s high: %s", self.lows_impulse, self.mids_impulse, self.high_impulse)

    def _text_to_show(self) -> str:
        text = self.config.text
        return self._ledfx.now_playing.with_song(text) if self.names_song else text

    @override
    def render(self) -> None:
        if not self.init and self._text_to_show() != self._text_laid_out:
            self.init = True  # another song plays: begin anew with its text
        super().render()

    def draw(self):
        if self.test:
            self.draw_test(self.m_draw)

        if self.sentence.wordcount == 0:
            return

        if self.use_gradient:
            color_array = self.get_gradient_color_vectorized1d(
                self.sentence.color_points
            ).astype(np.uint8)
        else:
            color_array = self.text_color

        self.impulses3 = [
            self.lows_impulse,
            self.mids_impulse,
            self.high_impulse,
        ]
        self.impulses = interpolate_to_length(
            self.impulses3,
            self.sentence.wordcount,
        )

        getattr(self, self.text_effect_funcs["func"])()

        self.sentence.update(self.passed)

        self.sentence.render(
            self.matrix,
            self.resize_method,
            color_array,
            values=self.values,
            values2=self.values2,
        )

        self.roll_gradient()

        if self.deep_diag:
            self.overlay.render(
                self.matrix,
                self.m_draw,
                values=self.values,
                values2=self.values2,
            )

    ############################################################################
    # side_scroll
    ############################################################################

    def side_scroll_init(self):
        # Positions are in screen units: -1 is the left edge, 1 the right one.
        self._set_scroll_speed()

        space = self.sentence.space_block.w_width
        # Right to Left keeps the order it had before the text could move right.
        words = (
            self.sentence.words_left_to_right()
            if self.scrolls_right
            else self.sentence.wordblocks
        )
        width = sum(word.w_width + space for word in words) - space

        if self.base_speed == 0:
            left = -width / 2  # centered
        elif self.scrolls_right:
            left = -1 - width  # off the left edge
        else:
            left = 1  # off the right edge

        for word in words:
            word.pose.set_vectors(left + word.w_width / 2, 0, 0, 1, 10000)
            word.pose.d_pos = self.scroll_velocity
            left += word.w_width + space

        self.last_to_leave = words[0] if self.scrolls_right else words[-1]

    def _set_scroll_speed(self) -> None:
        self.base_speed = self.speed_option_1
        self.scroll_velocity = (self.base_speed, 0.0 if self.scrolls_right else 0.5)

    def side_scroll_func(self):
        word = self.last_to_leave
        if self.scrolls_right:
            scrolled_past = word.pose.x - word.w_width / 2 > 1
        else:
            scrolled_past = word.pose.x + word.w_width / 2 < -1
        if scrolled_past:
            self.side_scroll_init()
            # The text has scrolled through once: report it.
            virtual = self._virtual
            if virtual is not None:
                self._ledfx.events.fire_event(
                    EffectCycleCompleteEvent(virtual.id, self.id, self.instance_number)
                )
        for word in self.sentence.wordblocks:
            if self.option_1 and self.base_speed != 0:
                speed, angle = self.scroll_velocity
                word.pose.d_pos = (
                    speed * (1 + self.lows_impulse * self.multiplier),
                    angle,
                )
            if self.alpha:
                word.pose.alpha = min(1.0, 0.1 + self.lows_impulse * self.multiplier)

        # _LOGGER.info("%s)", self.sentence.wordblocks[0].pose.y)

    ############################################################################
    # words that take turns: Carousel, Pulse and Fade
    ############################################################################

    def take_turns_init(self) -> None:
        self.sentence.word_focus_active = True
        self.sentence.word_focused_on = 0
        self.sentence.word_focus = 0

    def next_turn_comes(self, shortest_turn_s: float = SHORTEST_TURN_S) -> float:
        """How far the word that has its turn has given way to the next one, from 0
        to 1. Also sets how long the turns are."""
        turn_s = self.value_option_1 * LONGEST_TURN_S
        if self.option_1:
            turn_s /= 1 + self.lows_impulse * self.multiplier
        self.sentence.d_word_focus = 1 / max(shortest_turn_s, turn_s)
        return max(0.0, (self.sentence.word_focus - (1 - CHANGING)) / CHANGING)

    def brightness_with(self, loud: float) -> float:
        return min(1.0, 0.1 + loud) if self.alpha else 1.0

    ############################################################################
    # carousel
    #
    # The words stand on a circle that is tilted towards who looks at it. The word
    # that has its turn is in front, in the middle and at full size. Behind it the
    # circle rises, and the words get smaller and darker.
    ############################################################################

    def carousel_init(self) -> None:
        self.take_turns_init()
        space = self.sentence.space_block.w_width
        room = [w.w_width * w.fitting_size + space for w in self.sentence.wordblocks]
        around = max(0.01, sum(room))  # a letter that the font lacks can have no width
        # The words touch only if all were at full size. Much of a long text is off
        # the display.
        self.carousel_radius = max(0.5, around / (2 * math.pi))
        # Where each stands, from the first one on. The last is the first again.
        middles = np.cumsum(room) - np.array(room) / 2
        places = (middles - middles[0]) / around * 2 * math.pi
        self.carousel_places = [*places.tolist(), 2 * math.pi]
        # The next word comes from where the text goes on.
        self.carousel_side = -1 if reads_right_to_left(self.sentence.text) else 1

    def carousel_func(self) -> None:
        changed = self.next_turn_comes(SHORTEST_CAROUSEL_TURN_S)
        softly = changed * changed * (3 - 2 * changed)
        focused_on = self.sentence.word_focused_on
        here, there = self.carousel_places[focused_on : focused_on + 2]
        turned = tween(here, there, softly)

        nearness: list[float] = []
        for idx, word in enumerate(self.sentence.wordblocks):
            angle = self.carousel_places[idx] - turned
            near = (1 + math.cos(angle)) / 2  # 1 in front, 0 at the back
            nearness.append(near)
            word.pose.x = math.sin(angle) * self.carousel_radius * self.carousel_side
            word.pose.y = (near - 1) / 2
            word.pose.size = word.fitting_size * tween(0.3, 1, near)
            with_sound = self.brightness_with(self.impulses[idx] * self.multiplier)
            word.pose.alpha = tween(0.2 * with_sound, 1, near)
            word.pose.life = 1
        self.sentence.drawing_order = sorted(
            range(len(nearness)), key=nearness.__getitem__
        )

    ############################################################################
    # wave
    #
    # this is more of a default effect for testing primitives at this point
    ############################################################################

    def wave_init(self):
        # _LOGGER.info("wave_init: %s %s", self.sentence.text, self.passed)
        # wave is the temp home for any old spam effect
        offset = 2 / (self.sentence.wordcount + 5)
        for idx, word in enumerate(self.sentence.wordblocks):
            word.pose.set_vectors(
                -1 + (idx + 3) * offset, -1 + (idx + 3) * offset, 0, 1, 10
            )
            word.pose.d_pos = (0.2, 1 / self.sentence.wordcount * idx)
            word.pose.lefty_righty = 1 if idx % 2 == 0 else -1

    def wave_func(self):
        # _LOGGER.info("wave_func: %s %s", self.sentence.text, self.passed)
        for idx, word in enumerate(self.sentence.wordblocks):
            word.pose.d_rotation = (
                self.impulses[idx] * self.multiplier * word.pose.lefty_righty
            )

            word.pose.size = 0.3 + self.impulses[idx] * self.multiplier
            if self.alpha:
                word.pose.alpha = min(1.0, 0.1 + self.impulses[idx] * self.multiplier)
            if word.pose.life <= 0:
                word.pose.life = 10
                word.pose.d_pos = (-word.pose.d_pos[0], word.pose.d_pos[1])

    ############################################################################
    # spokes
    ############################################################################

    # A spoke based effect with the word index dictacting how far
    # round the circle to calculate base positions
    # each base posiiton will be calculated from scratch every frame allowing
    # rotation of the overall spokes to be applied, its an alternative way to
    # deal with animation of positions other than deltas
    # work rotation will still be delta based
    # base positions will be mapped every third to lows, mids, highs, for word
    # size and radius

    # option 1 switch, flip flop rotation directions
    # value option 1, will be used to set the number of seconds a words stays in focus until we have a mechanic for that

    def spokes_init(self):
        self.spoke_spin: float = 0
        self.spokes = np.linspace(0, 2 * math.pi, self.sentence.wordcount + 1)[:-1]

        for idx, word in enumerate(self.sentence.wordblocks):
            # random seed angle between 0 and 1 so words dan't artificially line up in spin space
            word.pose.ang = random.random()

        # set up word focus basics
        self.sentence.word_focus_active = True
        self.sentence.word_focused_on = 0
        self.sentence.word_focus = 0
        self._set_spokes_turns()

    def _set_spokes_turns(self) -> None:
        # how long it takes word_focus to get from 0 to 1
        self.sentence.d_word_focus = 1 / (max(0.01, self.value_option_1) * 5)

    def spokes_func(self):
        self.spoke_spin += (
            self.lows_impulse * self.multiplier * 0.01 * self.steps_passed
        )
        self.spoke_spin %= 2 * np.pi
        for idx, word in enumerate(self.sentence.wordblocks):
            impulse = self.impulses3[idx % 3] * self.multiplier
            if self.option_1 and idx % 2 == 0:
                spoke_spin = -self.spoke_spin
                word.pose.d_rotation = -impulse
            else:
                spoke_spin = self.spoke_spin
                word.pose.d_rotation = impulse
            angle = self.spokes[idx] + spoke_spin
            word.pose.x = math.cos(angle) * (1 * impulse + 0.3)
            word.pose.y = math.sin(angle) * (1 * impulse + 0.3)
            word.pose.life = 1
            word.pose.size = 0.3 + impulse
            if self.alpha:
                word.pose.alpha = min(1.0, 0.1 + impulse)

        # when a word goes into focus we can use the life counter to control its migration in and out of the center
        # twean the new calculated value to the center values in some manner
        # TODO: consider overriding color for word in focus, expensive

        focus_word = self.sentence.wordblocks[self.sentence.word_focused_on]
        if self.sentence.word_focus < 0.2:
            transition = 5 * self.sentence.word_focus
        elif self.sentence.word_focus > 0.8:
            transition = 5 * (1 - self.sentence.word_focus)
        else:
            transition = 1

        # _LOGGER.info("focus_word: %s text (%s) %s transition: %s", self.sentence.word_focused_on, focus_word.text, self.sentence.word_focus, transition)

        focus_word.pose.size = tween(
            focus_word.pose.size,
            0.8 + (self.lows_impulse * self.multiplier / 2),
            transition,
        )
        focus_word.pose.x = tween(focus_word.pose.x, 0, transition)
        focus_word.pose.y = tween(focus_word.pose.y, 0, transition)
        focus_word.pose.ang = tween(focus_word.pose.ang, 0, transition)
        focus_word.pose.d_rotation = tween(focus_word.pose.d_rotation, 0, transition)
        focus_word.pose.alpha = tween(focus_word.pose.alpha, 1.0, transition)

    ############################################################################
    # pulse
    #
    # One word at a time. It grows with the bass at once, and shrinks slowly, so that it
    # swells with a fast bass and doesn't flicker.
    ############################################################################

    def pulse_init(self) -> None:
        self.take_turns_init()
        self.loudest = 0.0
        self.since_loudest_s = 0.0

    def pulse_func(self) -> None:
        self.next_turn_comes()
        swell = self.swell_with(min(1.0, self.lows_impulse * self.multiplier))
        for idx, word in enumerate(self.sentence.wordblocks):
            word.pose.life = 1 if idx == self.sentence.word_focused_on else 0
            word.pose.size = word.fitting_size * tween(0.5, 1, swell)
            word.pose.alpha = self.brightness_with(swell)

    def swell_with(self, loud: float) -> float:
        """As loud as it is now, or what is left of the last loud moment. That falls
        slowly at first, so little of it is gone when the next kick comes soon."""
        self.since_loudest_s += self.passed
        gone = min(1.0, self.since_loudest_s / SHRINKS_IN_S) ** 2
        left = self.loudest * (1 - gone)
        if loud < left:
            return left
        self.loudest = loud
        self.since_loudest_s = 0.0
        return loud

    ############################################################################
    # fade
    #
    # One word at a time, which fades out while the next one fades in
    ############################################################################

    def fade_init(self) -> None:
        self.take_turns_init()

    def fade_func(self) -> None:
        changed = self.next_turn_comes()
        words = self.sentence.wordblocks
        focused_on = self.sentence.word_focused_on
        for word in words:
            word.pose.life = 1
            word.pose.size = word.fitting_size
            word.pose.alpha = 0
        brightness = self.brightness_with(self.lows_impulse * self.multiplier)
        if len(words) == 1:  # out, and in again
            words[0].pose.alpha = abs(1 - 2 * changed) * brightness
        else:
            words[focused_on].pose.alpha = (1 - changed) * brightness
            words[(focused_on + 1) % len(words)].pose.alpha = changed * brightness
