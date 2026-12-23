"""Sentences for people: their keys, and the list of those that have none yet.

The list, tests/plain_sentences_allowlist.txt, may only get shorter. After giving
sentences a key, make it again:

    uv run python -m tests.test_messages > tests/plain_sentences_allowlist.txt
"""

import ast
import pickle
import re
import string
from collections import defaultdict
from pathlib import Path
from typing import get_args

import pytest
from pydantic_core.core_schema import ErrorType

from ledfx.errors import (
    _NOT_FOUND,
    _UNKNOWN_ID,
    Conflict,
    InUse,
    LedFxError,
    NotFound,
    UnknownId,
    told_in,
)
from ledfx.messages import BadValue, Message, Sentence, message_in
from ledfx.trouble import Trouble, trouble_after_failure
from tests.test_utilities.boundary_scan import (
    last_name,
    load_allowlist,
    new_violations,
    stale_entries,
)
from tests.test_utilities.sentence_scan import (
    custom_errors,
    keyed_sentences,
    plain_sentences,
    scan,
    sources,
)

ALLOWLIST = Path(__file__).with_name("plain_sentences_allowlist.txt")
KEY = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)+")
# LedFx's own words for things that people know by another name.
NOT_IN_A_KEY = {
    "asset": "picture",
    "draft": "an effect that is being tried out",
    "venue": "pad set",
    "virtual": "light",
}
_OUR_WORDS = NOT_IN_A_KEY.keys() | {f"{word}s" for word in NOT_IN_A_KEY}

NOT_ACTIVE = Message("light_not_active", '"{name}" is not active', name="Sofa")


def test_a_message_reads_as_its_english():
    assert str(NOT_ACTIVE) == '"Sofa" is not active'
    assert NOT_ACTIVE.key == "light_not_active"
    assert NOT_ACTIVE.values == {"name": "Sofa"}


def test_a_value_with_braces_stays_as_it_is():
    message = Message("light_not_active", '"{name}" is not active', name="{x} {}")
    assert str(message) == '"{x} {}" is not active'


def test_a_sentence_makes_messages():
    sentence = Sentence("light_not_active", '"{name}" is not active')
    assert sentence(name="Sofa") == NOT_ACTIVE


def test_an_error_has_the_english_and_the_message():
    error = Conflict(NOT_ACTIVE)
    assert (str(error), error.detail) == ('"Sofa" is not active',) * 2
    assert error.message == NOT_ACTIVE == error.told
    plain = Conflict("Something")
    assert (plain.message, plain.told) == (None, "Something")


@pytest.mark.parametrize(
    "error",
    [
        Conflict(NOT_ACTIVE),
        InUse(NOT_ACTIVE, "virtual", "vrt_1"),
        NotFound("Virtual", "vrt_1"),
        NotFound("Integration", "int_1", of_v1="QLC integration"),
        UnknownId("pad_set", "x"),
    ],
)
def test_a_pickled_error_keeps_its_message(error: LedFxError) -> None:
    again = pickle.loads(pickle.dumps(error))
    assert again.message == error.message is not None
    assert (str(again), again.detail) == (str(error), error.detail)


@pytest.mark.parametrize("kind", _NOT_FOUND)
def test_not_found_has_a_key_for_each_kind(kind: str) -> None:
    error = NotFound(kind, "x")
    assert error.message is not None
    assert error.message.values == {"id": "x"}


@pytest.mark.parametrize("kind", _UNKNOWN_ID)
def test_unknown_id_has_a_key_for_each_kind(kind: str) -> None:
    assert UnknownId(kind, "x").message is not None


# What the code gives in place of a kind, and the kinds that it stands for.
_KINDS_IN_VARIABLES = {
    "NotFound": {
        "kind": {"Asset", "Built-in asset"},  # assets
        "self.kind": {"color", "gradient"},  # the palettes
        "f'{self.kind} server'": {"Sendspin server", "Snapcast server"},
    },
    "UnknownId": {"self.kind": {"color", "device", "gradient", "playlist", "scene"}},
}


@pytest.mark.parametrize(
    ("error", "sentences"), [("NotFound", _NOT_FOUND), ("UnknownId", _UNKNOWN_ID)]
)
def test_every_kind_in_the_code_has_a_sentence(
    error: str, sentences: dict[str, Sentence]
) -> None:
    kinds: set[str] = set()
    for path, text in sources().items():
        if path == "ledfx/errors.py":
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and last_name(node.func) == error:
                kind = node.args[0]
                if isinstance(kind, ast.Constant):
                    kinds.add(str(kind.value))
                else:
                    kinds |= _KINDS_IN_VARIABLES[error][ast.unparse(kind)]
    assert kinds
    assert not kinds - sentences.keys()


