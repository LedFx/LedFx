"""Which part of a value everybody may see, for a support package.

A value stays if it is a short number or a word that LedFx ships, and a version where
LedFx says that it is one. A name, an id or an address that is in the settings becomes
its word, such as [Light 1], the same one everywhere. All else becomes [...]: so what
nobody thought of is left out.

leaks() looks at the finished texts in another way, as a last check.
"""

import ipaddress
import json
import re
import unicodedata
import urllib.parse
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping

LEFT_OUT = "[...]"


class Plain(str):
    """A text that LedFx's own code has written, and no user or device."""

    __slots__ = ()


# What the sections of config.json hold.
_SECTIONS: Mapping[str, str] = {
    "devices": "Light",
    "effect_definitions": "Effect",
    "hubs": "Hub",
    "integrations": "Connection",
    "melbank_collection": "Sound range",
    "playlists": "Playlist",
    "scenes": "Scene",
    "sendspin_servers": "Sound server",
    "snapcast_servers": "Sound server",
    "user_colors": "Color",
    "user_gradients": "Gradient",
    "venues": "Venue",
    "virtuals": "Light",
}
ADDRESSES = frozenset(
    [
        "address",
        "allowed_hosts",
        "allowed_origins",
        "bind_address",
        "hardware_id",
        "host",
        "ip_address",
        "lifx_broadcast_address",
        "server_url",
    ]
)
_OF_EVERYBODY = frozenset(
    {"0.0.0.0", "127.0.0.1", "255.255.255.255", "::", "::1", "*", "localhost"}
)
_NAME_AND_ID = re.compile(r".* \(([^()]+)\)", re.DOTALL)  # ledfx.names.name_and_id
_VERSION = re.compile(r"v?\d+(\.\d+){1,3}([-.]?(dev|rc|alpha|beta|post|a|b)\.?\d*)?")
COLOR_OR_GRADIENT = re.compile(
    r"#[0-9A-Fa-f]{3,8}|(rgba?|linear-gradient|radial-gradient)"
    r"\((rgba?|deg|#[0-9A-Fa-f]{3,8}|[\d\s.,%()])+\)"
)
_WORD = re.compile(r"\[[A-Z][a-z ]+ \d+\]|\[\.\.\.\]|\[a password or key\]")
_MOST_OF_A_NUMBER = 1_000_000  # a longer one can be a serial number, or a phone's
_SHORTEST_TO_LOOK_FOR = 3


def _key(text: str) -> str:
    """The same for each way to write a name."""
    return unicodedata.normalize("NFC", text).strip().casefold()


def _address_key(text: str) -> str:
    """The same for each way to write an address, also with a port or in a URL."""
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", _key(text))
    host = re.split(r"[/?#]", host, maxsplit=1)[0].rpartition("@")[2]
    if (found := re.fullmatch(r"\[(.*)\](?::\d+)?|([^:]*):\d+", host)) is not None:
        host = found[2] if found[1] is None else found[1]
    host = host.partition("%")[0].rstrip(".")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        digits = re.sub(r"[:-]", "", host)
        return digits if re.fullmatch(r"[0-9a-f]{12}", digits) else host


