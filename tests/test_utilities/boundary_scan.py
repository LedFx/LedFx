"""The shared base of the boundary ratchets: test_config_boundary,
test_effect_boundary, test_plugin_host_boundary and test_device_core_boundary.

A ratchet walks the AST of LedFx's source and counts rule violations per
file as ``path:rule`` -> count. The allowlist file of a ratchet that has
violations left holds today's counts and may only shrink: new_violations finds
counts above it, stale_entries entries above the count. What the ratchets use
lives here:

- paths: ROOT, SRC_DIR and V2_PREFIX;
- scanning: python_files lists the files, count_violations counts them;
- allowlists: load_allowlist, new_violations, stale_entries;
- recognising the core: is_core, reached_from_core, getattr_const, and
  writes through its config (through_core_config, config_writes);
- recognising a virtual: is_virtual, last_name;
- writes through any chain (writes_in_scope, writes_through, MUTATORS),
  and is_private.

Aliases count from module level down. A nested scope sees the aliases of
the scopes around it except for names it binds itself. A class body's
bindings do not reach its methods. Within a scope the order of bindings
does not matter.

Adding a ratchet takes a test module with:

1. ``violations(source) -> Counter[str]``: an AST walk counting each
   rule, built from the recognisers here;
2. ``violations_in_file(path, source)``: that count for the files the
   rules cover, and nothing for the rest (owners, other directories);
3. ``scan()``, cached with functools.cache:
   ``count_violations(python_files(SRC_DIR), violations_in_file)``;
4. the tests: the rules on sample sources, and ``scan() == {}``. While
   there are violations left, an allowlist in place of that,
   tests/<name>_allowlist.txt, which a ``__main__`` block prints from
   scan(), and the tests for no new violations and no stale entries.
"""

import ast
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = ROOT / "ledfx"
V2_PREFIX = "ledfx/api/v2/"
CORE_NAMES = frozenset({"ledfx", "_ledfx", "core", "_core"})
MUTATORS = frozenset(
    {
        "append",
        "extend",
        "insert",
        "pop",
        "remove",
        "clear",
        "update",
        "setdefault",
        "__setitem__",
        "__delitem__",
        "sort",
        "popitem",
        "add",
        "discard",
        "reverse",
    }
)


def python_files(directory: Path) -> list[Path]:
    """Every Python file under directory, in path order."""
    return sorted(directory.rglob("*.py"))


def count_violations(
    files: Iterable[Path], violations_in_file: Callable[[str, str], Mapping[str, int]]
) -> dict[str, int]:
    """``path:rule`` -> count over files, each path relative to ROOT.
    violations_in_file(path, source) counts one file's violations by rule."""
    counts: dict[str, int] = {}
    for file in files:
        path = file.relative_to(ROOT).as_posix()
        found = violations_in_file(path, file.read_text("utf-8"))
        for rule, count in sorted(found.items()):
            counts[f"{path}:{rule}"] = count
    return counts


def load_allowlist(path: Path) -> dict[str, int]:
    """``path:rule`` -> count from a ratchet's allowlist file; a ``#`` starts
    a comment."""
    out: dict[str, int] = {}
    for line in path.read_text("utf-8").splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            key, count = entry.rsplit(":", 1)
            out[key] = int(count)
    return out


def new_violations(current: dict[str, int], allowed: dict[str, int]) -> dict[str, int]:
    """The ``path:rule`` counts in current above what the allowlist allows."""
    return {key: count for key, count in current.items() if count > allowed.get(key, 0)}


def stale_entries(current: dict[str, int], allowed: dict[str, int]) -> dict[str, int]:
    """The allowlist entries above the count in current: violations were
    removed, and the allowlist must shrink with them."""
    return {key: count for key, count in allowed.items() if current.get(key, 0) < count}


