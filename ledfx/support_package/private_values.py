"""What of a user's is private, as far as LedFx's settings and computer tell.

A name gets a word, such as [Light 1], and the same one everywhere. That goes for the
id that belongs to a name as well, as LedFx's log has both. A secret and any other
text of the user's get none: they only become [...]. Nothing that leaves this module
says which word stands for which name.
"""

import base64
import json
import re
import unicodedata
import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import Literal

from ledfx.configuration.migrations.legacy import generate_id

LEFT_OUT = "[...]"

NameKind = Literal[
    "Address",
    "Color",
    "Computer",
    "Connection",
    "Effect",
    "Folder",
    "Gradient",
    "Hub",
    "Light",
    "Playlist",
    "Preset",
    "Scene",
    "Sound input",
    "Sound range",
    "Sound server",
    "User",
    "Venue",
]

# What the sections of config.json hold, those of LedFx 2 too.
_KINDS: Mapping[str, NameKind] = {
    "devices": "Light",
    "displays": "Light",
    "effect_definitions": "Effect",
    "hubs": "Hub",
    "ignored_found": "Light",
    "integrations": "Connection",
    "melbank_collection": "Sound range",
    "playlists": "Playlist",
    "scenes": "Scene",
    "sendspin_servers": "Sound server",
    "snapcast_servers": "Sound server",
    "user_colors": "Color",
    "user_gradients": "Gradient",
    "user_presets": "Preset",
    "venues": "Venue",
    "virtuals": "Light",
}
_NAMES = frozenset({"id", "name"})
ADDRESSES = frozenset(
    {
        "address",
        "allowed_hosts",
        "allowed_origins",
        "bind_address",
        "hardware_id",
        "host",
        "hosts",
        "ip",
        "ip_address",
        "lifx_broadcast_address",
        "server_url",
    }
)
# Beside those that LedFx's models mark: of LedFx 2, of types that are gone, and
# of a login in an address.
_SECRETS = frozenset(
    {
        "api_key",
        "auth_token",
        "clientkey",
        "passwd",
        "password",
        "secret",
        "token",
        "username",
    }
)
# A shorter secret is only found where it stands alone, or half of the text would go.
SHORTEST_SECRET_INSIDE = 4
_SHORTEST_TEXT = 3
_SETTING = re.compile(r"[a-z][a-z0-9_]*")
_MADE_BY_LEDFX = re.compile(r"(?i)melbank[ _-]?\d+")
_PAIR_IN_JSON = re.compile(
    r'"((?:[^"\\]|\\.)*)"(?:\s*:\s*(?:"((?:[^"\\]|\\.)*)"|(-?\d[\d.]*)))?'
)


def forms_of(text: str) -> set[str]:
    """How text can stand in a log, a traceback, an address or JSON. Upper and lower
    case count as the same, so those are not among them."""
    forms: set[str] = set()
    for one in {text, text.strip(), *_unicode_forms(text)}:
        as_bytes = one.encode("utf-8", "surrogatepass")
        written = {
            one,
            repr(one)[1:-1],
            ascii(one)[1:-1],
            repr(as_bytes)[2:-1],
            json.dumps(one)[1:-1],
            urllib.parse.quote_from_bytes(as_bytes),
            urllib.parse.quote_from_bytes(as_bytes, safe=""),
            urllib.parse.quote_from_bytes(as_bytes, safe=" ").replace(" ", "+"),
            one.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
        }
        written |= {form.replace("'", "\\'") for form in written}
        # A text in a list in a text, as in the message of an error.
        forms |= written | {repr(form)[1:-1] for form in written}
    return {form for form in forms if form.strip()}


def _unicode_forms(text: str) -> Iterable[str]:
    # macOS takes a letter with an accent apart.
    return (unicodedata.normalize("NFC", text), unicodedata.normalize("NFD", text))


