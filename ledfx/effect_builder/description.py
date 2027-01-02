"""The description of a built effect: a JSON document of nodes that name their
inputs.

read_description checks one and finds everything wrong with it at once. The
document itself is kept as it was sent, so that a client gets back exactly what
it wrote.
"""

import copy
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Literal, Self, TypeVar

from pydantic import BaseModel, Field, ValidationError

from ledfx.configuration.plugin import PluginConfig
from ledfx.effect_builder.node_types import (
    NODE_TYPES,
    EffectParams,
    Inputs,
    NodeId,
    NodeType,
    Params,
    SentEffect,
)
from ledfx.effect_builder.parameters import CLOSED, ByFormula, Follow
from ledfx.errors import Invalid, field_error, unknown_type
from ledfx.messages import Message, MessageValue
from ledfx.palette import palette_ids_in

VERSION = 1
MAX_NODES = 64
MAX_DIALS = 24
MAX_PROBLEMS = 100
MAX_PICTURES = 4
_MAX_NAME = 64

# Settings that every effect has, so no dial can be called that.
COMMON_SETTINGS = frozenset(
    {
        "advanced",
        "background_brightness",
        "background_color",
        "blur",
        "brightness",
        "diag",
        "flip",
        "mirror",
    }
)

Loc = tuple[str | int, ...]
Document = Mapping[str, object]
Model = TypeVar("Model", bound=BaseModel)
# The settings of an effect of LedFx for a layer, checked, by its type and what was sent.
# Raises Invalid for a type that can't be a layer, and ValidationError for a setting.
SettingsOf = Callable[[str, Mapping[str, object]], PluginConfig]
# The settings that forms don't offer of an effect of LedFx, by its type.
HiddenOf = Callable[[str], Collection[str]]


@dataclass(frozen=True)
class Problem:
    """What is wrong, and where in the document."""

    loc: Loc
    message: str
    # The key of the sentence, or pydantic's name for the error.
    kind: str
    params: Mapping[str, MessageValue] = field(default_factory=dict)

    @classmethod
    def of(cls, loc: Loc, told: Message) -> Self:
        return cls(loc, str(told), told.key, told.values)


