"""What LedFx's settings are called, what one can choose there, and which of a user's
settings everybody may see: numbers, switches, choices and colors. Other texts are left
out, so a setting that is added later is left out too until its type says more."""

import re
from collections.abc import Iterator, Mapping

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
)
from ledfx.configuration.fields import secret_fields
from ledfx.configuration.models import HubLogin, LedFxConfig
from ledfx.controls.mappings import ControlMapping
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.integrations import Integration
from ledfx.support_package.cleaning import (
    ADDRESSES,
    COLOR_OR_GRADIENT,
    LEFT_OUT,
    Cleaner,
)
from ledfx.support_package.pause import pause
from ledfx.support_package.shipped import is_shipped

SECRET = "[a password or key]"
# Too much about a person, or nothing about a fault.
_NOT_SHOWN = frozenset({"instance_id", "song_moments", "ignored_found"})
# Beside those that LedFx's models mark: of types that are gone.
_SECRETS = frozenset({"api_key", "auth_token", "password", "token", "username"})
_NEVER_A_CHOICE = ADDRESSES | {"id", "name"}
_HOLDS_A_COLOR = re.compile(r"color|gradient|_band$|^value$")
_COLORS = {*LEDFX_COLORS, *LEDFX_COLOR_IDS.values()} | {
    *LEDFX_GRADIENTS,
    *LEDFX_GRADIENT_IDS.values(),
}


class KnownSettings:
    """The names of all settings that LedFx ships, and what one can choose in each. The
    schemas don't have what LedFx learned from a device, so that is not shown."""

    def __init__(self) -> None:
        self.choices: dict[str, set[str]] = {}
        self.secret = set(_SECRETS | secret_fields(HubLogin))
        self._names_of_types: set[str] = set()
        types: set[str] = set()
        self._add(LedFxConfig.model_json_schema(), "")
        self._add(ControlMapping.model_json_schema(), "")
        for registry in (Device, Effect, Integration):
            for type_id, plugin in registry.registry().items():
                if is_shipped(plugin.__module__):
                    types.add(type_id)
                    self._names_of_types.add(str(getattr(plugin, "NAME", type_id)))
                    self.secret |= secret_fields(plugin.config_model())
                    self._add(plugin.config_model().model_json_schema(), "")
                    pause()
        for setting in ("type", "effects", "last_effect", "user_presets"):
            self.choices.setdefault(setting, set()).update(types)

    def _add(self, schema: object, setting: str) -> None:
        """The settings in a JSON schema, or in a part of it that is about setting."""
        if isinstance(schema, list):
            for part in schema:
                self._add(part, setting)
        if not isinstance(schema, dict):
            return
        for choice in (*schema.get("enum", ()), schema.get("const")):
            self._add_choice(setting, choice)
        self._add_choice(setting, schema.get("default"))
        for name, part in schema.items():
            if name in ("properties", "$defs"):
                for inner, about in part.items():
                    if name == "properties":
                        self.choices.setdefault(inner, set())
                    self._add(about, inner)
            elif name not in ("enum", "const", "default"):
                self._add(part, setting)

    def _add_choice(self, setting: str, choice: object) -> None:
        if isinstance(choice, str):
            self.choices.setdefault(setting, set()).add(choice)

    def words(self) -> Iterator[str]:
        """What a line of the log may show: the names, and what one can choose."""
        yield from self._names_of_types
        for name, choices in self.choices.items():
            yield name
            if name not in _NEVER_A_CHOICE:
                yield from choices


def settings_shown(
    config: Mapping[str, object], known: KnownSettings, cleaner: Cleaner
) -> object:
    """config as everybody may see it."""

    def of_dict(held: Mapping[str, object], holder: str) -> dict[str, object]:
        shown: dict[str, object] = {}
        unknown = 0
        for key, value in held.items():
            if key in known.choices or key in known.choices.get(holder, ()):
                shown[key] = of(value, key)
            elif (word := cleaner.word(key)) is not None:
                shown[word] = of(value, holder)
            else:
                unknown += 1
        if unknown:
            shown[LEFT_OUT] = unknown
        return shown

    def of(value: object, setting: str) -> object:
        if setting in known.secret:
            return SECRET if value else None
        if isinstance(value, (dict, list)):
            if setting in _NOT_SHOWN:
                return f"{LEFT_OUT} {len(value)}"
            if isinstance(value, dict):
                return of_dict(value, setting)
            return [of(one, setting) for one in value]
        if not isinstance(value, str) or not value:
            return cleaner.value(value) if value else value
        if setting not in _NEVER_A_CHOICE | _NOT_SHOWN:
            if value in known.choices.get(setting, ()):
                return value
            is_color = value in _COLORS or COLOR_OR_GRADIENT.fullmatch(value)
            if _HOLDS_A_COLOR.search(setting) and is_color:
                return value
        return cleaner.word(value) or LEFT_OUT

    return of_dict(config, "")