def test_several_missing_lights_have_a_key_too() -> None:
    few = NotFound("Virtual", "a", "b")
    assert few.message == Message(
        "lights_not_found", "Lights not found: {ids}", ids="'a', 'b'"
    )
    many = NotFound("Virtual", *(str(i) for i in range(12)))
    assert many.message is not None
    assert (many.message.key, many.message.values["more"]) == (
        "many_lights_not_found",
        2,
    )
    assert str(many).startswith("Virtuals not found: '0', '1', ")
    assert str(many).endswith(" and 2 more")


def test_an_unknown_id_keeps_its_key_whatever_is_in_it() -> None:
    error = UnknownId("device", "it's\n")
    assert error.message == Message(
        "device_id_unknown", "No device has the id '{id}'", id="it's\n"
    )
    assert str(error) == 'No device has the id "it\'s\\n"'  # v1's, as before


def test_a_bad_value_is_a_value_error_with_a_message():
    error = BadValue(NOT_ACTIVE)
    assert (str(error), error.told, told_in(error)) == (
        '"Sofa" is not active',
        NOT_ACTIVE,
        NOT_ACTIVE,
    )
    assert str(BadValue(NOT_ACTIVE, v1_text="'Sofa' is off")) == "'Sofa' is off"
    assert told_in(ValueError("Something")) == "Something"
    assert pickle.loads(pickle.dumps(error)).told == NOT_ACTIVE


def test_a_trouble_keeps_its_message():
    trouble = trouble_after_failure(None, NOT_ACTIVE)
    assert (trouble.reason, trouble.message) == ('"Sofa" is not active', NOT_ACTIVE)
    assert Trouble("Something", trouble.since).message is None
    assert message_in(None) is None


def test_no_new_sentence_without_a_key():
    new = new_violations(scan(), load_allowlist(ALLOWLIST))
    assert not new, (
        "Give these sentences a key, as docs/developer/messages.md says "
        f"(found, by file): {new}"
    )


def test_a_refused_field_always_has_a_key():
    """It is the type of the error, which clients may go by."""
    assert not [place for place in scan() if place.endswith(":field")]


def test_the_list_gets_shorter_with_each_key():
    stale = stale_entries(scan(), load_allowlist(ALLOWLIST))
    assert not stale, f"Make the list again, see the top of this file: {stale}"


def _all_keyed():
    return [k for path, text in sources().items() for k in keyed_sentences(text, path)]


def test_a_key_has_one_sentence_and_a_sentence_one_key():
    sentences, keys = defaultdict(set), defaultdict(set)
    for keyed in _all_keyed():
        sentences[keyed.key].add(keyed.english)
        keys[keyed.english].add(keyed.key)
    assert not {key: many for key, many in sentences.items() if len(many) > 1}
    assert not {english: many for english, many in keys.items() if len(many) > 1}


def test_a_type_of_our_own_for_pydantic_has_one_sentence():
    """PydanticCustomError("one_of", "…"): its type reaches clients as a key does."""
    sentences = defaultdict(set)
    for text in sources().values():
        for error_type, sentence in custom_errors(text):
            sentences[error_type].add(sentence)
    for borrowed in get_args(ErrorType):
        sentences.pop(borrowed, None)
    assert sentences
    assert not {key: many for key, many in sentences.items() if len(many) > 1}
    assert not sentences.keys() & {keyed.key for keyed in _all_keyed()}


def test_the_values_are_those_in_the_sentence():
    wrong = {}
    for keyed in _all_keyed():
        fields = list(string.Formatter().parse(keyed.english))
        names = {name for _, name, _, _ in fields if name is not None}
        formatted = any(spec or conversion for _, _, spec, conversion in fields)
        if formatted or not all(name.isidentifier() for name in names):
            wrong[keyed.where] = "only {name}, without a format"
        elif keyed.values is not None and keyed.values != names:
            wrong[keyed.where] = f"{sorted(names)} in it, {sorted(keyed.values)} given"
    assert not wrong


def test_a_sentence_says_what_people_say():
    """No word of LedFx's own, such as "draft". The one exception names two fields."""
    wrong = {
        keyed.where: said
        for keyed in _all_keyed()
        if keyed.key != "scene_lights_sent_twice"
        and (said := set(re.findall("[a-z_]+", keyed.english.lower())) & _OUR_WORDS)
    }
    assert not wrong