def getattr_const(node: ast.AST) -> tuple[ast.expr, str] | None:
    """``getattr(obj, "name"...)`` -> (obj, name)."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
        and isinstance(node.args[1], ast.Constant)
        and isinstance(node.args[1].value, str)
    ):
        return node.args[0], node.args[1].value
    return None


def is_core(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id in CORE_NAMES
    if (got := getattr_const(node)) is not None:  # getattr(self, "_ledfx", None)
        return got[1] in CORE_NAMES and isinstance(got[0], ast.Name)
    return (
        isinstance(node, ast.Attribute)
        and node.attr in CORE_NAMES
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    )


def reached_from_core(node: ast.expr) -> bool:
    while isinstance(node, ast.Attribute):
        if is_core(node):
            return True
        node = node.value
    return is_core(node)


def is_private(name: str) -> bool:
    """A ``_private`` name, not a ``__dunder__`` one."""
    return name.startswith("_") and not name.startswith("__")


def last_name(node: ast.expr) -> str | None:
    """The last name of ``a.b.c`` (``c``) or ``c``; None for a call or subscript."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def is_virtual(node: ast.expr) -> bool:
    """A name containing "virtual" (not the manager), or ``virtuals.get(...)``."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return last_name(node.func.value) == "virtuals"
    name = (last_name(node) or "").lower()
    return "virtual" in name and name != "virtuals"


def through_core_config(node: ast.expr, aliases: frozenset[str] = frozenset()) -> bool:
    """Is node ``core.config``, an alias of it, or a chain below either?"""
    while True:
        if isinstance(node, ast.Attribute):
            if node.attr == "config" and is_core(node.value):
                return True
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        elif (got := getattr_const(node)) is not None:
            return got[1] == "config" and is_core(got[0])
        else:
            return isinstance(node, ast.Name) and node.id in aliases


def _flatten(target: ast.expr) -> list[ast.expr]:
    """Unpack ``a, (b, *c) = ...`` into its leaf targets."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return [leaf for elt in target.elts for leaf in _flatten(elt)]
    if isinstance(target, ast.Starred):
        return _flatten(target.value)
    return [target]


def _write_targets(node: ast.AST) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = [node.target]
    elif isinstance(node, ast.Delete):
        targets = node.targets
    else:
        return []
    return [leaf for t in targets for leaf in _flatten(t)]


# The nodes that open a Python scope of their own.
SCOPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.Lambda,
    ast.ClassDef,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)
Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp


def parameters(arguments: ast.arguments) -> list[ast.arg]:
    """Every parameter of a function or lambda."""
    found = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    if arguments.vararg is not None:
        found.append(arguments.vararg)
    if arguments.kwarg is not None:
        found.append(arguments.kwarg)
    return found


def outer_parts(scope: ast.AST) -> list[ast.AST]:
    """The parts of a nested scope that run in the scope around it:
    decorators, defaults, annotations, class bases, a comprehension's first
    iterable."""
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        defaults = [d for d in scope.args.kw_defaults if d is not None]
        annotations = [p.annotation for p in parameters(scope.args)]
        if scope.returns is not None:
            annotations.append(scope.returns)
        return [
            *scope.decorator_list,
            *scope.args.defaults,
            *defaults,
            *[a for a in annotations if a is not None],
        ]
    if isinstance(scope, ast.Lambda):
        defaults = [d for d in scope.args.kw_defaults if d is not None]
        return [*scope.args.defaults, *defaults]
    if isinstance(scope, ast.ClassDef):
        keywords = [k.value for k in scope.keywords]
        return [*scope.decorator_list, *scope.bases, *keywords]
    if isinstance(scope, Comprehension):
        return [scope.generators[0].iter]
    return []


def inner_parts(scope: ast.AST) -> list[ast.AST]:
    """The parts of scope that run in scope itself."""
    if isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
        return list(scope.body)
    if isinstance(scope, ast.ClassDef):
        return list(scope.body)
    if isinstance(scope, ast.Lambda):
        return [scope.body]
    if isinstance(scope, Comprehension):
        if isinstance(scope, ast.DictComp):
            parts: list[ast.AST] = [scope.key, scope.value]
        else:
            parts = [scope.elt]
        for index, generator in enumerate(scope.generators):
            # The generator itself binds its target to its iterable
            # (bound_aliases); own_nodes yields it without its children.
            parts += [generator, generator.target, *generator.ifs]
            if index > 0:
                parts.append(generator.iter)
        return parts
    return list(ast.iter_child_nodes(scope))


