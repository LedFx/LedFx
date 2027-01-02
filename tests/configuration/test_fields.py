from collections.abc import Callable
from typing import Annotated, cast

import pytest
from pydantic import BaseModel, Field, ValidationError

from ledfx import audio_devices
from ledfx.configuration.fields import (
    RUNTIME_CONTEXT,
    X_ENUM_SOURCE,
    X_OMIT_DEFAULT,
    X_REQUIRED_WHEN,
    AudioDeviceIndex,
    CoercedFloat,
    CoercedInt,
    Color,
    EnumSource,
    Fps,
    InForms,
    IPv4,
    JsonExtra,
    OneOf,
    RequiredWhen,
    coerce,
)
from ledfx.configuration.models import LedFxModel, validate_dict
from ledfx.effect_builder.parameters import Choice, Choices
from ledfx.errors import field_error
from ledfx.messages import BadValue
from ledfx.utils import AVAILABLE_FPS
from tests.test_utilities.sentences import refused_with


class Sample(LedFxModel):
    count: CoercedInt = Field(3, ge=0, le=10)
    ratio: CoercedFloat = Field(0.5, ge=0, le=1)
    color: Color = "red"
    fps: Fps = 60
    ip: IPv4 = "255.255.255.255"
    mode: Annotated[str, OneOf(["a", "b"])] = "a"
    label: str | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})


def test_coerce_matches_voluptuous_truncation() -> None:
    assert Sample(count=1.7).count == 1
    assert Sample(count="4").count == 4
    with pytest.raises(ValidationError):
        Sample(count="abc")


def test_coerce_overflow_is_a_validation_error() -> None:
    # int(inf) and float(10**400) raise OverflowError, not ValueError.
    with pytest.raises(ValidationError):
        Sample(count=float("inf"))
    with pytest.raises(ValidationError):
        Sample(ratio=10**400)


def test_defaults_are_validated_and_normalised() -> None:
    assert Sample().color == "#ff0000"


def test_range_rejects_out_of_bounds() -> None:
    with pytest.raises(ValidationError):
        Sample(ratio=1.5)


class Delivery(LedFxModel):
    by: str = "post"
    street: Annotated[str | None, RequiredWhen("by", "post", "post needs a street")] = (
        None
    )
    parcels: int = Field(1, ge=1)


@pytest.mark.parametrize("street", [{}, {"street": None}, {"street": ""}])
@pytest.mark.parametrize("by", [{}, {"by": "post"}])
def test_a_setting_that_another_makes_necessary_is_refused_when_empty(
    by: dict[str, str], street: dict[str, str | None]
) -> None:
    delivery: dict[str, object] = {**by, **street, "parcels": 0}
    with pytest.raises(ValidationError) as refused:
        Delivery.model_validate(delivery)
    errors = {error["loc"]: error["msg"] for error in refused.value.errors()}
    assert set(errors) == {("street",), ("parcels",)}
    assert errors["street",] == "post needs a street"


def test_a_setting_that_another_makes_necessary_can_be_empty_otherwise() -> None:
    assert Delivery(by="hand").street is None
    assert Delivery(by="post", street="Main").street == "Main"
    street = Delivery.model_json_schema()["properties"]["street"]
    assert street[X_REQUIRED_WHEN] == {"by": "post"}


RATES = (10, 12, 15, 20, 24, 30, 40, 60, 120)


def test_a_frame_rate_is_one_that_ledfx_draws_and_never_more_than_asked() -> None:
    for asked in range(1, 1001):
        rate = Sample(fps=asked).fps
        assert rate in RATES
        assert rate <= max(asked, 10)
        assert not any(rate < other <= asked for other in RATES)


@pytest.mark.parametrize("no_rate", ["60", 60.0, None])
def test_a_frame_rate_is_a_whole_number(no_rate: object) -> None:
    with pytest.raises(ValidationError):
        Sample.model_validate({"fps": no_rate})


