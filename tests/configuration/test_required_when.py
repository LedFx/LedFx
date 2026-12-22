"""A setting that is only required while another has some value: what v2's form
schema says in JSON Schema's own words (if and then), and what LedFx checks."""

from collections.abc import Iterator
from itertools import product
from typing import Annotated

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.fields import X_REQUIRED_WHEN, RequiredWhen
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.configuration.models import LedFxModel
from ledfx.configuration.schema import export_schema, registered
from ledfx.devices import Device

load_plugin_registries()

Body = dict[str, object]
_LEFT_OUT = object()

# A good value for each setting that some device can't do without.
GOOD: Body = {
    "name": "Strip",
    "ip_address": "192.0.2.1",
    "group_name": "Desk",
    "street": "Main",
    "layers": 2,
}


class Order(LedFxModel):
    """Two such settings, one of them for a value that is not the default."""

    by: str = "post"
    street: Annotated[str | None, RequiredWhen("by", "post", "no street")] = None
    gift: bool = False
    layers: Annotated[int | None, RequiredWhen("gift", True, "no layers")] = None


def _form(model: type[BaseModel]) -> Body:
    form = export_schema(model, api="v2")
    Draft202012Validator.check_schema(form)
    return form


def _checked(model: type[BaseModel], body: Body) -> bool:
    try:
        model.model_validate(body)
    except ValidationError:
        return False
    return True


def test_the_form_says_it_as_json_schema() -> None:
    assert _form(Order)["allOf"] == [
        {
            "if": {"properties": {"by": {"const": "post"}}},
            "then": {
                "required": ["street"],
                "properties": {"street": {"type": "string", "minLength": 1}},
            },
        },
        {
            # Without gift there is none: its default is false.
            "if": {"properties": {"gift": {"const": True}}, "required": ["gift"]},
            "then": {
                "required": ["layers"],
                "properties": {"layers": {"type": "integer"}},
            },
        },
    ]


def test_one_condition_needs_no_list() -> None:
    e131 = _form(registered(Device)["e131"].config_model())
    assert e131["if"] == {"properties": {"transmission": {"const": "unicast"}}}
    assert e131["then"] == {
        "required": ["ip_address"],
        "properties": {"ip_address": {"type": "string", "minLength": 1}},
    }
    assert "allOf" not in e131


@pytest.mark.parametrize("model", [Order, registered(Device)["e131"].config_model()])
def test_v1_has_the_keyword_only(model: type[BaseModel]) -> None:
    v1 = export_schema(model)
    assert not {"if", "then", "allOf"} & set(v1)
    assert X_REQUIRED_WHEN in str(v1)


def _values(setting: Body) -> Iterator[object]:
    """Values at and beyond what the schema of a setting takes, and none."""
    yield from (None, "")
    if "default" in setting:
        yield setting["default"]
    for branch in map(as_dict, as_list(setting.get("anyOf")) or [setting]):
        yield from as_list(branch.get("enum"))
        for bound, beyond in (("minimum", -1), ("maximum", 1)):
            if isinstance(limit := branch.get(bound), int | float):
                yield from (limit, limit + beyond)


def _bodies(model: type[BaseModel], form: Body) -> Iterator[Body]:
    """A good body, and what one setting makes of it, or a setting and the one
    that makes it required: with each of their values, and left out."""
    settings = {name: as_dict(s) for name, s in as_dict(form["properties"]).items()}
    pairs = [
        (item.setting, name)
        for name, field in model.model_fields.items()
        for item in field.metadata
        if isinstance(item, RequiredWhen)
    ]
    needed = {*as_list(form.get("required")), *(name for _, name in pairs)}
    good = {name: GOOD[name] for name in settings if name in needed & set(GOOD)}
    yield good
    for names in [*((name,) for name in settings), *pairs]:
        rest = {name: value for name, value in good.items() if name not in names}
        choices = [
            [_LEFT_OUT, *_values(settings[name]), *_good(name)] for name in names
        ]
        for chosen in product(*choices):
            sent = zip(names, chosen, strict=True)
            yield rest | {name: v for name, v in sent if v is not _LEFT_OUT}


def _good(name: str) -> list[object]:
    return [GOOD[name]] if name in GOOD else []


@pytest.mark.parametrize(
    "model",
    [
        pytest.param(device.config_model(), id=type_id)
        for type_id, device in registered(Device).items()
    ]
    + [pytest.param(Order, id="two conditions")],
)
def test_a_form_and_the_check_agree(model: type[BaseModel]) -> None:
    """The form of a device takes the settings that the device takes. (A request
    can be refused for more: v2 has a few bounds that no form shows.)"""
    form = _form(model)
    validator = Draft202012Validator(form)
    bodies = list(_bodies(model, form))
    assert _checked(model, bodies[0]), bodies[0]
    results = [(validator.is_valid(body), _checked(model, body)) for body in bodies]
    differ = [
        (body, result)
        for body, result in zip(bodies, results, strict=True)
        if len(set(result)) > 1
    ]
    assert differ == []
    assert {fits for fits, _ in results} == {True, False}  # both kinds were tried
