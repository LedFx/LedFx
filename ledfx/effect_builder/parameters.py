"""The settings of a node, and what each can be.

A number can be a plain value, can follow the sound or can be a formula, as far
as its setting allows (Varies). A color or a gradient is a value or the id of a
palette entry. Each type here checks what was sent and says what is wrong where
it is wrong; in a formula, at the character.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    PlainValidator,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
)
from pydantic.fields import FieldInfo
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import (
    InitErrorDetails,
    PydanticCustomError,
    core_schema,
)

from ledfx.assets import BUILTIN_PREFIX
from ledfx.color import validate_color, validate_gradient
from ledfx.configuration.fields import (
    X_CHOICE_HELP,
    X_LABELS,
    X_PERCENT_OF,
    X_PICTURE,
    JsonExtra,
    PaletteSetting,
)
from ledfx.effect_builder.formula import (
    Formula,
    FormulaProblem,
    FormulaRefused,
    parse_formula,
)
from ledfx.effect_builder.sources import SOURCES, SourceName
from ledfx.errors import as_pydantic
from ledfx.ids import IdKind
from ledfx.messages import Message

X_VARIES = "x-ledfx-varies"

# What a formula can use besides the sources.
TIME = "t"
PIXEL_NAMES = ("x", "y")
_FORMULA_NAMES = (*PIXEL_NAMES, TIME, *SOURCES)

CLOSED = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class Varies(StrEnum):
    """How far a number can be anything but a plain value."""

    NEVER = "never"
    TIME = "time"  # it follows, or is a formula for the whole light
    PIXEL = "pixel"  # its formula can also differ from pixel to pixel


@dataclass(frozen=True)
class _Range:
    """The check of a plain number."""

    number: TypeAdapter[float]


@cache
def _range(lowest: float, highest: float) -> _Range:
    # Kept, since a TypeAdapter takes longer to make than a document to read.
    limits = Field(strict=True, allow_inf_nan=False, ge=lowest, le=highest)
    return _Range(TypeAdapter(Annotated[float, limits]))


def _in_range(value: object, info: ValidationInfo) -> float:
    """A number within the range of the setting it is for, which the context
    has (see Number)."""
    context = info.context
    assert isinstance(context, _Range)
    return context.number.validate_python(value)


_InRange = Annotated[float, PlainValidator(_in_range)]
_Milliseconds = Annotated[float, Field(ge=0, le=10_000)]


class Follow(BaseModel):
    """A number that follows the sound: from when there is none, to when it is
    loudest."""

    model_config = CLOSED

    follow: SourceName
    from_: _InRange = Field(alias="from")
    to: _InRange
    # The time to get 95 % of the way. None: as suits the source.
    rise_ms: _Milliseconds | None = None
    fall_ms: _Milliseconds | None = None
    # The plain value to go back to. Not used for drawing.
    value: _InRange | None = None


def _error_at(position: int, problem: FormulaProblem, text: str) -> InitErrorDetails:
    reason = as_pydantic(problem.told)
    return InitErrorDetails(type=reason, loc=(position,), input=text)


def _parsed(text: object) -> Formula:
    if not isinstance(text, str):
        raise PydanticCustomError("string_type", "Input should be a valid string")
    try:
        return parse_formula(text, _FORMULA_NAMES)
    except FormulaRefused as refused:
        raise ValidationError.from_exception_data(
            "Formula",
            [
                _error_at(problem.position, problem, text)
                for problem in refused.problems
            ],
        ) from None


class ByFormula(BaseModel):
    """A number that a formula works out."""

    model_config = CLOSED

    formula: Annotated[Formula, PlainValidator(_parsed)]
    # The plain value to go back to. Not used for drawing.
    value: _InRange | None = None


Setting = float | Follow | ByFormula


@dataclass(frozen=True)
class Number:
    """Annotated metadata: a number of a node, from lowest to highest.

    Its JSON Schema is that of the plain value, for a form, with how far it
    varies. percent_of: as in InForms, for one that people see as a percentage."""

    lowest: float
    highest: float
    varies: Varies = Varies.TIME
    percent_of: float | None = None

    def _checked(self, value: object) -> Setting:
        limits = _range(self.lowest, self.highest)
        if not isinstance(value, Mapping):
            return limits.number.validate_python(value)
        if self.varies is Varies.NEVER:
            raise PydanticCustomError(
                "not_a_plain_value", "This setting can only be a plain number"
            )
        if "follow" in value:
            return Follow.model_validate(value, context=limits)
        if "formula" in value:
            by_formula = ByFormula.model_validate(value, context=limits)
            self._ensure_fits(by_formula.formula)
            return by_formula
        raise PydanticCustomError(
            "not_a_setting", 'A setting is a number, or has "follow" or "formula"'
        )

    def _ensure_fits(self, formula: Formula) -> None:
        if self.varies is Varies.PIXEL:
            return
        problems = [
            FormulaProblem(
                formula.names[name],
                Message(
                    "formula_name_not_here",
                    "{name} can't be used here: this setting is one number for the"
                    " whole light",
                    name=name,
                ),
            )
            for name in PIXEL_NAMES
            if name in formula.names
        ]
        if problems:
            raise ValidationError.from_exception_data(
                "Formula",
                [
                    {
                        **_error_at(problem.position, problem, formula.text),
                        "loc": ("formula", problem.position),
                    }
                    for problem in problems
                ],
            )

    def __get_pydantic_core_schema__(
        self, source: object, handler: object
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_plain_validator_function(self._checked)

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        shown = {} if self.percent_of is None else {X_PERCENT_OF: self.percent_of}
        return {
            "type": "number",
            "minimum": self.lowest,
            "maximum": self.highest,
            X_VARIES: str(self.varies),
            **shown,
        }


def share(
    lowest: float = 0, highest: float = 1, varies: Varies = Varies.TIME
) -> Number:
    """A number that is a share of a whole: 1 is 100%."""
    return Number(lowest, highest, varies, percent_of=1)


# On a whole number, which has no Number: it says that it stays as it is too.
IS_PLAIN = JsonExtra({X_VARIES: str(Varies.NEVER)})


def number_of(field: FieldInfo) -> Number | None:
    """What the number of a model's field can be. None: it is no number."""
    return next((data for data in field.metadata if isinstance(data, Number)), None)