def own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes that run in scope itself. A nested scope (SCOPES) is
    yielded, with the parts of it that run here (outer_parts), but not its
    own nodes."""
    pending = inner_parts(scope)
    while pending:
        node = pending.pop()
        yield node
        if isinstance(node, SCOPES):
            pending.extend(outer_parts(node))
        elif not isinstance(node, ast.comprehension):
            # A generator's parts are in inner_parts: its first iterable
            # runs in the scope around the comprehension.
            pending.extend(ast.iter_child_nodes(node))


def _bound_name(node: ast.AST) -> str | None:
    """The name node binds in its scope, if it binds one."""
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return node.id
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.alias):
        return node.asname or node.name.split(".")[0]
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return node.name
    if isinstance(node, ast.MatchMapping):
        return node.rest
    return None


def _walrus_bindings(scope: Comprehension) -> Iterator[tuple[ast.Name, ast.expr]]:
    """Assignment expressions bind outside all enclosing comprehensions."""
    for node in own_nodes(scope):
        if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            yield node.target, node.value
        elif isinstance(node, Comprehension):
            yield from _walrus_bindings(node)


def names_bound_in(scope: ast.AST) -> frozenset[str]:
    """The names scope binds itself: its parameters, stores, definitions,
    imports, exception and pattern captures."""
    if isinstance(scope, Comprehension):
        return frozenset(
            target.id
            for generator in scope.generators
            for target in _flatten(generator.target)
            if isinstance(target, ast.Name)
        )
    names: set[str] = set()
    for node in own_nodes(scope):
        if isinstance(node, Comprehension) and not isinstance(scope, ast.ClassDef):
            names.update(target.id for target, _ in _walrus_bindings(node))
        name = _bound_name(node)
        if name is not None:
            names.add(name)
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        names.update(p.arg for p in parameters(scope.args))
    return frozenset(names)


def binding_sources(node: ast.AST) -> list[tuple[ast.expr, ast.expr]]:
    """(target, source) for each target node binds from one expression:
    x = source, x: T = source, for x in source."""
    if isinstance(node, ast.Assign):
        return [(target, node.value) for target in node.targets]
    if isinstance(node, ast.AnnAssign) and node.value is not None:
        return [(node.target, node.value)]
    if isinstance(node, (ast.For, ast.comprehension)):
        return [(node.target, node.iter)]
    return []


Through = Callable[[ast.expr, frozenset[str]], bool]


def bound_aliases(
    scope: ast.AST,
    through: Through,
    walk: Callable[[ast.AST], Iterable[ast.AST]] = ast.walk,
    known: frozenset[str] = frozenset(),
    outer: tuple[Through, frozenset[str]] | None = None,
    excluded: frozenset[str] = frozenset(),
) -> frozenset[str]:
    """Names bound inside scope to a chain ``through`` accepts, with the
    known aliases it starts from. walk picks the nodes: every node below
    scope (ast.walk), or own_nodes. A comprehension's first iterable uses
    the recogniser and aliases of the enclosing scope (outer), even when
    the target binds the same name."""
    first = scope.generators[0] if isinstance(scope, Comprehension) else None
    found: set[str] = set(known)
    bindings: list[tuple[str, ast.expr]] = []
    for node in walk(scope):
        for target, source in binding_sources(node):
            if not isinstance(target, ast.Name) or target.id in excluded:
                continue
            if node is first and outer is not None:
                check, aliases = outer
                if check(source, aliases):
                    found.add(target.id)
            else:
                bindings.append((target.id, source))

    while True:
        before = len(found)
        names = frozenset(found)
        for name, source in bindings:
            if through(source, names):
                found.add(name)
        if len(found) == before:
            return frozenset(found)


def declared_globals(scope: ast.AST) -> frozenset[str]:
    return frozenset(
        name
        for node in own_nodes(scope)
        if isinstance(node, ast.Global)
        for name in node.names
    )


def declared_nonlocals(scope: ast.AST) -> frozenset[str]:
    return frozenset(
        name
        for node in own_nodes(scope)
        if isinstance(node, ast.Nonlocal)
        for name in node.names
    )


def _rebinding_sources(
    scope: ast.AST, rebound: frozenset[str]
) -> dict[str, list[ast.expr]]:
    """Keep sources only for names whose every binding has a single source."""
    sources: dict[str, list[ast.expr]] = {name: [] for name in rebound}
    sourced: set[ast.expr] = set()
    invalid: set[str] = set()
    for node in own_nodes(scope):
        bindings = binding_sources(node)
        if isinstance(node, ast.NamedExpr):
            bindings.append((node.target, node.value))
        elif isinstance(node, Comprehension) and not isinstance(
            scope, (Comprehension, ast.ClassDef)
        ):
            bindings.extend(_walrus_bindings(node))
        for target, source in bindings:
            if isinstance(target, ast.Name) and target.id in rebound:
                sources[target.id].append(source)
                sourced.add(target)

        # own_nodes visits a binding before its target. Any other store,
        # deletion, definition or capture invalidates the entire name.
        name = _bound_name(node)
        if name in rebound and node not in sourced:
            invalid.add(name)
    return {
        name: values
        for name, values in sources.items()
        if values and name not in invalid
    }


def scope_aliases(
    scope: ast.AST,
    through: Through,
    inherited: frozenset[str],
    module_aliases: frozenset[str],
    outer: tuple[Through, frozenset[str]] | None,
    *,
    rebind_from: tuple[frozenset[str], Through] | None = None,
) -> frozenset[str]:
    """Resolve local aliases and validate every rebinding of a declared alias."""
    bound = names_bound_in(scope)
    globals_ = declared_globals(scope)
    candidates = (inherited - globals_) | (module_aliases & globals_)
    kept = candidates - bound
    rebound = candidates & (globals_ | declared_nonlocals(scope)) & bound
    previous, check_previous = rebind_from or (frozenset(), through)
    rebound |= previous
    if not rebound:
        return bound_aliases(scope, through, own_nodes, kept, outer)

    # A declared name can read its previous value. Start with all possible
    # aliases and propagate again whenever a dependency loses that status.
    sources = _rebinding_sources(scope, rebound)
    surviving = frozenset(sources)
    while True:
        resolved = bound_aliases(
            scope, through, own_nodes, kept | surviving, outer, rebound - surviving
        )
        next_surviving = frozenset(
            name
            for name in surviving
            if all(
                check_previous(value, resolved - previous)
                if name in previous
                else through(value, resolved)
                for value in sources[name]
            )
        )
        if next_surviving == surviving:
            return resolved
        surviving = next_surviving


def writes_in_scope(scope: ast.AST, through: Through, aliases: frozenset[str]) -> int:
    """Stores (assignment, augmented assignment, ``del``) and mutating calls
    on a chain ``through`` accepts in scope's own nodes. A store to a bare
    name only rebinds it."""
    writes = 0
    for node in own_nodes(scope):
        for target in _write_targets(node):
            if not isinstance(target, ast.Name) and through(target, aliases):
                writes += 1
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in MUTATORS
            and through(node.func.value, aliases)
        ):
            writes += 1
    return writes


def writes_through(tree: ast.AST, through: Through) -> int:
    """Number of writes through a chain or an alias of it in all scopes."""

    def count(
        scope: ast.AST,
        inherited: frozenset[str],
        outer: frozenset[str],
        module_aliases: frozenset[str],
    ) -> int:
        aliases = scope_aliases(
            scope, through, inherited, module_aliases, (through, outer)
        )
        if isinstance(scope, ast.Module):
            nested_module = aliases
        else:
            scope_globals = declared_globals(scope)
            nested_module = (module_aliases - scope_globals) | (aliases & scope_globals)
        writes = writes_in_scope(scope, through, aliases)
        nested_inherit = inherited if isinstance(scope, ast.ClassDef) else aliases
        for node in own_nodes(scope):
            if isinstance(node, SCOPES):
                writes += count(node, nested_inherit, aliases, nested_module)
        return writes

    return count(tree, frozenset(), frozenset(), frozenset())


def config_writes(tree: ast.AST) -> int:
    """Number of distinct writes through the core's config or an alias of it."""
    return writes_through(tree, through_core_config)
