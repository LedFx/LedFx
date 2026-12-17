"""Plugin-host ratchet (sibling of test_config_boundary and
test_effect_boundary): devices and effects use only what their host offers.

ledfx/plugin_host.py names what a plugin may use of the core: DeviceHost
for ledfx/devices/**, EffectHost for ledfx/effects/**. The allowed members
are read from those Protocols, and the members of a lookup (``virtuals``,
``devices``, ``colors``) from the lookup Protocol its property returns, so
the Protocol is the one list.

An AST walk over the plugin code in ledfx/devices/** and ledfx/effects/**
counts, per file:
- config-store: any ``.config_store`` attribute;
- outside-host: a member read off the core (``self._ledfx.x``, ``ledfx.x``,
  as test_config_boundary recognises the core) that the host does not
  offer, or a lookup member it does not offer (``self._ledfx.virtuals.y``);
- manager-call: the same, called: ``self._ledfx.scenes.activate(...)``,
  ``self._ledfx.virtuals.create(...)``;
- host-write: a store to a member of the core (``self._ledfx.audio = ...``);
- config-write: a write through the core's config, as test_config_boundary
  counts it (``self._ledfx.config.virtuals.append(...)``). The config is
  read-only to a plugin, in an owner module too;
- private: a ``_private`` (not dunder) attribute, read or written, of an
  object another component owns: the core or anything reached from it
  (``self._ledfx.virtuals._virtuals``), a virtual (a name containing
  "virtual", as test_effect_boundary decides: ``virtual._segments``), or the
  audio source, by the names effects give it (``audio``, ``_audio``, and
  ``data``, the argument of ``audio_data_updated``: ``data._tempo``).

NOT_PLUGINS lists the classes in those directories that are not plugins
(the managers and the audio source); their code is skipped. Known limits
(not detected): an alias of the core or of a lookup (``virtuals =
self._ledfx.virtuals``), ``getattr``/``setattr`` with a computed name, the
core passed to a helper that uses more of it, and private state of objects
no other component owns: a plugin's own helpers and sub-devices, library
objects, and the effect a helper serves (LogSecHelper reads
``self.effect._ledfx`` and ``self.effect._virtual``).

tests/plugin_host_boundary_allowlist.txt holds today's counts as
``path:rule:count  # step N (#issue): why``. It may only shrink, and every
entry names the step that removes it: 5 (#2200, one owner for the audio
source) or 6 (#2201, presets and effect settings in one place). Step 3
(#2198, devices report geometry) removed all of its entries. After
removing a violation, print the new counts with
    uv run python -m tests.test_plugin_host_boundary
and delete or lower the matching lines, keeping their comments.
"""

import ast
import functools
import re
from pathlib import Path

import pytest
from typing_extensions import get_protocol_members, is_protocol

import ledfx.plugin_host
from ledfx.plugin_host import DeviceHost, EffectHost
from tests.test_config_boundary import (
    ROOT,
    _config_writes,
    _is_core,
    _reached_from_core,
)
from tests.test_effect_boundary import _is_virtual, _tail

ALLOWLIST = Path(__file__).with_name("plugin_host_boundary_allowlist.txt")
# Directory -> the host its plugins receive.
HOSTS: dict[str, type] = {
    "ledfx/devices/": DeviceHost,
    "ledfx/effects/": EffectHost,
}
# module -> classes in it that are not plugins, and what they are.
NOT_PLUGINS = {
    "ledfx/devices/__init__.py": {"DeviceManager": "the DeviceManager"},
    "ledfx/effects/__init__.py": {"EffectRegistry": "the EffectRegistry"},
    "ledfx/effects/audio.py": {
        "AudioInputSource": "the audio source (step 5 gives it one owner)",
        "AudioAnalysisSource": "the audio source's analysis",
    },
    "ledfx/effects/melbank.py": {"Melbanks": "the audio source's filter banks"},
}
# The names effects give the audio source.
AUDIO_NAMES = frozenset({"audio", "_audio", "data"})
# The comment every allowlist entry carries: the step that removes it.
STEP_COMMENT = re.compile(r"# step (5 \(#2200\)|6 \(#2201\)): \S")


def host_members(host: type) -> frozenset[str]:
    """The members a host Protocol offers."""
    return frozenset(get_protocol_members(host))