Color = Annotated[
    str,
    Field(min_length=1, max_length=256),
    AfterValidator(PaletteSetting(IdKind.COLOR, "colors", validate_color)),
    JsonExtra({"format": "color"}),
]
Gradient = Annotated[
    str,
    Field(min_length=1, max_length=4096),
    AfterValidator(PaletteSetting(IdKind.GRADIENT, "gradients", validate_gradient)),
    JsonExtra({"format": "gradient"}),
]


# Letters stand side by side, so what breaks a line or moves on has no place.
_NOT_IN_A_LINE = r"\x00-\x1f\x7f-\x9f\u2028\u2029"


def _one_line(text: str) -> str:
    if re.search(f"[{_NOT_IN_A_LINE}]", text):
        raise PydanticCustomError(
            "one_line", "The text has to be one line, without tabs"
        )
    return text


TextLine = Annotated[
    str,
    Field(min_length=1, max_length=200),
    AfterValidator(_one_line),
    JsonExtra({"pattern": f"^[^{_NOT_IN_A_LINE}]*$"}),
]


# What stands before a colon: https, file, data, or a drive of Windows.
_SCHEME = r"[A-Za-z][A-Za-z0-9+.\-]*:"
_FROM_THE_WEB = re.compile(r"\s*(?:https?|ftp):", re.IGNORECASE)
_NOT_A_PATH = re.compile(rf"\s*(?:{_SCHEME}|[/\\])")


def _picture_of_ledfx(src: str) -> str:
    path = src.removeprefix(BUILTIN_PREFIX)
    if _FROM_THE_WEB.match(path):
        raise PydanticCustomError(
            "picture_from_the_web",
            "A picture from the web can't be used here. Upload it first, then choose"
            " it from your pictures",
        )
    if _NOT_A_PATH.match(path) or ".." in re.split(r"[/\\]", path):
        raise PydanticCustomError(
            "not_a_picture_of_ledfx",
            "Choose one of your pictures or a built-in one. Upload a new one first",
        )
    return src


# A picture that LedFx has: never one from the web, which a client reads in the
# pattern. Empty: none.
OwnPictureSrc = Annotated[
    str,
    Field(
        max_length=2048,
        json_schema_extra={
            X_PICTURE: True,
            "pattern": rf"^(?:{BUILTIN_PREFIX}|(?!{_SCHEME}|[/\\]))",
        },
    ),
    AfterValidator(_picture_of_ledfx),
]


@dataclass(frozen=True)
class Choice:
    label: str
    help: str


@dataclass(frozen=True)
class Choices:
    """Annotated metadata: a name for people and one line of help for each value
    of a Literal."""

    by_value: Mapping[str, Choice] = field(hash=False)

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        return {
            **handler(schema),
            X_LABELS: {value: choice.label for value, choice in self.by_value.items()},
            X_CHOICE_HELP: {
                value: choice.help for value, choice in self.by_value.items()
            },
        }
