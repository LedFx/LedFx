"""Effect-ownership ratchet (sibling of test_config_boundary): only the
VirtualManager starts, stops or stores a virtual's effect, activates a
virtual or changes its config.

An AST walk over ledfx/** counts, per file:
- effects-create: ``<x>.effects.create(...)`` builds an effect nobody owns, and
  leaks it when the virtual refuses it;
- effect-call: ``.set_effect(``, ``.clear_effect(`` or ``.update_effect_config(``
  on anything but the manager (a receiver whose last name is ``virtuals``:
  ``virtuals.set_effect(...)``, ``self._ledfx.virtuals.clear_effect(...)``).
  Called on a Virtual they skip the safe-mode check, the typed errors, the
  history and the save;
- virtual-call: ``.activate(``, ``.deactivate(``, ``.replace_config(``,
  ``.update_segments(``, ``.activate_segments(`` or
  ``.deactivate_segments(`` on a Virtual. Devices, integrations and effects have
  methods of the same names, so a receiver counts only when its last name
  contains "virtual" (``virtual``, ``blocking_virtual``, ``self._virtual``) or
  it is the result of a manager lookup (``virtuals.get(...)``,
  ``virtuals.get_or_raise(...)``). The rules below use the same receiver rule;
- active-write: ``<x>.active = ...`` for any receiver but ``self``. A write to
  another object's ``active`` is never the right way to change a virtual, so
  the rule does not depend on what the receiver is called; a non-virtual
  (an integration) is pinned in the allowlist;
- entry-write: a store (``del`` and augmented stores too) or a mutating call
  (``MUTATORS`` of boundary_scan) through a virtual's ``.entry``:
  ``virtual.entry.effect = ...``, ``virtual.entry.effects.pop(...)``, or the
  same through an alias (``x = virtual.entry``). The manager saves what
  it stores; a write behind it is lost, or saved half done;
- private-write: ``<virtual>._name = ...`` (a private store of a Virtual, such
  as ``_segments``, ``_active_effect`` or ``_config``) for a virtual receiver;
- effect-config: ``.update_config(`` on a receiver whose last name is
  ``active_effect``: it changes the running effect with no history and no save;
- virtual-setattr: ``setattr(<virtual>, ...)`` or
  ``object.__setattr__(<virtual>, ...)``: any of the writes above, by name.

A name bound to a virtual the manager handed out
(``v = virtuals.get(i)``, ``virtuals.get_or_raise(i)``, ``for v in
virtuals.values()``, or a copy of such a name) counts as a virtual receiver.
Virtual and entry aliases count from module level down, including in
closures unless the nested scope binds the name itself.
A store through ``<x>.active_effect`` counts as effect-config, and a mutating
call (``MUTATORS``) on a virtual's private attribute as private-write.

Known limits (not detected): a Virtual under a name without "virtual" that
the manager did not hand out (a parameter ``v``, or a
``for vid, v in virtuals.items()``), ``getattr``, an alias of a bound method
(``f = virtual.set_effect``), and an entry alias bound by
``:=``, ``with`` or a tuple assignment, or by a ``for`` over a
call or a literal (``for e in virtual.entry.effects.values()``; a ``for`` over
the chain itself is followed). The effect-call rule needs no name: anything
not called on ``virtuals`` counts.

The only owner is ledfx/virtuals.py (the manager and Virtual itself). Device
lifecycle code (ledfx/devices/*) is not an owner.

tests/effect_boundary_allowlist.txt holds today's counts as ``path:rule:count``.
It may only shrink, and never names a file under ledfx/api/v2/. What it holds:
- ledfx/integrations/__init__.py: ``entry.active`` is an integration entry's
  flag, not a virtual's (IntegrationManager.set_active).
After removing a violation, regenerate it:
    uv run python -m tests.test_effect_boundary > tests/effect_boundary_allowlist.txt
"""

import ast
import functools
from collections import Counter
from pathlib import Path

import pytest