def lookup_members(host: type, member: str) -> frozenset[str] | None:
    """The members of the lookup Protocol a host member returns, or None
    when it returns an ordinary object (the loop, the event bus)."""
    returned = getattr(host, member).fget.__annotations__["return"]
    lookup = getattr(ledfx.plugin_host, str(returned), None)
    if isinstance(lookup, type) and is_protocol(lookup):
        return frozenset(get_protocol_members(lookup))
    return None


def _is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def _owned_elsewhere(node: ast.expr) -> bool:
    """Is node an object another component owns: the core or anything
    reached from it, a virtual, or the audio source?"""
    return _reached_from_core(node) or _is_virtual(node) or _tail(node) in AUDIO_NAMES


def _called(tree: ast.AST) -> set[int]:
    """The ids of every attribute that is called, or called on: both
    ``x.y`` and ``x`` in ``x.y(...)``."""
    called: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            called.add(id(node.func))
            called.add(id(node.func.value))
    return called


def _core_member_rule(node: ast.Attribute, host: type, called: set[int]) -> str | None:
    """The rule ``core.x`` (not ``config_store``) breaks, if any. A lookup's
    own members are checked one level further down, on ``core.x.y``."""
    if isinstance(node.ctx, ast.Store):
        return "host-write"
    if node.attr not in host_members(host):
        return "manager-call" if id(node) in called else "outside-host"
    return None


def violations(source: str, host: type) -> dict[str, int]:
    """Rule name -> number of violations in source, plugin code only."""
    tree = ast.parse(source)
    called = _called(tree)
    found: dict[str, int] = {}

    def count(rule: str) -> None:
        found[rule] = found.get(rule, 0) + 1

    if config_writes := _config_writes(tree):
        found["config-write"] = config_writes
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or node.attr.startswith("__"):
            continue
        if node.attr == "config_store":
            count("config-store")
        elif _is_private(node.attr):
            if _owned_elsewhere(node.value):
                count("private")
        elif _is_core(node.value):
            if (rule := _core_member_rule(node, host, called)) is not None:
                count(rule)
        elif (
            isinstance(node.value, ast.Attribute)
            and _is_core(node.value.value)
            and node.value.attr in host_members(host)
        ):
            lookup = lookup_members(host, node.value.attr)
            if lookup is not None and node.attr not in lookup:
                count("manager-call" if id(node) in called else "outside-host")
    return found


def _plugin_code(source: str, rel: str) -> str:
    """source without the classes NOT_PLUGINS names for this module."""
    skipped = NOT_PLUGINS.get(rel, {})
    if not skipped:
        return source
    tree = ast.parse(source)
    tree.body = [
        statement
        for statement in tree.body
        if not (isinstance(statement, ast.ClassDef) and statement.name in skipped)
    ]
    return ast.unparse(tree)


