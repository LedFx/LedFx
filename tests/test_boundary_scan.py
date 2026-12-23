import ast
from pathlib import Path

import pytest

from tests.test_utilities.boundary_scan import (
    ROOT,
    SRC_DIR,
    count_violations,
    load_allowlist,
    names_bound_in,
    new_violations,
    python_files,
    stale_entries,
    through_core_config,
    writes_in_scope,
    writes_through,
)


def test_an_allowlist_skips_comments_and_blank_lines(tmp_path: Path) -> None:
    allowlist = tmp_path / "allowlist.txt"
    allowlist.write_text("a.py:rule:2  # why\n\n# a note\nb.py:other:1\n", "utf-8")
    assert load_allowlist(allowlist) == {"a.py:rule": 2, "b.py:other": 1}


def test_new_violations_are_counts_above_the_allowlist() -> None:
    current = {"a.py:rule": 3, "b.py:rule": 1, "c.py:rule": 1}
    allowed = {"a.py:rule": 2, "b.py:rule": 1}
    assert new_violations(current, allowed) == {"a.py:rule": 3, "c.py:rule": 1}


def test_stale_entries_are_allowlist_counts_above_the_scan() -> None:
    current = {"a.py:rule": 1, "b.py:rule": 2}
    allowed = {"a.py:rule": 2, "b.py:rule": 2, "c.py:rule": 1}
    assert stale_entries(current, allowed) == {"a.py:rule": 2, "c.py:rule": 1}


def test_python_files_lists_every_python_file_in_path_order() -> None:
    files = python_files(SRC_DIR)
    assert files == sorted(files)
    assert ROOT / "ledfx" / "loop_thread.py" in files
    assert ROOT / "ledfx" / "api" / "v2" / "__init__.py" in files
    assert all(path.suffix == ".py" for path in files)


def test_count_violations_keys_each_rule_by_the_files_path() -> None:
    loop_thread = ROOT / "ledfx" / "loop_thread.py"
    package = ROOT / "ledfx" / "__init__.py"
    sources_seen: dict[str, str] = {}

    def violations_in_file(path: str, source: str) -> dict[str, int]:
        sources_seen[path] = source
        if path == "ledfx/loop_thread.py":
            return {"rule-b": 1, "rule-a": 2}
        return {}

    assert count_violations([loop_thread, package], violations_in_file) == {
        "ledfx/loop_thread.py:rule-a": 2,
        "ledfx/loop_thread.py:rule-b": 1,
    }
    assert sources_seen == {
        "ledfx/loop_thread.py": loop_thread.read_text("utf-8"),
        "ledfx/__init__.py": package.read_text("utf-8"),
    }


def test_names_bound_in_excludes_nested_scopes() -> None:
    tree = ast.parse(
        "def f(a, /, b, *args, c, **kwargs):\n"
        " x: T\n"
        " y: T = other\n"
        " import pkg.mod\n"
        " from pkg import thing as z\n"
        " class C: local = 1\n"
        " def g(p): inner = 1\n"
        " [i for i in items]\n"
    )
    assert names_bound_in(tree.body[0]) == {
        "a",
        "b",
        "args",
        "c",
        "kwargs",
        "x",
        "y",
        "pkg",
        "z",
        "C",
        "g",
    }


def test_writes_in_scope_counts_defaults_but_not_the_function_body() -> None:
    tree = ast.parse("c.x = 1\ndef f(c=c.pop()):\n c.clear()")
    assert writes_in_scope(tree, through_core_config, frozenset({"c"})) == 2