from tests.test_utilities.boundary_scan import (
    MUTATORS,
    ROOT,
    SCOPES,
    SRC_DIR,
    V2_PREFIX,
    Through,
    count_violations,
    declared_globals,
    declared_nonlocals,
    is_private,
    is_virtual,
    last_name,
    load_allowlist,
    new_violations,
    own_nodes,
    python_files,
    scope_aliases,
    stale_entries,
    writes_in_scope,
)

ALLOWLIST = Path(__file__).with_name("effect_boundary_allowlist.txt")
OWNERS = {"ledfx/virtuals.py": "the manager and Virtual"}
EFFECT_CALLS = frozenset({"set_effect", "clear_effect", "update_effect_config"})
# The manager's methods that hand out a Virtual (values: an iterable of them).
MANAGER_LOOKUPS = frozenset({"get", "get_or_raise", "values"})
VIRTUAL_CALLS = frozenset(
    {
        "activate",
        "deactivate",
        "replace_config",
        "update_segments",
        "activate_segments",
        "deactivate_segments",
    }
)


def _through_entry(
    node: ast.expr, aliases: frozenset[str], virtuals: frozenset[str]
) -> bool:
    """Is node a virtual's ``.entry``, an alias of it, or a chain below either?"""
    while True:
        if isinstance(node, ast.Attribute):
            if node.attr == "entry" and _is_virtual_or_alias(node.value, virtuals):
                return True
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        else:
            return isinstance(node, ast.Name) and node.id in aliases


def _from_manager(node: ast.expr, names: frozenset[str]) -> bool:
    """Is node a virtual the manager handed out (``virtuals.get(...)``,
    ``virtuals.get_or_raise(...)``, an item of ``virtuals.values()``), or a
    name in names bound to one?"""
    if isinstance(node, ast.Name):
        return node.id in names
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in MANAGER_LOOKUPS
        and last_name(node.func.value) == "virtuals"
    )


def _is_virtual_or_alias(node: ast.expr, aliases: frozenset[str]) -> bool:
    """The receiver rule, plus visible names bound to a virtual."""
    return is_virtual(node) or (isinstance(node, ast.Name) and node.id in aliases)


def _through_active_effect(node: ast.expr) -> bool:
    """Is node ``<x>.active_effect`` or a chain below it (``.config.speed``,
    ``.config["speed"]``)?"""
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if isinstance(node, ast.Attribute) and node.attr == "active_effect":
            return True
        node = node.value
    return False


def _through_virtual_private(node: ast.expr, aliases: frozenset[str]) -> bool:
    """Is node a virtual's private attribute, or a chain below one
    (``virtual._config["x"]``, ``virtual._x.y``)?"""
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if (
            isinstance(node, ast.Attribute)
            and is_private(node.attr)
            and _is_virtual_or_alias(node.value, aliases)
        ):
            return True
        node = node.value
    return False


def _setattr_target(node: ast.Call) -> ast.expr | None:
    """The object of ``setattr(obj, ...)`` or ``object.__setattr__(obj, ...)``."""
    is_setattr = isinstance(node.func, ast.Name) and node.func.id == "setattr"
    is_object_setattr = (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "__setattr__"
        and last_name(node.func.value) == "object"
    )
    if (is_setattr or is_object_setattr) and node.args:
        return node.args[0]
    return None


def _rule(node: ast.AST, aliases: frozenset[str]) -> str | None:
    """The rule node breaks, if any, with aliases as virtuals."""
    if isinstance(node, ast.Call):
        target = _setattr_target(node)
        if target is not None and _is_virtual_or_alias(target, aliases):
            return "virtual-setattr"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        receiver_node = node.func.value
        receiver = last_name(receiver_node)
        if node.func.attr == "create" and receiver == "effects":
            return "effects-create"
        if node.func.attr in EFFECT_CALLS and receiver != "virtuals":
            return "effect-call"
        if node.func.attr in VIRTUAL_CALLS and _is_virtual_or_alias(
            receiver_node, aliases
        ):
            return "virtual-call"
        if node.func.attr == "update_config" and receiver == "active_effect":
            return "effect-config"
        if node.func.attr in MUTATORS and _through_virtual_private(
            receiver_node, aliases
        ):
            return "private-write"
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.ctx, ast.Store)
        and _through_active_effect(node.value)
    ):
        return "effect-config"
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
        if node.attr == "active" and not (
            isinstance(node.value, ast.Name) and node.value.id == "self"
        ):
            return "active-write"
        if _through_active_effect(node.value):
            return "effect-config"
        if is_private(node.attr) and _is_virtual_or_alias(node.value, aliases):
            return "private-write"
    return None


