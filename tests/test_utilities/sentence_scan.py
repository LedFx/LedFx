"""Finds the sentences for people in LedFx's source: those with a key
(ledfx.messages), and the plain ones that clients can only show in English.

A plain sentence counts where it goes in: as an argument for a parameter that is
annotated with Told, or for a field or a variable that is, and as the result of a
function that returns Told. So a new function that takes a sentence is found by
its annotation, and nothing has to be listed here."""

import ast
import functools
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from typing_extensions import override

from tests.test_utilities.boundary_scan import (
    ROOT,
    SRC_DIR,
    V2_PREFIX,
    last_name,
    python_files,
)

# What a refusal is made with, for the rule's name.
ERROR_BASES = frozenset({"LedFxError", "ProblemError"})
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_VALIDATORS = frozenset(
    {
        "AfterValidator",
        "BeforeValidator",
        "PlainValidator",
        "WrapValidator",
        "field_validator",
        "model_validator",
    }
)
Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Keyed:
    """A sentence with its key, as it stands in the code."""

    key: str
    english: str
    values: frozenset[str] | None  # None for a Sentence: its calls give them
    where: str


@dataclass
class _Takes:
    """Where a function, or a class when it is made, takes sentences."""

    positions: set[int] = field(default_factory=set)
    keywords: set[str] = field(default_factory=set)


def is_told(annotation: ast.expr | None) -> bool:
    return annotation is not None and any(
        isinstance(node, ast.Name) and node.id == "Told"
        for node in ast.walk(annotation)
    )


def _taken_by(function: Function, *, is_method: bool) -> _Takes:
    arguments = function.args
    names = [*arguments.posonlyargs, *arguments.args]
    is_static = any(last_name(d) == "staticmethod" for d in function.decorator_list)
    if is_method and not is_static:
        names = names[1:]
    takes = _Takes({i for i, a in enumerate(names) if is_told(a.annotation)})
    takes.keywords = {
        a.arg for a in [*names, *arguments.kwonlyargs] if is_told(a.annotation)
    }
    return takes


def _taken_by_fields(cls: ast.ClassDef) -> _Takes:
    """For a dataclass: its fields in order."""
    fields = [node for node in cls.body if isinstance(node, ast.AnnAssign)]
    return _Takes(
        {i for i, f in enumerate(fields) if is_told(f.annotation)},
        {
            f.target.id
            for f in fields
            if is_told(f.annotation) and isinstance(f.target, ast.Name)
        },
    )