class DescriptionRefused(ValueError):
    """A description that can't be used, with everything found wrong with it."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        self.problems = tuple(problems[:MAX_PROBLEMS])
        super().__init__(
            "; ".join(
                f"{'.'.join(map(str, problem.loc))}: {problem.message}"
                for problem in self.problems
            )
        )


@dataclass(frozen=True)
class WholeEffect:
    """An effect of LedFx that a node shows, with every setting."""

    type: str
    settings: PluginConfig


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    params: Params
    # The ids of the nodes it uses, by the name of the input.
    inputs: Mapping[str, str]
    # Of a node that shows one.
    effect: WholeEffect | None = None


class Dial(BaseModel):
    """A setting of one node that the saved effect shows as its own setting."""

    model_config = CLOSED

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
    node: NodeId
    param: Annotated[str, Field(max_length=64)]
    setting: Annotated[str, Field(max_length=64)] | None = Field(
        None,
        description="Of a node that shows an effect of LedFx, whose param is "
        "effect: which setting of that effect",
    )
    # Of a setting that follows: which end of it.
    part: Literal["from", "to"] | None = None
    label: Annotated[str, Field(max_length=_MAX_NAME)] | None = None


@dataclass(frozen=True)
class Description:
    """A description that has been checked."""

    # As it was sent.
    document: Document
    nodes: tuple[Node, ...]
    # What the output needs, each node after its inputs.
    drawn_nodes: tuple[Node, ...]
    # The node whose image is the effect. None: the light is dark.
    output: str | None
    dials: tuple[Dial, ...]

    @property
    def whole_effects(self) -> dict[str, WholeEffect]:
        """The effects of LedFx that it draws, by their nodes."""
        return {node.id: node.effect for node in self.drawn_nodes if node.effect}

    @property
    def nodes_in_sight(self) -> set[str]:
        """Those whose colors somebody sees: not one that is only a mask."""
        inputs = {node.id: node.inputs for node in self.drawn_nodes}
        seen: set[str] = set()
        todo = [self.output] if self.output is not None else list[str]()
        while todo:
            node_id = todo.pop()
            if node_id not in seen:
                seen.add(node_id)
                todo += [
                    used for name, used in inputs[node_id].items() if name != "mask"
                ]
        return seen

    def node_of_dial(self, dial_id: str) -> Node | None:
        """None: it has no such dial."""
        nodes = {node.id: node for node in self.nodes}
        return next((nodes[d.node] for d in self.dials if d.id == dial_id), None)


class _Whole(BaseModel):
    """The document, its nodes and dials not looked into."""

    model_config = CLOSED

    version: Annotated[int, Field(ge=1)]
    nodes: Annotated[list[object], Field(max_length=MAX_NODES)]
    output: NodeId | None
    dials: Annotated[list[object], Field(max_length=MAX_DIALS)] = []


class _AnyNode(BaseModel):
    """A node, its settings and inputs not looked into."""

    model_config = CLOSED

    id: NodeId
    type: str
    name: Annotated[str, Field(max_length=_MAX_NAME)] | None = None
    params: dict[str, object] = {}
    inputs: dict[str, object] = {}


def _problems_of(error: ValidationError, at: Loc) -> Iterator[Problem]:
    for found in error.errors(include_url=False, include_input=False):
        said = field_error(found)
        yield Problem((*at, *found["loc"]), str(said.told), said.type, said.params)


class _Reader:
    """Reads one document. Each step notes the problems it finds and goes on
    with what is left, so that all are found at once."""

    def __init__(
        self,
        document: Document,
        settings_of: SettingsOf,
        context: Mapping[str, object] | None,
        hidden_of: HiddenOf | None,
    ) -> None:
        self._document = document
        self._settings_of = settings_of
        self._hidden_of = hidden_of
        self._context = context
        self._problems: list[Problem] = []
        # Every id in the document, also of a node with problems.
        self._places: dict[str, int] = {}
        self._nodes: dict[str, Node] = {}
        # Each node's inputs, also of one whose settings have problems.
        self._inputs: dict[str, Mapping[str, str]] = {}
        self._picture_count = 0

    def read(self) -> Description:
        version = self._document.get("version")
        if isinstance(version, int) and version > VERSION:
            message = Message(
                "effect_too_new", "This effect was made with a newer LedFx"
            )
            raise DescriptionRefused([Problem.of(("version",), message)])
        whole = self._checked(_Whole, self._document, ())
        if whole is None:
            raise DescriptionRefused(self._problems)
        for index, node in enumerate(whole.nodes):
            self._read_node(node, index)
        self._check_inputs_exist()
        self._check_circles()
        if whole.output is not None and whole.output not in self._places:
            self._no_node(("output",), whole.output)
        dials = self._read_dials(whole.dials)
        if self._problems:
            raise DescriptionRefused(self._problems)
        drawn = self._in_drawing_order(whole.output)
        nodes = tuple(self._nodes.values())
        return Description(self._document, nodes, drawn, whole.output, dials)

    # ---- the nodes

    def _read_node(self, value: object, index: int) -> None:
        at: Loc = ("nodes", index)
        node = self._checked(_AnyNode, value, at)
        if node is None:
            self._remember_id_of(value, index)
            return
        if node.id in self._places:
            first = self._places[node.id]
            message = Message(
                "node_id_taken",
                "Node {number} has this id too (counted from 0)",
                number=first,
            )
            self._note((*at, "id"), message)
        self._places.setdefault(node.id, index)
        node_type = NODE_TYPES.get(node.type)
        if node_type is None:
            message = Message(
                "node_type_unknown",
                "There is no node type '{type}'",
                type=node.type[:32],
            )
            self._note((*at, "type"), message)
            return
        if node.type == "picture":
            self._picture_count += 1
            if self._picture_count > MAX_PICTURES:
                message = Message(
                    "too_many_pictures",
                    "An effect can have {most} pictures at most",
                    most=MAX_PICTURES,
                )
                self._note((*at, "type"), message)
        self._read_parts(node, node_type, at)

    def _remember_id_of(self, value: object, index: int) -> None:
        """A node that can't be read still has its id, so that naming it is no
        second problem."""
        node_id = value.get("id") if isinstance(value, Mapping) else None
        if isinstance(node_id, str):
            self._places.setdefault(node_id, index)

    def _read_parts(self, node: _AnyNode, node_type: NodeType, at: Loc) -> None:
        params = self._checked(node_type.params, node.params, (*at, "params"))
        inputs = self._checked(node_type.inputs, node.inputs, (*at, "inputs"))
        if inputs is None:
            return
        used = _input_ids(inputs)
        self._inputs.setdefault(node.id, used)
        if params is not None:
            effect = self._whole_effect(params, (*at, "params", "effect"))
            self._nodes.setdefault(
                node.id, Node(node.id, node.type, params, used, effect)
            )

    def _whole_effect(self, params: Params, at: Loc) -> WholeEffect | None:
        if not isinstance(params, EffectParams) or params.effect is None:
            return None
        sent = params.effect
        try:
            return WholeEffect(sent.type, self._settings_of(sent.type, sent.config))
        except Invalid as error:
            assert error.message is not None
            self._note((*at, "type"), error.message)
        except ValidationError as error:
            self._problems += _problems_of(error, (*at, "config"))
        return None

    # ---- between the nodes

    def _check_inputs_exist(self) -> None:
        for node_id, inputs in self._inputs.items():
            for name, used in inputs.items():
                if used not in self._places:
                    self._no_node(self._at_input(node_id, name), used)

    def _check_circles(self) -> None:
        """Note each input that leads back to its own node."""
        finished: set[str] = set()

        def visit(node_id: str, path: frozenset[str]) -> None:
            for name, used in self._inputs[node_id].items():
                if used in path:
                    message = Message(
                        "node_needs_itself",
                        "Node '{node}' would need its own image here",
                        node=used,
                    )
                    self._note(self._at_input(node_id, name), message)
                elif used in self._inputs and used not in finished:
                    visit(used, path | {used})
            finished.add(node_id)

        for node_id in self._inputs:
            if node_id not in finished:
                visit(node_id, frozenset({node_id}))

    def _in_drawing_order(self, output: str | None) -> tuple[Node, ...]:
        order: dict[str, Node] = {}

        def add(node_id: str) -> None:
            if node_id in order:
                return
            node = self._nodes[node_id]
            for used in node.inputs.values():
                add(used)
            order[node_id] = node

        if output is not None:
            add(output)
        return tuple(order.values())

    # ---- the dials

    def _read_dials(self, values: Sequence[object]) -> tuple[Dial, ...]:
        dials: dict[str, Dial] = {}
        # The dial of each setting that has one.
        opened: dict[tuple[str, str, str | None, str | None], str] = {}
        for index, value in enumerate(values):
            at: Loc = ("dials", index)
            dial = self._checked(Dial, value, at)
            if dial is None:
                continue
            if dial.id in COMMON_SETTINGS:
                message = Message(
                    "dial_id_is_a_setting",
                    "Every effect has a setting '{id}' already",
                    id=dial.id,
                )
                self._note((*at, "id"), message)
            elif hasattr(PluginConfig, dial.id):  # a method, say: model_dump
                message = Message(
                    "dial_id_reserved",
                    "LedFx uses the name '{id}' itself: choose another",
                    id=dial.id,
                )
                self._note((*at, "id"), message)
            elif dial.id in dials:
                message = Message("dial_id_taken", "Another dial has this id")
                self._note((*at, "id"), message)
            dials.setdefault(dial.id, dial)
            self._check_target(dial, at)
            setting = (dial.node, dial.param, dial.setting, dial.part)
            if setting in opened:
                message = Message(
                    "setting_has_a_dial",
                    "Dial '{dial}' is for this setting already",
                    dial=opened[setting],
                )
                self._note((*at, "param"), message)
            opened.setdefault(setting, dial.id)
        return tuple(dials.values())

    def _check_target(self, dial: Dial, at: Loc) -> None:
        if dial.node not in self._places:
            self._no_node((*at, "node"), dial.node)
        node = self._nodes.get(dial.node)
        if node is None:  # it has problems of its own
            return
        if dial.param not in type(node.params).model_fields:
            message = Message(
                "node_setting_unknown",
                "Node '{node}' has no setting '{setting}'",
                node=node.id,
                setting=dial.param[:32],
            )
            self._note((*at, "param"), message)
            return
        if dial.setting is not None:
            self._check_setting_of_effect(node, dial.setting, at)
        value: object = getattr(node.params, dial.param)
        if isinstance(node.params, EffectParams) and dial.setting is None:
            message = Message(
                "whole_effect_not_a_dial", "The effect of a layer can't be a dial"
            )
            self._note((*at, "param"), message)
        elif isinstance(value, ByFormula):
            message = Message(
                "formula_not_a_dial", "A setting with a formula can't be a dial"
            )
            self._note((*at, "param"), message)
        elif isinstance(value, Follow) and dial.part is None:
            message = Message(
                "dial_part_missing", "This setting follows the sound: choose from or to"
            )
            self._note((*at, "part"), message)
        elif not isinstance(value, Follow) and dial.part is not None:
            message = Message(
                "dial_part_not_here",
                "Only a setting that follows the sound has from and to",
            )
            self._note((*at, "part"), message)

    def _check_setting_of_effect(self, node: Node, setting: str, at: Loc) -> None:
        if isinstance(node.params, EffectParams) and node.params.effect is not None:
            if node.effect is None:  # it has problems of its own
                return
            if setting in type(node.effect.settings).model_fields:
                if self._hidden_of and setting in self._hidden_of(node.effect.type):
                    message = Message(
                        "effect_setting_hidden",
                        "The setting '{setting}' of this effect can't be a dial",
                        setting=setting,
                    )
                    self._note((*at, "setting"), message)
                return
        message = Message(
            "node_setting_unknown",
            "Node '{node}' has no setting '{setting}'",
            node=node.id,
            setting=setting[:32],
        )
        self._note((*at, "setting"), message)

    # ---- problems

    def _checked(self, model: type[Model], value: object, at: Loc) -> Model | None:
        try:
            return model.model_validate(value, context=self._context)
        except ValidationError as error:
            self._problems += _problems_of(error, at)
            return None

    def _at_input(self, node_id: str, name: str) -> Loc:
        return ("nodes", self._places[node_id], "inputs", name)

    def _no_node(self, loc: Loc, node_id: str) -> None:
        self._note(
            loc, Message("node_unknown", "There is no node '{node}'", node=node_id)
        )

    def _note(self, loc: Loc, told: Message) -> None:
        self._problems.append(Problem.of(loc, told))


def _input_ids(inputs: Inputs) -> dict[str, str]:
    ids = {name: getattr(inputs, name) for name in type(inputs).model_fields}
    return {name: used for name, used in ids.items() if used is not None}


def no_whole_effects(type_id: str, settings: Mapping[str, object]) -> PluginConfig:
    """A SettingsOf for who has no effects at hand: none can be a layer."""
    raise Invalid(unknown_type("effect", type_id))


def read_description(
    document: Document,
    settings_of: SettingsOf = no_whole_effects,
    context: Mapping[str, object] | None = None,
    hidden_of: HiddenOf | None = None,
) -> Description:
    """Check a document. Raises DescriptionRefused with every problem found, at
    most MAX_PROBLEMS.

    settings_of checks the effects of LedFx in it: EffectRegistry.settings_of_layer, or
    something stricter. context is that of a pydantic validation: with RUNTIME_CONTEXT
    (ledfx.configuration.fields) the id of a saved color or gradient must be one that
    exists. hidden_of refuses a dial of a setting that forms don't offer."""
    return _Reader(document, settings_of, context, hidden_of).read()