@pytest.mark.parametrize(
    "binding",
    [
        "c = other",
        "c: Other = other",
        "c: Other",
        "class c: pass",
        "def c(): pass",
        "import other as c",
        "try: pass\n  except E as c: pass",
        "match x:\n   case [c]: pass",
        "match x:\n   case [*c]: pass",
        "match x:\n   case {**c}: pass",
    ],
)
def test_a_local_binding_shadows_an_outer_alias(binding: str) -> None:
    tree = ast.parse(f"def f():\n c = core.config\n def g():\n  {binding}\n  c.x = 1")
    assert writes_through(tree, through_core_config) == 0


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("c = core.config\nc.x = 1", 1),
        ("def f():\n c: Config = core.config\n def g():\n  d = c.x\n  d.clear()", 1),
        ("def f():\n c = core.config\n def g(c):\n  c.x = 1", 0),
        ("def f():\n def g():\n  c = core.config\n c.x = 1", 0),
        ("c = core.config\nlambda c: c.clear()", 0),
        ("class C:\n c = core.config\n def m(self): c.x = 1", 0),
        ("c = core.config\nclass C:\n c = other\n c.x = 1\n def m(self): c.x = 2", 1),
        ("c = core.config\n[c.append(1) for c in other]", 0),
        ("c = core.config\n[c.append(1) for c in c.items]", 1),
        ("c = core.config\n[c.append(1) for c in c.pop()]", 1),
        ("class C:\n c = core.config\n[d.clear() for d in c.items]", 0),
        ("class C:\n c = core.config\n [d.clear() for d in c.items]", 1),
        ("[c.clear() for c in other for other in core.config]", 0),
    ],
)
def test_writes_through(source: str, expected: int) -> None:
    assert writes_through(ast.parse(source), through_core_config) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("cfg.clear()", 1),
        ("cfg = cfg; (cfg := {}); cfg.clear()", 0),
        ("d = core.config; cfg = d; cfg.clear()", 1),
        ("cfg = cfg.virtuals; cfg.clear()", 1),
        ("cfg = other; cfg.clear()", 0),
        ("del cfg; cfg.clear()", 0),
        ("cfg = cfg.virtuals; y = cfg; y.clear()", 1),
        ("cfg = other; y = cfg.virtuals; y.clear()", 0),
        ("cfg = core.config; cfg = other; y = cfg; y.clear()", 0),
    ],
)
def test_nonlocal_rebinding(body: str, expected: int) -> None:
    tree = ast.parse(
        f"def f():\n cfg = core.config\n def g():\n  nonlocal cfg\n  {body}"
    )
    assert writes_through(tree, through_core_config) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("c.x = 1", 1),
        ("c = c.virtuals; c.clear()", 1),
        ("c = other; c.clear()", 0),
    ],
)
def test_global_uses_module_aliases(body: str, expected: int) -> None:
    tree = ast.parse(
        f"c = core.config\ndef f():\n c = other\n def g():\n  global c\n  {body}"
    )
    assert writes_through(tree, through_core_config) == expected


def test_comprehension_walrus_binds_in_enclosing_scope() -> None:
    tree = ast.parse("[(c := x) for x in items]")
    comp = next(node for node in ast.walk(tree) if isinstance(node, ast.ListComp))
    assert names_bound_in(tree) == {"c"}
    assert names_bound_in(comp) == {"x"}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def f():\n c = core.config\n def g():\n  global c\n  c.x = 1", 0),
        (
            "def f():\n global c\n c = core.config\n def g(): global c; c.clear()\n g()",
            1,
        ),
        ("def f():\n c = core.config\n def g(): global c; c.clear()", 0),
        (
            "c = core.config\ndef f():\n global c\n c = {}\n def g(): global c; c.clear()",
            0,
        ),
        ("(c := core.config); c.clear()", 0),
        ("def f():\n c = other\n def g(c): c.x = 1", 0),
        (
            (
                "def f():\n c = core.config.virtuals\n"
                " return [c.clear() for _ in items if (c := c) is not None]"
            ),
            1,
        ),
        ("c = core.config\ndef f(): return [c.clear() for _ in items if (c := 1)]", 0),
        (
            "c = core.config\ndef f(): return [[c.clear() for _ in b if (c := 1)] for b in a]",
            0,
        ),
        (
            "c = core.config\ndef f():\n def g(): return [1 for _ in items if (c := 1)]\n c.clear()",
            1,
        ),
    ],
)
def test_nested_bindings(source: str, expected: int) -> None:
    assert writes_through(ast.parse(source), through_core_config) == expected


@pytest.mark.parametrize(
    "binding",
    [
        "(c := {})",
        "[(c := {}) for x in items]",
        "[[(c := {}) for x in xs] for xs in items]",
        "del c",
        "c, _ = pair",
        "[_, *c] = items",
        "import pkg as c",
        "try: pass\n except E as c: pass",
        "def c(): pass",
        "class c: pass",
        "match item:\n  case [c]: pass",
        "with manager as c: pass",
        "c += other",
    ],
)
def test_every_declared_binding_must_preserve_the_alias(binding: str) -> None:
    tree = ast.parse(
        f"c = core.config\ndef f():\n global c\n c = c\n {binding}\n c.clear()"
    )
    assert writes_through(tree, through_core_config) == 0


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("(c := c.items); c.clear()", 1),
        ("[(c := c) for x in items]; c.clear()", 1),
        ("d = core.config; c = d; c.clear()", 1),
        ("a = b; b = a; a.clear()", 1),
        ("b = {}; a = b; a.clear()", 0),
        ("c = {}; d = c; b = d; a = b; a.clear()", 0),
    ],
)
def test_declared_sources_use_resolved_aliases(body: str, expected: int) -> None:
    tree = ast.parse(f"a = b = c = core.config\ndef f():\n global a, b, c\n {body}")
    assert writes_through(tree, through_core_config) == expected