def test_keys_are_named_by_the_rule():
    taken = set(get_args(ErrorType))
    wrong = {}
    for keyed in _all_keyed():
        words = keyed.key.split("_")
        if not KEY.fullmatch(keyed.key):
            wrong[keyed.where] = "words in lower case with _ between, at least two"
        elif keyed.key in taken:
            wrong[keyed.where] = "pydantic has an error of this name"
        elif said := [NOT_IN_A_KEY[word] for word in words if word in NOT_IN_A_KEY]:
            wrong[keyed.where] = f"people say {said}"
    assert not wrong


ERRORS = """
class LedFxError(Exception):
    def __init__(self, detail: Told, *, loc=()): ...
class Conflict(LedFxError): ...
class Named(Conflict):
    def __init__(self, name): super().__init__(f"{name} is taken")
"""


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('raise Conflict("No")', {"refusal": 1}),
        ('raise Conflict(f"No {x}", loc=("a",))', {"field": 1}),
        ('raise Conflict(detail="No")', {"refusal": 1}),
        ('raise Conflict("No" if x else other)', {"refusal": 1}),
        ("raise Conflict(str(err))", {"refusal": 1}),
        ("raise Conflict(err.detail)", {"refusal": 1}),
        ('def f():\n    text = "No"\n    raise Conflict(text)', {"refusal": 1}),
        ("def f(text: str):\n    raise Conflict(text)", {"refusal": 1}),
        ('NO = "No"\ndef f():\n    raise Conflict(NO)', {"refusal": 1}),
        ('raise Conflict(Message("not_so", "No"))', {}),
        ("raise Conflict(err.told)", {}),
        ('raise Named("Sofa")', {}),
        ('raise ValueError("No")', {}),
        # a function that checks a field
        (
            'def even(x):\n    raise ValueError(f"{x}")\nEven = AfterValidator(even)',
            {"field": 1},
        ),
        (
            '@field_validator("a")\ndef even(cls, x):\n    raise ValueError("No")',
            {"field": 1},
        ),
        (
            "def even(x):\n    raise BadValue(ODD)\nEven = AfterValidator(even)",
            {},
        ),
        # what a function takes or returns by its annotation
        ('def lost(told: Told): ...\nlost("No")', {"reason": 1}),
        ('def lost(a, *, told: Told | None): ...\nlost("a", told="No")', {"reason": 1}),
        ('class A:\n    def lost(self, told: Told): ...\na.lost("No")', {"reason": 1}),
        ('def why() -> Told:\n    return "No"', {"reason": 1}),
        ('def why() -> tuple[int, Told]:\n    return 1, "No"', {"reason": 1}),
        ('def why() -> tuple[str, Told]:\n    return "a", told', {}),
        ('def why() -> str:\n    return "No"', {}),
        ('@dataclass\nclass A:\n    b: int\n    c: Told\nA(1, "No")', {"reason": 1}),
        # what a name or an attribute holds
        ('def f():\n    why: Told = "No"\n    raise Conflict(why)', {"reason": 1}),
        (
            'def f():\n    why: dict[str, Told] = {}\n    why["a"] = "No"',
            {"reason": 1},
        ),
        (
            (
                "class A:\n    def f(self):\n        self.why: Told | None = None\n"
                '    def g(self):\n        self.why = "No"'
            ),
            {"reason": 1},
        ),
    ],
)
def test_what_counts_as_a_plain_sentence(source: str, expected: dict[str, int]) -> None:
    found = plain_sentences(ERRORS + source)
    found["refusal"] -= 1  # Named's own
    assert +found == expected


def test_a_key_is_written_out():
    ours = "from ledfx.messages import Message\n"
    with pytest.raises(ValueError, match="write out the key"):
        list(keyed_sentences(ours + 'Message(key, "No")'))
    with pytest.raises(ValueError, match="without"):
        list(keyed_sentences(ours + 'Message("not_so", "No {a}", **values)'))
    another = "from elsewhere import Message\nMessage(topic, 1)"
    assert not list(keyed_sentences(another))
    [keyed] = keyed_sentences(another + '\nmessages.Message("not_so", "No")')
    assert keyed.key == "not_so"


if __name__ == "__main__":
    print("# Sentences for people without a key, by file. See test_messages.py.")
    print("\n".join(f"{key}:{count}" for key, count in sorted(scan().items())))