class Cleaner:
    """Knows the names in one LedFx's settings, and LedFx's own words."""

    def __init__(self, own_words: Iterable[str]) -> None:
        self._own_words = frozenset(own_words)
        self._words: dict[str, str] = {}
        self._private: set[str] = set()
        self.counted: Counter[str] = Counter()

    # ---- what is private ----

    def add_config(self, config: Mapping[str, object]) -> None:
        for section, held in config.items():
            if (kind := _SECTIONS.get(section)) is not None:
                self._add_things(held, kind)
        presets = config.get("user_presets")
        for of_effect in presets.values() if isinstance(presets, dict) else ():
            self._add_things(of_effect, "Preset")
        audio = config.get("audio")
        if isinstance(audio, dict):
            self.add_sound_input(audio.get("audio_device_name"))
            self.add_name(
                "Sound input",
                audio.get("audio_device_name"),
                audio.get("audio_device_id"),
            )
        self._look_for(config, "")

    def _add_things(self, things: object, kind: str) -> None:
        """A list of things, or a dict of them by their id."""
        if isinstance(things, dict):
            pairs = list(things.items())
        else:
            pairs = [(None, one) for one in things] if isinstance(things, list) else []
        given: set[str] = set()
        for key, thing in pairs:
            if isinstance(thing, dict):
                inner = thing.get("config")
                name = inner.get("name") if isinstance(inner, dict) else None
                ids = (thing.get("id"), key)
                word = self.add_name(kind, thing.get("name"), name, *ids)
                if word in given:  # an old config can have two of the same name
                    word = self._new_word(kind)
                    self._words |= {
                        _key(one): word for one in ids if isinstance(one, str)
                    }
                given.add(word)
            else:
                self.add_name(kind, key)

    def _look_for(self, value: object, setting: str) -> None:
        """Every text and long number in the settings, for the last check."""
        if isinstance(value, Mapping):
            for key, one in value.items():
                self._look_for(str(key), "")
                self._look_for(one, str(key))
        elif isinstance(value, list):
            for one in value:
                self._look_for(one, setting)
        elif isinstance(value, str):
            if value and (setting in ADDRESSES or "://" in value):
                self.add_name("Address", _address_key(value))
            self.add_private(value)

    def add_private(self, text: str) -> None:
        """Something to look for in the last check."""
        if (
            len(text.strip()) >= _SHORTEST_TO_LOOK_FOR
            and text not in self._own_words
            and _address_key(text) not in _OF_EVERYBODY
            and not COLOR_OR_GRADIENT.fullmatch(text)  # it is shown, and tells nothing
        ):
            self._private.add(text)

    def add_sound_input(self, full_name: object) -> None:
        """An input by its name, with "ALSA: " before it or without."""
        if isinstance(full_name, str):
            self.add_name("Sound input", full_name, full_name.partition(": ")[2])

    def add_name(self, kind: str, *texts: object) -> str:
        """The word for a thing that goes by these texts: its name, its id."""
        keys = [_key(text) for text in texts if isinstance(text, str) and text.strip()]
        if not keys or keys[0] in _OF_EVERYBODY:
            return LEFT_OUT if not keys else keys[0]
        word = next((self._words[key] for key in keys if key in self._words), None)
        if word is None:
            word = self._new_word(kind)
        for key in keys:
            self._words.setdefault(key, word)
        return word

    def _new_word(self, kind: str) -> str:
        self.counted[kind] += 1
        return f"[{kind} {self.counted[kind]}]"

    # ---- what everybody may see ----

    def word(self, text: str) -> str | None:
        """The word for a name, an id or an address, or None for any other text."""
        if (word := self._words.get(_key(text))) is not None:
            return word
        if (both := _NAME_AND_ID.fullmatch(text)) is not None:
            return self._words.get(_key(both[1]))
        address = _address_key(text)
        if address in _OF_EVERYBODY:
            return address
        try:
            ipaddress.ip_address(address)
        except ValueError:
            return self._words.get(address)
        return self.add_name("Address", address)  # one that is in no setting

    def version(self, text: str) -> str:
        """For a text that is a version by the place it is from."""
        return text if _VERSION.fullmatch(text) else LEFT_OUT

    def value(self, value: object) -> object:
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            is_short = abs(value) < _MOST_OF_A_NUMBER
            return (
                LEFT_OUT
                if not is_short
                else round(value, 3)
                if isinstance(value, float)
                else value
            )
        if isinstance(value, str):
            word = self.word(value)
            if value in self._own_words:
                # A light that is called "rain": its word in the place of an effect
                # would tell what it is called.
                return value if word is None else LEFT_OUT
            return word or LEFT_OUT
        if isinstance(value, list):
            return [self.value(one) for one in value]
        return LEFT_OUT

    # ---- the last check ----

    def leaks(self, texts: Iterable[str], own_texts: Iterable[str]) -> set[str]:
        """Those of the texts that have something private in them after all. own_texts
        are from LedFx's code, where a word such as "device" is nobody's light."""
        values = {text for text in texts if text not in self._own_words}
        own = {text for text in own_texts if text not in values}
        joined = _WORD.sub(" ", "\n".join((*values, *own))).casefold()
        there = {
            form: text.isalpha()
            for text in self._private
            for form in _forms_of(text)
            if form in joined
        }
        return {
            text
            for text in (*values, *own)
            for form, is_plain_word in there.items()
            if form in _WORD.sub(" ", text).casefold()
            and not (is_plain_word and text in own)
        }


def _forms_of(text: str) -> Iterator[str]:
    """How a text can stand in another: as it is, in a list or an error, in a URL."""
    for one in {text.strip(), unicodedata.normalize("NFD", text.strip())}:
        yield one.casefold()
        yield repr(one)[1:-1].casefold()
        yield ascii(one)[1:-1].casefold()
        yield json.dumps(one)[1:-1].casefold()
        yield urllib.parse.quote(one, errors="replace").casefold()
