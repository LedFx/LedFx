"""A made-up LedFx folder in which every setting that can hold a text holds one that
nobody else may see. The settings come from LedFx's models, so a new one is in here by
itself."""

import types
from collections.abc import Iterator, Mapping
from typing import Annotated, Literal, NewType, Union, get_args, get_origin

from pydantic import BaseModel

from ledfx.configuration.fields import OneOf, secret_fields
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import (
    DeviceEntry,
    EffectEntry,
    IntegrationEntry,
    LedFxConfig,
    Preset,
    SceneVirtual,
)
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.integrations import Integration

# In every private text, in the way that it is typed here.
MARK = "Zoë's Qx"


class PrivateHome:
    """config: what is in config.json. texts: each private text in it, by its place."""

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}
        self.secrets: set[str] = set()
        self.config = self._filled(LedFxConfig, "")
        self.config["schema_version"] = CURRENT_SCHEMA_VERSION
        self.config["devices"] = self._plugins(DeviceEntry, Device, "devices")
        self.config["integrations"] = self._plugins(
            IntegrationEntry, Integration, "integrations"
        )
        self.config["user_presets"] = {
            type_id: {
                self._text(f"user_presets.{type_id}.key"): {
                    "name": self._text(f"user_presets.{type_id}.name"),
                    "config": self._filled(
                        effect.config_model(), f"user_presets.{type_id}.config"
                    ),
                }
            }
            for type_id, effect in Effect.registry().items()
        }

    def _text(self, place: str) -> str:
        text = f"{MARK}{len(self.texts)}q"
        self.texts[place] = text
        return text

    def _plugins(
        self,
        entry: type[BaseModel],
        registry: type[Device | Integration],
        place: str,
    ) -> list[dict[str, object]]:
        filled: list[dict[str, object]] = []
        for type_id, plugin in registry.registry().items():
            settings = self._filled(plugin.config_model(), f"{place}.{type_id}")
            settings["a_setting_that_is_gone"] = self._text(f"{place}.{type_id}.gone")
            one = self._filled(entry, f"{place}.{type_id}.entry")
            filled.append({**one, "type": type_id, "config": settings})
        gone = self._filled(entry, f"{place}.gone")
        settings = {"anything": self._text(f"{place}.gone.anything")}
        filled.append({**gone, "type": "a_type_that_is_gone", "config": settings})
        return filled

    def _filled(self, model: type[BaseModel], place: str) -> dict[str, object]:
        filled: dict[str, object] = {}
        for name, field in model.model_fields.items():
            one_of = [item for item in field.metadata if isinstance(item, OneOf)]
            here = f"{place}.{name}"
            if one_of:
                filled[name] = one_of[0].values()[0]
            elif name == "config" and issubclass(
                model, EffectEntry | SceneVirtual | Preset
            ):
                filled["type"] = "texter2d"
                filled[name] = self._filled(
                    Effect.registry()["texter2d"].config_model(), here
                )
            elif name == "type" and "config" in model.model_fields:
                filled.setdefault("type", self._text(here))
            else:
                filled[name] = self._value(field.annotation, here)
            if name in secret_fields(model):
                self.secrets.add(name)
        return filled

    def _value(self, kind: object, place: str) -> object:
        origin, inside = get_origin(kind), get_args(kind)
        if isinstance(kind, NewType):
            return self._value(kind.__supertype__, place)
        if origin is Annotated:
            return self._value(inside[0], place)
        if origin is Literal:
            return inside[0]
        if origin in (Union, types.UnionType):
            # The one that can hold the most, so not None or a switch.
            order = [part for part in inside if part not in (type(None), bool)]
            texts = [part for part in order if _can_hold_a_text(part)]
            return self._value((texts or order or [type(None)])[0], place)
        if origin in (list, tuple):
            item = inside[0] if inside else object
            return [self._value(item, f"{place}[]")]
        if origin in (dict, Mapping):
            return {
                self._text(f"{place}.key"): self._value(inside[1], f"{place}.value")
            }
        if kind is str or kind is object:
            return self._text(place)
        if isinstance(kind, type) and issubclass(kind, BaseModel):
            return self._filled(kind, place)
        return {bool: True, int: 7, float: 0.5}.get(kind) if kind else None  # type: ignore[call-overload]


def _can_hold_a_text(kind: object) -> bool:
    if isinstance(kind, NewType):
        return _can_hold_a_text(kind.__supertype__)
    if kind is str or kind is object:
        return True
    if isinstance(kind, type) and issubclass(kind, BaseModel):
        return True
    return get_origin(kind) is not Literal and any(
        _can_hold_a_text(part) for part in get_args(kind)
    )


def numbers_in(model: type[BaseModel]) -> Iterator[str]:
    """The names of the settings of model that are a number."""
    for name, field in model.model_fields.items():
        if not _can_hold_a_text(field.annotation):
            yield name