def _count_rules(
    scope: ast.AST,
    inherited_virtuals: frozenset[str],
    inherited_entries: frozenset[str],
    found: Counter[str],
    module_virtuals: frozenset[str] = frozenset(),
    module_entries: frozenset[str] = frozenset(),
    outer_virtuals: frozenset[str] = frozenset(),
    outer_entries: tuple[Through, frozenset[str]] | None = None,
) -> None:
    """Count the rules scope's own nodes break, then each nested scope's.

    Only entry aliases count on their own. Virtual aliases count as
    receivers of ``.entry``. A class supplies the outer names for a
    comprehension's first iterable but passes its inherited names on to
    nested scopes."""
    virtuals = scope_aliases(
        scope,
        _from_manager,
        inherited_virtuals,
        module_virtuals,
        (_from_manager, outer_virtuals),
    )

    def through(node: ast.expr, aliases: frozenset[str]) -> bool:
        return _through_entry(node, aliases, virtuals)

    scope_globals = declared_globals(scope)
    dropped_virtuals = (
        (module_virtuals & scope_globals)
        | (inherited_virtuals & declared_nonlocals(scope))
    ) - virtuals

    def entry_source(node: ast.expr, aliases: frozenset[str]) -> bool:
        # Only a rebinding source can read the old virtual in v = v.entry.
        return _through_entry(node, aliases, virtuals | dropped_virtuals)

    entries = scope_aliases(
        scope,
        through,
        inherited_entries,
        module_entries,
        outer_entries,
        rebind_from=(dropped_virtuals, entry_source),
    )
    if isinstance(scope, ast.Module):
        module_virtuals, module_entries = virtuals, entries
    else:
        module_virtuals = (module_virtuals - scope_globals) | (virtuals & scope_globals)
        module_entries = (module_entries - scope_globals) | (entries & scope_globals)
    if writes := writes_in_scope(scope, through, entries):
        found["entry-write"] += writes

    nested = (
        (inherited_virtuals, inherited_entries)
        if isinstance(scope, ast.ClassDef)
        else (virtuals, entries)
    )
    for node in own_nodes(scope):
        rule = _rule(node, virtuals)
        if rule is not None:
            found[rule] += 1
        if isinstance(node, SCOPES):
            _count_rules(
                node,
                *nested,
                found,
                module_virtuals,
                module_entries,
                virtuals,
                (through, entries),
            )


def violations(source: str) -> Counter[str]:
    """Rule name -> number of violations in source."""
    found = Counter[str]()
    _count_rules(ast.parse(source), frozenset(), frozenset(), found)
    return found


def violations_in_file(path: str, source: str) -> Counter[str]:
    """violations, except in an owner."""
    if path in OWNERS:
        return Counter()
    return violations(source)