@functools.cache  # the tree does not change during a run
def scan() -> dict[str, int]:
    """``path:rule`` -> count for every violation in plugin code."""
    out: dict[str, int] = {}
    for directory, host in HOSTS.items():
        for path in sorted((ROOT / directory).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            code = _plugin_code(path.read_text("utf-8"), rel)
            for rule, count in sorted(violations(code, host).items()):
                out[f"{rel}:{rule}"] = count
    return out


def load_allowlist(path: Path = ALLOWLIST) -> dict[str, int]:
    """``path:rule`` -> count from the allowlist; a ``#`` starts a comment."""
    out: dict[str, int] = {}
    for line in path.read_text("utf-8").splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            key, count = entry.rsplit(":", 1)
            out[key] = int(count)
    return out


@pytest.mark.parametrize(
    ("source", "host", "expected"),
    [
        # config-store, from any receiver
        ("self._ledfx.config_store.request_save()", DeviceHost, {"config-store": 1}),
        ("store = ledfx.config_store", EffectHost, {"config-store": 1}),
        (
            "self.effect._ledfx.config_store.request_save()",
            EffectHost,
            {"config-store": 1},
        ),
        # outside-host: a member the host does not offer
        ("x = self._ledfx.scenes", DeviceHost, {"outside-host": 1}),
        ("x = self._ledfx.audio", DeviceHost, {"outside-host": 1}),
        ("x = ledfx.preview_sampler", EffectHost, {"outside-host": 1}),
        (
            "x = self._ledfx.virtuals.check_and_deactivate_devices",
            DeviceHost,
            {"outside-host": 1},
        ),
        # manager-call: the same, called or called on
        ("self._ledfx.scenes.activate(i)", EffectHost, {"manager-call": 1}),
        ("self._ledfx.virtuals.create(id=i)", DeviceHost, {"manager-call": 1}),
        ("self._ledfx.colors.pop('a')", EffectHost, {"manager-call": 1}),
        ("self._ledfx.devices.destroy(i)", EffectHost, {"manager-call": 1}),
        # host-write: a store to a member of the core
        ("self._ledfx.audio = source", EffectHost, {"host-write": 1}),
        ("ledfx.virtuals = v", DeviceHost, {"host-write": 1}),
        # config-write: through the core's config
        ("self._ledfx.config.virtuals.append(e)", DeviceHost, {"config-write": 1}),
        ("self._ledfx.config.port = 1", EffectHost, {"config-write": 1}),
        # private: state another component owns
        ("x = self._ledfx.virtuals._virtuals", EffectHost, {"private": 1}),
        ("x = self._ledfx._load_sendspin_servers", DeviceHost, {"private": 1}),
        ("virtual.activate_segments(virtual._segments)", DeviceHost, {"private": 1}),
        ("x = self._virtual._active", EffectHost, {"private": 1}),
        ("x = self.audio._config.min_volume", EffectHost, {"private": 1}),
        ("x = self._audio._frequency_domain", EffectHost, {"private": 1}),
        ("x = data._tempo.get_bpm()", EffectHost, {"private": 1}),
        # allowed: what the host offers, and the plugin's own state
        ("self._ledfx.loop.call_soon_threadsafe(f)", DeviceHost, {}),
        ("self._ledfx.thread_executor.submit(f)", DeviceHost, {}),
        ("self._ledfx.events.fire_event(e)", EffectHost, {}),
        ("self._ledfx.preview_sampler.submit(True, i, f, 1)", DeviceHost, {}),
        ("x = self._ledfx.config.flush_on_deactivate", DeviceHost, {}),
        ("x = self._ledfx.virtuals.get(i)", EffectHost, {}),
        ("for v in self._ledfx.virtuals.values(): pass", DeviceHost, {}),
        ("for i in self._ledfx.virtuals: pass", DeviceHost, {}),
        ("x = self._ledfx.devices.get(i)", EffectHost, {}),
        ("x = self._ledfx.colors.get_all(merged=False)", EffectHost, {}),
        ("x = self._ledfx.config_dir\nx = self._ledfx.audio", EffectHost, {}),
        ("self._ledfx.audio.subscribe(f)", EffectHost, {}),
        ("x = self._ledfx.__class__", EffectHost, {}),
        (
            "self._ledfx = ledfx\nself._config = c\nx = self._virtual.name",
            EffectHost,
            {},
        ),
        # not counted: private state no other component owns
        (
            "x = device._destination\nx = self.game._stack\nx = T._fields",
            DeviceHost,
            {},
        ),
    ],
)
def test_rules(source: str, host: type, expected: dict[str, int]) -> None:
    assert violations(source, host) == expected


def test_the_allowed_members_come_from_the_protocols() -> None:
    assert host_members(DeviceHost) == {
        "loop",
        "thread_executor",
        "events",
        "preview_sampler",
        "config",
        "virtuals",
    }
    assert lookup_members(DeviceHost, "virtuals") == {"get", "values", "__iter__"}
    assert lookup_members(EffectHost, "devices") == {"get"}
    assert lookup_members(EffectHost, "loop") is None


def test_not_plugins_exist() -> None:
    for rel, classes in NOT_PLUGINS.items():
        tree = ast.parse((ROOT / rel).read_text("utf-8"))
        defined = {s.name for s in tree.body if isinstance(s, ast.ClassDef)}
        assert set(classes) - defined == set(), rel


def test_no_new_violations() -> None:
    allowed = load_allowlist()
    new = {k: n for k, n in scan().items() if n > allowed.get(k, 0)}
    assert new == {}, (
        "A device or effect used the core beyond its host "
        "(ledfx/plugin_host.py); ask the owning manager instead"
    )


def test_allowlist_is_not_stale() -> None:
    current = scan()
    stale = {k: n for k, n in load_allowlist().items() if current.get(k, 0) < n}
    assert stale == {}, (
        "Violations were removed: lower or delete their lines in "
        "tests/plugin_host_boundary_allowlist.txt (see "
        "`uv run python -m tests.test_plugin_host_boundary`)"
    )


def test_every_entry_names_the_step_that_removes_it() -> None:
    lines = ALLOWLIST.read_text("utf-8").splitlines()
    unnamed = [line for line in lines if line.strip() and not STEP_COMMENT.search(line)]
    assert unnamed == []


if __name__ == "__main__":
    for key, count in scan().items():
        print(f"{key}:{count}")
