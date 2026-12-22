"""Devices-core ratchet: device code never reaches the core.

Devices receive a DeviceContext (ledfx/devices/context.py), not the core.
An AST walk over ledfx/devices/** finds every use of the core by name
(CORE_NAMES of boundary_scan): an attribute (``self._ledfx``,
``device._core``), a variable or a parameter. Comments, strings and imports
of the ledfx package do not count. MAY_USE_THE_CORE names the two classes
that are skipped. Their lines are read from the AST, so moving a class does
not break the test.

There is no allowlist: a new use fails. A device that needs more of the
core gets it as a DeviceContext member.
"""

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.test_utilities.boundary_scan import CORE_NAMES, ROOT, python_files

DEVICES_DIR = ROOT / "ledfx" / "devices"
MANAGER_MODULE = "ledfx/devices/__init__.py"
# module -> the class in it that works with the core.
MAY_USE_THE_CORE = {
    MANAGER_MODULE: "DeviceManager",  # a manager, built with the core
    # Reads the settings a device may see, for its DeviceContext
    "ledfx/devices/context.py": "CoreSettings",
}


@dataclass(frozen=True, order=True)
class CoreUse:
    """A use of the core in device code, ordered by path and line."""

    path: str
    line: int
    code: str


def class_lines(tree: ast.Module, class_name: str) -> range:
    """The lines of the module-level class class_name, or an empty range."""
    for statement in tree.body:
        if isinstance(statement, ast.ClassDef) and statement.name == class_name:
            end = statement.end_lineno or statement.lineno
            return range(statement.lineno, end + 1)
    return range(0)


def names_the_core(node: ast.AST) -> bool:
    """Is node a use of the core: an attribute, a name or a parameter that is
    called as the core is?"""
    if isinstance(node, ast.Attribute):
        return node.attr in CORE_NAMES
    if isinstance(node, ast.Name):
        return node.id in CORE_NAMES
    if isinstance(node, ast.arg):
        return node.arg in CORE_NAMES
    return False


def core_uses(path: str, source: str) -> list[CoreUse]:
    """Every use of the core in source, outside the class that may."""
    tree = ast.parse(source)
    skipped = class_lines(tree, MAY_USE_THE_CORE.get(path, ""))
    lines = source.splitlines()
    found: list[CoreUse] = []
    for node in ast.walk(tree):
        if not names_the_core(node):
            continue
        line = getattr(node, "lineno", 0)
        if line in skipped:
            continue
        found.append(CoreUse(path, line, lines[line - 1].strip()))
    return sorted(found)


def scan(directory: Path) -> list[CoreUse]:
    """Every use of the core in the Python files under directory."""
    found: list[CoreUse] = []
    for file in python_files(directory):
        path = file.relative_to(ROOT).as_posix()
        found.extend(core_uses(path, file.read_text("utf-8")))
    return found


@pytest.mark.parametrize(
    ("source", "uses"),
    [
        ("self._ledfx.loop.call_soon(f)", 1),
        ("x = device._ledfx", 1),
        ("def __init__(self, ledfx, config): pass", 1),
        ("events = ledfx.events", 1),
        ("def __init__(self, core): pass", 1),
        ("events = self._core.events", 1),
        ("events = self.ledfx.events", 1),
        # Not the core: the package, its modules, strings and comments.
        ("import ledfx.utils\nfrom ledfx.events import Event", 0),
        ("x = ledfx_senders.E131Sender  # self._ledfx", 0),
        ('message = "self._ledfx"', 0),
        ("self._context.loop.call_soon(f)", 0),
    ],
)
def test_what_counts_as_a_use_of_the_core(source: str, uses: int) -> None:
    assert len(core_uses("ledfx/devices/example.py", source)) == uses


def test_the_device_manager_is_skipped_and_nothing_else() -> None:
    source = (
        "class Device:\n"
        "    def f(self):\n"
        "        return self._ledfx\n"
        "class DeviceManager:\n"
        "    def g(self):\n"
        "        return self._ledfx\n"
    )
    uses = core_uses(MANAGER_MODULE, source)
    assert [use.line for use in uses] == [3]
    assert len(core_uses("ledfx/devices/other.py", source)) == 2


@pytest.mark.parametrize(("module", "class_name"), MAY_USE_THE_CORE.items())
def test_a_class_that_may_use_the_core_is_where_the_test_looks(
    module: str, class_name: str
) -> None:
    tree = ast.parse((ROOT / module).read_text("utf-8"))
    assert len(class_lines(tree, class_name)) > 0


def test_devices_do_not_reach_the_core() -> None:
    assert scan(DEVICES_DIR) == [], (
        "Device code used the core; give it what it needs through "
        "DeviceContext (ledfx/devices/context.py)"
    )
