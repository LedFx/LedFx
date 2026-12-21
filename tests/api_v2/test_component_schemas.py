"""component_schemas: the named schemas an API document refers to."""

import pytest
from pydantic import BaseModel, ConfigDict, TypeAdapter

from ledfx.api.v2.core.binding import BuildError
from ledfx.api.v2.core.component_schemas import component_schemas


class Colour(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


def test_each_input_refers_to_a_component() -> None:
    schemas, components = component_schemas(
        [("sent", "serialization", TypeAdapter[object](Colour))]
    )
    assert schemas == {
        ("sent", "serialization"): {"$ref": "#/components/schemas/Colour"}
    }
    assert components["Colour"]["required"] == ["name"]


def test_what_ledfx_sends_is_open_and_what_it_takes_is_closed() -> None:
    adapter = TypeAdapter[object](Colour)
    _, sent = component_schemas([("sent", "serialization", adapter)])
    _, taken = component_schemas([("taken", "validation", adapter)])
    assert "additionalProperties" not in sent["Colour"]
    assert taken["Colour"]["additionalProperties"] is False


def test_two_models_with_one_name_are_refused() -> None:
    first = Colour

    class Other(BaseModel):
        value: int

    Other.__name__ = "Colour"
    with pytest.raises(BuildError, match="component name 'Colour' is used by"):
        component_schemas(
            [
                ("a", "validation", TypeAdapter[object](first)),
                ("b", "validation", TypeAdapter[object](Other)),
            ]
        )