class PrivateValues:
    """The names, secrets and texts to look for, and the word for each name."""

    def __init__(
        self,
        secret_settings: Iterable[str] = (),
        is_public: Callable[[str], bool] = lambda _text: False,
    ) -> None:
        """is_public: whether the value of a setting is one of LedFx's own."""
        self._is_public = is_public
        self._secret_settings = _SECRETS | frozenset(secret_settings)
        self._count: Counter[str] = Counter()
        self._words: dict[str, str] = {}
        self.names: dict[str, str] = {}  # each text to its word
        self.secrets: set[str] = set()

    def word_for(self, kind: NameKind, *texts: object) -> str:
        """The word for a thing that goes by these texts: its name, its id."""
        known = [
            text
            for text in texts
            if isinstance(text, str)
            and _is_worth_a_word(text)
            and not (kind == "Sound range" and _MADE_BY_LEDFX.fullmatch(text))
        ]
        if not known:
            return LEFT_OUT
        words = [self._words.get(text.strip().casefold()) for text in known]
        word = next((word for word in words if word not in (None, LEFT_OUT)), None)
        if word is None:
            self._count[kind] += 1
            word = f"[{kind} {self._count[kind]}]"
        for text in known:
            if self._words.get(text.strip().casefold()) in (None, LEFT_OUT):
                self._words[text.strip().casefold()] = word
                self.names[text] = word
                # LedFx 2 made its ids from names, and Home Assistant still does.
                if (made := generate_id(text)) != "default" and len(made) > 2:
                    for form in (made, made.replace("-", "_")):
                        if self._words.setdefault(form, word) == word:
                            self.names.setdefault(form, word)
        return word

    def known_word(self, text: str) -> str | None:
        """The word for text, or None when it is no name that LedFx knows."""
        return self._words.get(text.strip().casefold())

    def counted(self) -> Mapping[str, int]:
        """How many words there are of each kind."""
        return self._count

    def add_secret(self, value: object) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (dict, list)):
            for one in value.values() if isinstance(value, dict) else value:
                self.add_secret(one)
            return
        text = str(value)
        if text.strip():
            self.secrets.add(text)
            as_bytes = text.encode("utf-8", "surrogatepass")
            if len(text) >= SHORTEST_SECRET_INSIDE:
                self.secrets.add(base64.b64encode(as_bytes).decode().rstrip("="))

    def add_text(self, text: str) -> None:
        """A text that is neither a name nor a secret, and still nobody's business."""
        if (
            len(text.strip()) >= _SHORTEST_TEXT
            and _is_worth_a_word(text)
            and not self._is_public(text)
        ):
            key = text.strip().casefold()
            if key not in self._words:
                self._words[key] = LEFT_OUT
                self.names[text] = LEFT_OUT

    def add_address(self, text: str) -> None:
        """An address, and the login in it."""
        rest = text.partition("://")[2] or text
        login, at, place = rest.rpartition("@")
        if at:
            for part in (login, *login.split(":", 1)):
                self.add_secret(urllib.parse.unquote(part))
        place, _, asked = place.partition("?")
        for _name, value in urllib.parse.parse_qsl(asked):
            self.add_secret(value)
        host, _, path = place.partition("/")
        for part in path.split("/"):
            if len(part) >= 2 * SHORTEST_SECRET_INSIDE:  # not "sendspin"
                self.add_text(part)
        host = re.sub(r":\d+$", "", host).strip("[]")
        if host and not is_public_address(host):
            self.word_for("Address", host)

    # ---- a config ----

    def add_config(self, config: object) -> None:
        """Everything in a config, of whichever version."""
        if not isinstance(config, dict):
            self._add(config, "", None)
            return
        for section, held in config.items():
            kind = _KINDS.get(section)
            if section == "user_presets" and isinstance(held, dict):
                for presets in held.values():
                    self._add_things(presets, "Preset")
            elif kind is not None:
                self._add_things(held, kind)
            elif section == "audio" and isinstance(held, dict):
                self._add_audio(held)
            else:
                self._add(held, str(section), None)

    def _add_audio(self, audio: Mapping[str, object]) -> None:
        for setting, value in audio.items():
            if setting in ("audio_device_name", "audio_device_id"):
                name = audio.get("audio_device_name")
                self.add_sound_input(name, audio.get("audio_device_id"))
            else:
                self._add(value, setting, None)

    def add_sound_input(self, full_name: object, input_id: object = None) -> None:
        """An input by its name, with "ALSA: " before it or without. The id is worked
        out from the name, so somebody could try names until one fits."""
        if isinstance(full_name, str):
            self.word_for("Sound input", full_name, full_name.partition(": ")[2])
            self.word_for("Sound input", full_name, input_id)

    def _add_things(self, things: object, kind: NameKind) -> None:
        """A list of things with an id each, or a dict of them by their id."""
        if isinstance(things, dict):
            for key, thing in things.items():
                self._add_thing(thing, kind, key)
        elif isinstance(things, list):
            for thing in things:
                self._add_thing(thing, kind)

    def _add_thing(self, thing: object, kind: NameKind, key: object = None) -> None:
        if not isinstance(thing, dict):
            self._add(thing, "", kind)
            return
        config = thing.get("config")
        inner = config if isinstance(config, dict) else {}
        names = (thing.get("name"), inner.get("name"), thing.get("server_name"))
        self.word_for(kind, *names, thing.get("id"), key)
        self._add(thing, "", kind)

    def _add(self, value: object, setting: str, kind: NameKind | None) -> None:
        """value of a setting, and all that is in it."""
        if setting in self._secret_settings:
            self.add_secret(value)
        elif isinstance(value, dict):
            for key, one in value.items():
                if not _SETTING.fullmatch(str(key)):
                    self.add_text(str(key))
                self._add(one, str(key), kind)
        elif isinstance(value, list):
            for one in value:
                self._add(one, setting, kind)
        elif isinstance(value, str):
            if setting in ADDRESSES or "://" in value:
                self.add_address(value)
            elif setting in _NAMES and kind is not None:
                self.word_for(kind, value)
            else:
                self.add_text(value)

    def add_broken_config(self, text: str) -> None:
        """What looks like a setting in a text that isn't JSON."""
        for found in _PAIR_IN_JSON.finditer(text):
            setting, value, number = found.groups()
            if value is None and number is None:
                self.add_text(_unescaped(setting))
            elif setting in self._secret_settings:
                self.add_secret(number if value is None else _unescaped(value))
            elif value is not None:
                self._add(_unescaped(value), setting, "Light")


def _unescaped(text: str) -> str:
    try:
        return str(json.loads(f'"{text}"'))
    except ValueError:
        return text


def _is_worth_a_word(text: str) -> bool:
    """Not for an empty text, nor for LedFx's own name: that is in every line."""
    return bool(text.strip()) and text.strip().casefold() != "ledfx"


def is_public_address(host: str) -> bool:
    """Whether everybody has this address: it says nothing about a network."""
    return host.casefold() in {
        "0.0.0.0",
        "127.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "*",
        "localhost",
    }