def hidden_dials(description: Description, hidden_of: HiddenOf) -> list[Dial]:
    """Those of a setting that forms don't offer."""
    effects = {node.id: node.effect for node in description.nodes}
    return [
        dial
        for dial in description.dials
        if (effect := effects[dial.node]) is not None
        and dial.setting in hidden_of(effect.type)
    ]


def without_dials(
    description: Description, left_out: Collection[Dial], settings_of: SettingsOf
) -> Description:
    sent = _Whole.model_validate(description.document).dials
    dials = [
        value
        for value, dial in zip(sent, description.dials, strict=True)
        if dial not in left_out
    ]
    return read_description({**description.document, "dials": dials}, settings_of)


def _palette_ids_of(node: Node) -> Iterator[str]:
    yield from palette_ids_in(node.params).values()
    if node.effect is not None:
        yield from palette_ids_in(node.effect.settings).values()


def palette_ids(description: Description) -> set[str]:
    """The saved colors and gradients that a description uses."""
    nodes = description.drawn_nodes
    return {entry_id for node in nodes for entry_id in _palette_ids_of(node)}


def has_palette_id(description: Description, palette_id: str) -> bool:
    """Whether any node, drawn or not, has this saved color or gradient."""
    return any(palette_id in _palette_ids_of(node) for node in description.nodes)


def with_palette_id_replaced(
    description: Description, palette_id: str, value: str, settings_of: SettingsOf
) -> Description:
    """The description with value in each setting that has this saved color or
    gradient."""
    read = {node.id: node for node in description.nodes}
    nodes: list[object] = []
    for sent in _Whole.model_validate(description.document).nodes:
        node = _AnyNode.model_validate(copy.deepcopy(sent))
        for name, used in palette_ids_in(read[node.id].params).items():
            if used == palette_id:
                node.params[name] = value
        if (effect := read[node.id].effect) is not None:
            shown = SentEffect.model_validate(node.params["effect"])
            for name, used in palette_ids_in(effect.settings).items():
                if used == palette_id:
                    shown.config[name] = value
            node.params["effect"] = shown.model_dump()
        nodes.append(node.model_dump(exclude_unset=True))
    return read_description({**description.document, "nodes": nodes}, settings_of)