def test_a_device_type_from_elsewhere_finds_a_default_rate() -> None:
    """As those for LedFx 2 do, which took the list from ledfx.utils."""
    assert next(fps for fps in AVAILABLE_FPS if fps >= 60) == 60
    assert next(fps for fps in AVAILABLE_FPS if fps >= 25) == 30
    assert list(AVAILABLE_FPS.keys())[-1] == 120


def test_ipv4() -> None:
    with pytest.raises(ValidationError):
        Sample(ip="999.1.1.1")


def test_one_of_validates_and_emits_enum() -> None:
    with pytest.raises(ValidationError):
        Sample(mode="c")
    assert Sample.model_json_schema()["properties"]["mode"]["enum"] == ["a", "b"]


def test_one_of_reevaluates_callable_options() -> None:
    options = ["x"]

    class Dyn(LedFxModel):
        v: Annotated[str, OneOf(lambda: options)] = "x"

    options.append("y")
    assert Dyn(v="y").v == "y"
    assert Dyn.model_json_schema()["properties"]["v"]["enum"] == ["x", "y"]


def test_constraints_emit_standard_keywords() -> None:
    class Items(BaseModel):
        values: list[Annotated[int, Field(ge=0, le=5), coerce(int)]] = [1]

    items = Items.model_json_schema()["properties"]["values"]["items"]
    assert items["minimum"] == 0 and items["maximum"] == 5


@pytest.fixture
def audio_source(monkeypatch: pytest.MonkeyPatch) -> None:
    from ledfx.configuration import fields
    from ledfx.effects import audio  # noqa: F401 - registers the real source first

    monkeypatch.setitem(
        fields._ENUM_SOURCES,
        "audio_devices",
        EnumSource(options=lambda: {0: "Default"}, validate=lambda v: 0),
    )


def test_enum_source_hook_runs_only_at_runtime(audio_source: None) -> None:
    class Audio(LedFxModel):
        device: AudioDeviceIndex = None

    assert Audio(device=99).device == 99  # load: stored value untouched
    assert Audio.model_validate({"device": 99}, context=RUNTIME_CONTEXT).device == 0
    assert validate_dict(Audio, {"device": 99}, runtime=True)["device"] == 0
    schema = Audio.model_json_schema()["properties"]["device"]
    assert schema[X_ENUM_SOURCE] == "audio_devices"


def test_unset_optionals_are_dropped_from_every_dump() -> None:
    out = validate_dict(Sample, {})
    assert "label" not in out
    assert "label" not in Sample().model_dump(mode="json")
    assert validate_dict(Sample, {"label": "x"})["label"] == "x"


def test_titles_use_generate_title() -> None:
    assert Sample.model_json_schema()["properties"]["count"]["title"] == "Count"