class Index:
    """The functions and classes of these files that take a sentence."""

    def __init__(self, trees: Mapping[str, ast.Module]) -> None:
        self._functions: dict[str, _Takes] = {}
        self._classes: dict[str, _Takes] = {}
        self._bases: dict[str, list[str]] = {}
        # The functions that check a field: what they refuse needs a key.
        self.validators: set[str] = set()
        for tree in trees.values():
            self._note_validators(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    self._add_class(node)
            methods = {
                id(function)
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef)
                for function in node.body
            }
            for node in ast.walk(tree):
                if isinstance(node, _FUNCTIONS) and node.name != "__init__":
                    takes = _taken_by(node, is_method=id(node) in methods)
                    if takes.keywords:
                        known = self._functions.setdefault(node.name, _Takes())
                        known.positions |= takes.positions
                        known.keywords |= takes.keywords

    def _add_class(self, cls: ast.ClassDef) -> None:
        self._bases[cls.name] = [
            name for base in cls.bases if (name := last_name(base)) is not None
        ]
        for node in cls.body:
            if isinstance(node, _FUNCTIONS) and node.name == "__init__":
                self._classes[cls.name] = _taken_by(node, is_method=True)
                return
        if any("dataclass" in ast.dump(d) for d in cls.decorator_list):
            self._classes[cls.name] = _taken_by_fields(cls)

    def _line(self, name: str) -> Iterator[str]:
        """The class name and all it inherits from, each once: a class can have
        the name of its own base in another file."""
        seen: set[str] = set()
        waiting = [name]
        while waiting:
            one = waiting.pop(0)
            if one not in seen:
                seen.add(one)
                yield one
                waiting += self._bases.get(one, [])

    def of_class(self, name: str) -> _Takes | None:
        """What making one takes: by its own __init__, or the nearest base's."""
        return next(
            (self._classes[c] for c in self._line(name) if c in self._classes), None
        )

    def above(self, name: str) -> _Takes | None:
        """What super().__init__ takes in the class name."""
        return next(
            (
                self._classes[c]
                for c in self._line(name)
                if c != name and c in self._classes
            ),
            None,
        )

    def of_function(self, name: str) -> _Takes | None:
        return self._functions.get(name)

    def _note_validators(self, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and last_name(node.func) in _VALIDATORS:
                self.validators |= {
                    name for argument in node.args if (name := last_name(argument))
                }
            elif isinstance(node, _FUNCTIONS) and any(
                isinstance(d, ast.Call) and last_name(d.func) in _VALIDATORS
                for d in node.decorator_list
            ):
                self.validators.add(node.name)

    def is_error(self, name: str) -> bool:
        return not ERROR_BASES.isdisjoint(self._line(name))


class _Scope:
    """A function (or the module) and what its names were given."""

    def __init__(self, node: ast.AST, outer: "_Scope | None", cls: str | None) -> None:
        self.node = node
        self.outer = outer
        self.cls = cls
        self.values: dict[str, list[ast.expr]] = {}
        self.told: set[str] = set()
        self.strings: set[str] = set()  # parameters that are a plain str
        if isinstance(node, _FUNCTIONS):
            arguments = node.args
            for a in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
                self.values[a.arg] = []
                if isinstance(a.annotation, ast.Name) and a.annotation.id == "str":
                    self.strings.add(a.arg)

    def is_plain_name(self, name: str) -> bool:
        if name in self.values:
            return name in self.strings or any(
                is_plain(value, self) for value in self.values[name]
            )
        return self.outer is not None and self.outer.is_plain_name(name)


def is_plain(node: ast.expr | None, scope: _Scope) -> bool:
    """Whether node is English without a key."""
    match node:
        case ast.Constant(value=str()) | ast.JoinedStr():
            return True
        case ast.BinOp(left=left, right=right):
            return is_plain(left, scope) or is_plain(right, scope)
        case ast.IfExp(body=body, orelse=orelse):
            return is_plain(body, scope) or is_plain(orelse, scope)
        case ast.BoolOp(values=values):
            return any(is_plain(value, scope) for value in values)
        case ast.Call(func=ast.Name(id="str")):
            return True
        case ast.Call(func=ast.Attribute(attr="join" | "format")):
            return True
        case ast.Attribute(attr="detail"):
            return True
        case ast.Name(id=name):
            return scope.is_plain_name(name)
    return False


class _Finder(ast.NodeVisitor):
    def __init__(self, index: Index, tree: ast.Module) -> None:
        self._index = index
        self._told_attributes = {
            name
            for node in ast.walk(tree)
            if isinstance(node, ast.AnnAssign)
            and is_told(node.annotation)
            and isinstance(node.target, ast.Attribute)
            and (name := last_name(node.target)) is not None
        }
        self._scope = _Scope(tree, None, None)
        self._note_names(tree)
        self.found = Counter[str]()

    def _note_names(self, scope_node: ast.AST) -> None:
        """What the names of the current scope were given."""
        waiting = list(ast.iter_child_nodes(scope_node))
        while waiting:
            node = waiting.pop()
            if isinstance(node, (*_FUNCTIONS, ast.ClassDef, ast.Lambda)):
                continue
            waiting += ast.iter_child_nodes(node)
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if is_told(node.annotation):
                    # Counted where it is assigned, not where it is used.
                    self._scope.told.add(node.target.id)
                    self._scope.values[node.target.id] = []
                elif node.value is not None:
                    self._scope.values.setdefault(node.target.id, []).append(node.value)
        waiting = list(ast.iter_child_nodes(scope_node))
        while waiting:
            node = waiting.pop()
            if isinstance(node, (*_FUNCTIONS, ast.ClassDef, ast.Lambda)):
                continue
            waiting += ast.iter_child_nodes(node)
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Name)
                        and target.id not in self._scope.told
                    ):
                        self._scope.values.setdefault(target.id, []).append(node.value)

    def _count(self, value: ast.expr | None, rule: str) -> None:
        if is_plain(value, self._scope):
            self.found[rule] += 1

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        outer = self._scope
        self._scope = _Scope(node, outer, node.name)
        self.generic_visit(node)
        self._scope = outer

    def _visit_function(self, node: Function) -> None:
        outer = self._scope
        self._scope = _Scope(node, outer, outer.cls)
        self._note_names(node)
        self.generic_visit(node)
        self._scope = outer

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    @override
    def visit_Return(self, node: ast.Return) -> None:
        function = self._scope.node
        returns = function.returns if isinstance(function, _FUNCTIONS) else None
        if is_told(returns) and node.value is not None:
            if isinstance(node.value, ast.Tuple) and isinstance(returns, ast.Subscript):
                kinds = returns.slice
                if isinstance(kinds, ast.Tuple):
                    for kind, value in zip(kinds.elts, node.value.elts, strict=False):
                        if is_told(kind):
                            self._count(value, "reason")
            else:
                self._count(node.value, "reason")
        self.generic_visit(node)

    @override
    def visit_Raise(self, node: ast.Raise) -> None:
        match self._scope.node, node.exc:
            case (
                ast.FunctionDef(name=name),
                ast.Call(func=ast.Name(id="ValueError"), args=[text, *_]),
            ) if name in self._index.validators:
                self._count(text, "field")
        self.generic_visit(node)

    def _is_told_target(self, target: ast.expr) -> bool:
        if isinstance(target, ast.Subscript):
            target = target.value
        if isinstance(target, ast.Name):
            return target.id in self._scope.told
        return isinstance(target, ast.Attribute) and (
            target.attr in self._told_attributes
        )

    @override
    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                for one, value in zip(target.elts, node.value.elts, strict=False):
                    if self._is_told_target(one):
                        self._count(value, "reason")
            elif self._is_told_target(target):
                self._count(node.value, "reason")
        self.generic_visit(node)

    @override
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if is_told(node.annotation):
            self._count(node.value, "reason")
        self.generic_visit(node)

    @override
    def visit_Call(self, node: ast.Call) -> None:
        takes, rule = self._taken_by_call(node)
        if takes is not None:
            for i, argument in enumerate(node.args):
                if i in takes.positions:
                    self._count(argument, rule)
            for keyword in node.keywords:
                if keyword.arg in takes.keywords:
                    self._count(keyword.value, rule)
        self.generic_visit(node)

    def _taken_by_call(self, node: ast.Call) -> tuple[_Takes | None, str]:
        match node.func:
            case ast.Attribute(
                value=ast.Call(func=ast.Name(id="super")), attr="__init__"
            ) if self._scope.cls is not None:
                name = self._scope.cls
                takes = self._index.above(name)
            case func:
                name = last_name(func) or ""
                takes = self._index.of_class(name) or self._index.of_function(name)
        if not self._index.is_error(name):
            return takes, "reason"
        # At a field, the key is the error's type, which must never change.
        at_a_field = name == "RefusedConfig" or any(
            keyword.arg == "loc" for keyword in node.keywords
        )
        return takes, "field" if at_a_field else "refusal"