@functools.cache  # the tree does not change during a run
def scan() -> dict[str, int]:
    """``path:rule`` -> count for every violation under ledfx/."""
    return count_violations(python_files(SRC_DIR), violations_in_file)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # each banned form
        (
            "e = self._ledfx.effects.create(ledfx=l, type=t, config=c)",
            {"effects-create": 1},
        ),
        ("effects.create(type=t)", {"effects-create": 1}),
        ("virtual.set_effect(effect)", {"effect-call": 1}),
        ("self._virtual.set_effect(effect, fallback=1)", {"effect-call": 1}),
        ("virtual.clear_effect()", {"effect-call": 1}),
        ("virtual.update_effect_config(effect)", {"effect-call": 1}),
        ("self._ledfx.virtuals.get(i).set_effect(effect)", {"effect-call": 1}),
        ("virtual.active = True", {"active-write": 1}),
        ("self._virtual.active = not x", {"active-write": 1}),
        ("a, virtual.active = 1, 2", {"active-write": 1}),
        ("virtual.active += 1", {"active-write": 1}),
        # the manager's forms do not count
        ("self._ledfx.virtuals.set_effect(vid, t, c)", {}),
        ("virtuals.clear_effect(vid)", {}),
        ("self._ledfx.virtuals.update_effect_config(e)", {}),
        ("self.virtuals.set_effect(vid, t, c)", {}),
        # not effects, not virtuals, reads
        ("effects.get_class(t)", {}),
        ("self._ledfx.effects.types()", {}),
        ("self.active = active", {}),
        ("x = virtual.active", {}),
        # virtual-call: a Virtual's lifecycle and config
        ("virtual.activate()", {"virtual-call": 1}),
        ("blocking_virtual.deactivate()", {"virtual-call": 1}),
        ("self._virtual.replace_config(c)", {"virtual-call": 1}),
        ("self._ledfx.virtuals.get(i).deactivate()", {"virtual-call": 1}),
        ("virtuals.get_or_raise(i).replace_config(c)", {"virtual-call": 1}),
        # ... but not other objects with the same method names, or the manager
        ("device.activate()\nsuper().deactivate()\nself.update_config(c)", {}),
        ("integration.update_config(c)\neffect.update_config(c)", {}),
        ("self._ledfx.devices.get(i).activate()", {}),
        ("self._ledfx.scenes.activate(i)", {}),
        ("self._ledfx.virtuals.set_config(i, c)", {}),
        # active-write: any receiver but self
        ("_integration.active = not active", {"active-write": 1}),
        ("v.active = True", {"active-write": 1}),
        ("self._ledfx.thing.active = 1", {"active-write": 1}),
        ("devices.create(a)", {}),
        # virtual-call: the segment methods
        ("virtual.update_segments(s)", {"virtual-call": 1}),
        ("self._virtual.activate_segments(s)", {"virtual-call": 1}),
        ("virtuals.get(i).deactivate_segments()", {"virtual-call": 1}),
        ("device.update_segments(s)\nself.deactivate_segments()", {}),
        # entry-write: a store or mutating call through a virtual's entry
        ("virtual.entry.effect = e", {"entry-write": 1}),
        ("virtual.entry.active = True", {"active-write": 1, "entry-write": 1}),
        ("virtual.entry.effects['a'] = e", {"entry-write": 1}),
        ("virtual.entry.effects.pop('a')", {"entry-write": 1}),
        ("virtual.entry.segments += [s]", {"entry-write": 1}),
        ("del virtuals.get(i).entry.effects['a']", {"entry-write": 1}),
        ("virtual.entry = e", {"entry-write": 1}),
        ("def f():\n entry = virtual.entry\n entry.effect = e", {"entry-write": 1}),
        ("def f():\n x: Entry = virtual.entry\n x.effect = e", {"entry-write": 1}),
        (
            "def f():\n e = self._virtual.entry\n x = e.effects\n x.clear()",
            {"entry-write": 1},
        ),
        # the virtual and its entry have separate aliases
        ("v = virtuals.get(i)\nv.entry.effect = e", {"entry-write": 1}),
        (
            "v = self._ledfx.virtuals.get_or_raise(i)\nv.entry.effects.clear()",
            {"entry-write": 1},
        ),
        ("v = virtuals.get(i)\ne = v.entry\ne.effect = x", {"entry-write": 1}),
        ("for v in virtuals.values(): v.entry.effect = e", {"entry-write": 1}),
        ("[v.entry.effects.clear() for v in virtuals.values()]", {"entry-write": 1}),
        ("v = virtuals.get(i)\nv.rows = 2", {}),
        (
            (
                "def f():\n v = virtuals.get(i)\n def g():\n"
                "  v = devices.get(j)\n  v.entry.effect = e"
            ),
            {},
        ),
        ("def f():\n v = virtuals.get(i)\n def g(v): v.entry.effect = e", {}),
        (
            "def f():\n v = virtuals.get(i)\n def g(): v.entry.effect = e",
            {"entry-write": 1},
        ),
        (
            "def f():\n v = virtuals.get(i)\n def g():\n  nonlocal v\n  v = v\n  v.entry.effect = e",
            {"entry-write": 1},
        ),
        (
            (
                "def f():\n v = virtuals.get(i)\n def g():\n  nonlocal v\n"
                "  v = devices.get(j)\n  v.entry.effect = e"
            ),
            {},
        ),
        (
            (
                "v = virtuals.get(i)\ndef f():\n v = devices.get(j)\n def g():\n"
                "  nonlocal v\n  v = v\n  v.entry.effect = e"
            ),
            {},
        ),
        (
            (
                "v = virtuals.get(i)\ndef f():\n v = devices.get(j)\n def g():\n"
                "  global v\n  v.entry.effect = e"
            ),
            {"entry-write": 1},
        ),
        (
            (
                "x = virtual.entry\ndef f():\n x = other\n def g():\n"
                "  global x\n  x = x.effects\n  x.clear()"
            ),
            {"entry-write": 1},
        ),
        # an entry alias reaches a closure unless the closure binds the name
        ("def f():\n entry = virtual.entry\n def g(): entry.x = 1", {"entry-write": 1}),
        ("def f():\n entry = virtual.entry\n def g(entry): entry.x = 1", {}),
        (
            (
                "def f():\n entry = virtual.entry\n def g():\n"
                "  entry = other.entry\n  entry.x = 1"
            ),
            {},
        ),
        (
            (
                "def f():\n entry: Entry = virtual.entry\n def g():\n"
                "  entry: Other = other.entry\n  entry.x = 1"
            ),
            {},
        ),
        ("def f():\n e = virtual.entry\n def g():\n  e: Other\n  e.x = 1", {}),
        ("e = virtual.entry\n[e.clear() for e in other]", {}),
        ("e = virtual.entry\n[e.clear() for e in e.effects]", {"entry-write": 1}),
        (
            "v = virtuals.get(i)\n[v.clear() for v in v.entry.effects]",
            {"entry-write": 1},
        ),
        ("class C:\n e = virtual.entry\n def m(self): e.x = 1", {}),
        (
            "e = virtual.entry\nclass C:\n e = other\n def m(self): e.x = 1",
            {"entry-write": 1},
        ),
        # ... but not reads, a copy, another object's entry, or a rebound alias
        ("x = virtual.entry.effect\nvirtual.entry.model_copy()", {}),
        ("device.entry.x = 1\nself.entry.x = 1\nentry.x = 1", {}),
        ("def f():\n entry = virtual.entry\n x = entry.effect", {}),
        ("def f():\n entry = other.entry\n entry.x = 1", {}),
        ("def f():\n entry = virtual.entry\ndef g():\n entry.x = 1", {}),
        # private-write: a virtual's private state, from outside
        ("virtual._segments = s", {"private-write": 1}),
        ("self._virtual._active_effect = None", {"private-write": 1}),
        ("virtual._config = c", {"private-write": 1}),
        ("virtual._paused += 1", {"private-write": 1}),
        ("self._config = c\nself._virtual = v", {}),
        ("device._config = c\nself.game._stack = None", {}),
        ("Source._stream = s\nx = virtual._segments", {}),
        ("virtual.__class__ = C", {}),
        # effect-config: the running effect's config changed behind the manager
        ("virtual.active_effect.update_config(c)", {"effect-config": 1}),
        (
            "self._ledfx.virtuals.get(i).active_effect.update_config(c)",
            {"effect-config": 1},
        ),
        ("effect.update_config(c)\nself.update_config(c)", {}),
        ("virtual.active_effect.config.speed", {}),
        # a name bound in the same function to a virtual the manager handed out
        ("def f():\n v = virtuals.get(i)\n v.deactivate()", {"virtual-call": 1}),
        (
            "def f():\n v = self._ledfx.virtuals.get_or_raise(i)\n v.replace_config(c)",
            {"virtual-call": 1},
        ),
        (
            "def f():\n for v in virtuals.values():\n  v.replace_config(c)",
            {"virtual-call": 1},
        ),
        (
            "def f():\n for v in self._ledfx.virtuals.values():\n  v._segments = s",
            {"private-write": 1},
        ),
        (
            "def f():\n v = virtuals.get(i)\n w = v\n w._segments = s",
            {"private-write": 1},
        ),
        # ... but not in another function, or from another manager
        ("def f():\n v = virtuals.get(i)\ndef g():\n v.deactivate()", {}),
        # a nested function reads its outer function's alias, unless it rebinds it
        (
            "def f():\n v = virtuals.get(i)\n def g():\n  v.deactivate()",
            {"virtual-call": 1},
        ),
        (
            (
                "def f():\n v = virtuals.get(i)\n def g():\n  v = devices.get(j)\n"
                "  v.activate()"
            ),
            {},
        ),
        ("def f():\n v = virtuals.get(i)\n def g(v):\n  v.activate()", {}),
        (
            "def f():\n v = virtuals.get(i)\n def g():\n  w = v\n  w.deactivate()",
            {"virtual-call": 1},
        ),
        (
            "def f():\n v = virtuals.get(i)\n def g(v=v.deactivate()):\n  pass",
            {"virtual-call": 1},
        ),
        (
            "def f():\n v = virtuals.get(i)\n @v.deactivate\n def g(v):\n  pass",
            {},
        ),
        ("def f():\n v = virtuals.get(i)\n return lambda v: v.deactivate()", {}),
        (
            "def f():\n v: Virtual = virtuals.get(i)\n w: Virtual = v\n w.deactivate()",
            {"virtual-call": 1},
        ),
        ("def f():\n v: Virtual\n v.deactivate()", {}),
        ("def f(x: virtual.deactivate()):\n pass", {"virtual-call": 1}),
        ("def f() -> virtual.deactivate():\n pass", {"virtual-call": 1}),
        (
            "def f():\n return [v.deactivate() for v in virtuals.values()]",
            {"virtual-call": 1},
        ),
        (
            "def f():\n return {v.deactivate() for v in virtuals.values()}",
            {"virtual-call": 1},
        ),
        (
            "def f():\n return (v.deactivate() for v in virtuals.values())",
            {"virtual-call": 1},
        ),
        (
            "def f():\n return {v.id: v.deactivate() for v in virtuals.values()}",
            {"virtual-call": 1},
        ),
        ("[v.deactivate() for v in devices.values()]", {}),
        (
            (
                "def f():\n v = virtuals.get(i)\n def g():\n  class v:\n   pass\n"
                "  v._segments = 2"
            ),
            {},
        ),
        ("def f():\n v = virtuals.get(i)\n def g():\n  import v\n  v.activate()", {}),
        (
            (
                "def f():\n v = virtuals.get(i)\n def g():\n  try:\n   pass\n"
                "  except E as v:\n   v.activate()"
            ),
            {},
        ),
        (
            (
                "def f():\n v = virtuals.get(i)\n def g():\n  [v for v in []]\n"
                "  v.deactivate()"
            ),
            {"virtual-call": 1},
        ),
        (
            (
                "def f():\n v = virtuals.get(i)\n class C:\n  v = 1\n"
                "  def m(self):\n   v.deactivate()"
            ),
            {"virtual-call": 1},
        ),
        ("def f():\n v = self._ledfx.devices.get(i)\n v.activate()", {}),
        ("def f():\n for d in devices.values():\n  d.update_config(c)", {}),
        # effect-config: a store through the running effect
        ("virtual.active_effect.config = c", {"effect-config": 1}),
        ("self._virtual.active_effect.speed += 1", {"effect-config": 1}),
        ("virtual.active_effect.config.speed = 1", {"effect-config": 1}),
        ("virtual.active_effect.config['speed'] = 1", {"effect-config": 1}),
        ("x = virtual.active_effect.config\nself.active_effect = e", {}),
        # private-write: a mutating call on a virtual's private state
        ("self._virtual._segments.append(s)", {"private-write": 1}),
        ("virtual._oneshots.clear()", {"private-write": 1}),
        ("virtual._config['x'].append(v)", {"private-write": 1}),
        ("virtual._x.y.update(z)", {"private-write": 1}),
        ("self._items.append(x)\ndevice._buf.append(x)\nvirtual._x.copy()", {}),
        # virtual-setattr: setattr on a virtual
        ("setattr(virtual, 'rows', 2)", {"virtual-setattr": 1}),
        ("object.__setattr__(self._virtual, '_config', c)", {"virtual-setattr": 1}),
        (
            "def f():\n v = virtuals.get(i)\n setattr(v, 'active', True)",
            {"virtual-setattr": 1},
        ),
        ("setattr(device, 'x', 1)\nsetattr(self, 'x', 1)", {}),
    ],
)
def test_rules(source: str, expected: dict[str, int]) -> None:
    assert dict(violations(source)) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("v = v.entry; v['x'] = 1", {"entry-write": 1}),
        ("v = v.entry.effects; x = v; x.clear(); v.activate()", {"entry-write": 1}),
        ("v = devices.get(j); v.entry['x'] = 1", {}),
        ("v = v.entry; v = other; v['x'] = 1", {}),
        ("v = v.entry; del v; v['x'] = 1", {}),
        ("v = v.entry; (v := other); v['x'] = 1", {}),
        ("v = other; x = v.entry; x.clear()", {}),
    ],
)
def test_declared_virtual_rebinding(body: str, expected: dict[str, int]) -> None:
    nonlocal_source = "def f():\n v = virtuals.get(i)\n def g():\n  nonlocal v\n"
    global_source = (
        "v = virtuals.get(i)\ndef f():\n v = devices.get(j)\n def g():\n  global v\n"
    )
    for source in (nonlocal_source, global_source):
        assert dict(violations(f"{source}  {body}")) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "def f():\n global v\n v = virtuals.get(i)\n def g(): global v; v.entry.effect = e",
            {"entry-write": 1},
        ),
        ("def f():\n v = virtuals.get(i)\n def g(): global v; v.entry.effect = e", {}),
        (
            "v = virtuals.get(i)\ndef f():\n global v\n v = other\n def g(): global v; v.entry.effect = e",
            {},
        ),
        (
            "def f():\n global x\n x = virtual.entry\n def g(): global x; x.clear()",
            {"entry-write": 1},
        ),
        (
            "x = virtual.entry\ndef f():\n global x\n x = other\n def g(): global x; x.clear()",
            {},
        ),
    ],
)
def test_nested_globals(source: str, expected: dict[str, int]) -> None:
    assert dict(violations(source)) == expected


def test_owners_exist() -> None:
    assert [o for o in OWNERS if not (ROOT / o).exists()] == []


def test_no_new_violations() -> None:
    assert new_violations(scan(), load_allowlist(ALLOWLIST)) == {}, (
        "An effect was started, stopped or stored, or a virtual activated, "
        "outside the VirtualManager; call the manager instead"
    )


def test_allowlist_is_not_stale() -> None:
    assert stale_entries(scan(), load_allowlist(ALLOWLIST)) == {}, (
        "Violations were removed: shrink the allowlist with "
        "`uv run python -m tests.test_effect_boundary > tests/effect_boundary_allowlist.txt`"
    )


def test_v2_is_never_allowlisted() -> None:
    assert [k for k in load_allowlist(ALLOWLIST) if k.startswith(V2_PREFIX)] == []


if __name__ == "__main__":
    for key, count in scan().items():
        print(f"{key}:{count}")