def test_runtime_audio_hook_sees_the_coerced_int(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ledfx.configuration.models import AudioInputConfig

    devices = {1: "One", 4: "Four"}
    monkeypatch.setattr(audio_devices, "input_devices", staticmethod(lambda: devices))
    monkeypatch.setattr(audio_devices, "default_device_index", staticmethod(lambda: 1))

    def device(value: object, runtime: bool) -> object:
        context = RUNTIME_CONTEXT if runtime else None
        config = AudioInputConfig.model_validate(
            {"audio_device": value}, context=context
        )
        return config.audio_device

    assert device("4", runtime=True) == 4  # was the default: checked before int()
    # The rest is as before: load keeps the value, runtime falls back to default.
    results = [device(v, rt) for v in (None, 4, 99, True) for rt in (False, True)]
    assert results == [None, 1, 4, 4, 99, 1, 1, 1]


@pytest.mark.parametrize("short", ["#ABC", "#abc", "#AbC"])
def test_a_short_hex_color_doubles_each_digit(short: str) -> None:
    """As in CSS: #abc is #aabbcc."""
    from ledfx.color import coerce_color, get_color_at_position, validate_color

    assert coerce_color(short) == "#aabbcc"
    assert validate_color(short) == "#aabbcc"
    gradient = f"linear-gradient(90deg, {short} 0%, #fff 100%)"
    assert get_color_at_position(gradient, 0.0) == "#aabbcc"
    assert get_color_at_position(gradient, 1.0) == "#ffffff"


def test_validate_gradient_takes_only_a_string() -> None:
    from ledfx.color import validate_gradient

    assert validate_gradient("red") == "red"
    for bad in ([1, 2, 3], (1, 2, 3), None):
        with refused_with(BadValue, "gradient_not_valid"):
            validate_gradient(cast("str", bad))


def test_validate_color_takes_only_a_string() -> None:
    from ledfx.color import coerce_color, validate_color

    assert validate_color("red") == "#ff0000"
    with refused_with(BadValue, "color_not_valid"):
        validate_color(cast("str", [1, 2, 3]))
    assert coerce_color([1, 2, 3]) == "#010203"
    assert coerce_color((1, 2, 3)) == "#010203"
    assert coerce_color("red") == "#ff0000"
    for bad in (5, None, {"a": 1}):
        with refused_with(BadValue, "color_not_valid"):
            coerce_color(bad)


@pytest.mark.parametrize(
    "bad", [[1, 2, 256], [-1, 0, 0], [True, 0, 0], [1.0, 2, 3], [1, 2], (1, 2, 300)]
)
def test_a_list_color_needs_three_int_channels_in_range(bad: object) -> None:
    from ledfx.color import coerce_color, parse_color

    for fn in (parse_color, coerce_color):
        with refused_with(BadValue, "color_channels_not_valid"):
            fn(cast("list[int]", bad))


def test_the_color_field_still_loads_a_list() -> None:
    """Old configs and v1 send [r, g, b]; the load path stays lenient."""
    assert Sample.model_validate({"color": [1, 2, 3]}).color == "#010203"


def test_the_v2_color_type_refuses_a_list() -> None:
    from pydantic import TypeAdapter

    from ledfx.api.v2.models.virtuals import ColorStr

    with pytest.raises(ValidationError):
        TypeAdapter(ColorStr).validate_python([1, 2, 3])


def test_a_stored_out_of_range_list_color_is_dropped_with_a_record() -> None:
    from ledfx.configuration.lenient import lenient_validate
    from ledfx.configuration.models import LedFxConfig

    dropped: list[str] = []
    config = lenient_validate(
        LedFxConfig,
        {
            "user_colors": {
                "ok": {"name": "Ok", "value": "#010203"},
                "wide": {"name": "Wide", "value": [1, 2, 300]},
            }
        },
        "",
        lambda path, _value, _errors: dropped.append(path),
    )
    assert config is not None
    assert list(config.user_colors) == ["ok"]
    assert dropped == ["user_colors.wide"]
    with pytest.raises(ValidationError) as refused:
        Sample.model_validate({"color": [1, 2, 300]})
    [error] = refused.value.errors()
    assert field_error(error).type == "color_channels_not_valid"


@pytest.mark.parametrize(
    "make",
    [
        lambda: JsonExtra({"x-ledfx-v2": {"minLength": 1}}),
        lambda: InForms(labels={"a": "One"}, choice_help={"a": "The first one"}),
        lambda: OneOf(["a", "b"]),
        lambda: Choices({"a": Choice("One", "The first one")}),
    ],
    ids=["JsonExtra", "InForms", "OneOf", "Choices"],
)
def test_a_type_with_metadata_can_be_optional_on_every_python(
    make: Callable[[], object],
) -> None:
    """Python before 3.11.9 and 3.12.3 hashes both sides of ``X | None``, and so the
    metadata of X. Debian 12 has 3.11.2."""
    assert hash(make()) == hash(make())