def plain_sentences(source: str, index: Index | None = None) -> Counter[str]:
    """How many plain sentences source has: refusals of a field and others, and
    other reasons."""
    tree = ast.parse(source)
    finder = _Finder(index or Index({"": tree}), tree)
    finder.visit(tree)
    return finder.found


def _is_scanned(path: str) -> bool:
    """v1 answers in English only."""
    return not path.startswith("ledfx/api/") or path.startswith(V2_PREFIX)


@functools.cache  # the tree does not change during a run
def sources() -> dict[str, str]:
    return {
        path: file.read_text("utf-8")
        for file in python_files(SRC_DIR)
        if _is_scanned(path := file.relative_to(ROOT).as_posix())
    }


@functools.cache
def scan() -> dict[str, int]:
    """``path:rule`` -> how many plain sentences, for all of ledfx/."""
    trees = {path: ast.parse(source) for path, source in sources().items()}
    index = Index(trees)
    return {
        f"{path}:{rule}": count
        for path, source in sources().items()
        for rule, count in sorted(plain_sentences(source, index).items())
    }


def custom_errors(source: str) -> Iterator[tuple[str, str]]:
    """The type and the sentence of every PydanticCustomError(...) and
    ProblemDetailError(...) that has both written out."""
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        match last_name(node.func), node.args:
            case "PydanticCustomError", [error_type, sentence, *_]:
                pass
            case "ProblemDetailError", _:
                named = {keyword.arg: keyword.value for keyword in node.keywords}
                error_type, sentence = named.get("type"), named.get("msg")
            case _:
                continue
        if isinstance(error_type, ast.Constant) and isinstance(sentence, ast.Constant):
            yield str(error_type.value), str(sentence.value)


def _makes_a_sentence(maker: ast.expr, imported: set[str]) -> bool:
    """Whether it is Message or Sentence: by its name, or as messages.Message
    where another class has that name."""
    match maker:
        case ast.Name(id="Message" | "Sentence" as name):
            return name in imported
        case ast.Attribute(value=ast.Name(id="messages"), attr="Message" | "Sentence"):
            return True
    return False


def keyed_sentences(source: str, path: str = "") -> Iterator[Keyed]:
    """Every Message(...) and Sentence(...) in source. Raises ValueError for one
    whose key or English is not written out."""
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "ledfx.messages"
        for alias in node.names
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _makes_a_sentence(node.func, imported):
            continue
        where = f"{path}:{node.lineno}"
        match node.args:
            case [
                ast.Constant(value=str() as key),
                ast.Constant(value=str() as english),
            ]:
                pass
            case _:
                raise ValueError(f"{where}: write out the key and the English")
        names = [keyword.arg for keyword in node.keywords]
        if None in names:
            raise ValueError(f"{where}: write out the values, without **")
        values = frozenset(name for name in names if name is not None)
        is_sentence = last_name(node.func) == "Sentence"
        yield Keyed(key, english, None if is_sentence else values, where)
