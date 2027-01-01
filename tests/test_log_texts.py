"""Each text that LedFx logs stands in its code as it is, and its values beside it.

ledfx.log.json keeps the two apart, and a support package shows the text to everybody
(ledfx.log_records). A name that is already in the text would be shown with it."""

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import TypeGuard

import pytest

LEDFX = Path(__file__).parents[1] / "ledfx"
LEVELS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal"}
# What else one may do with a logger.
HARMLESS = {
    "addFilter",
    "addHandler",
    "getEffectiveLevel",
    "handlers",
    "isEnabledFor",
    "manager",
    "removeFilter",
    "removeHandler",
    "setLevel",
}


def _is_get_logger(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and ast.unparse(node.func).endswith("getLogger")


def _is_text(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _first(call: ast.Call, place: int = 0) -> ast.expr | None:
    named = [one.value for one in call.keywords if one.arg == "msg"]
    return call.args[place] if len(call.args) > place else next(iter(named), None)


def problems(source: str) -> Iterator[str]:
    """Where source logs a text that is put together, or lets go of a logger, so that
    nobody can see here what is logged with it."""
    tree = ast.parse(source)
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    loggers = {"_LOGGER", "logger"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_get_logger(node.value):
            loggers |= {ast.unparse(target) for target in node.targets}

    def is_logger(node: ast.AST) -> TypeGuard[ast.expr]:
        return (
            isinstance(node, (ast.Name, ast.Attribute, ast.Call))
            and (_is_get_logger(node) or ast.unparse(node) in loggers | {"logging"})
            and not isinstance(getattr(node, "ctx", None), ast.Store)
        )

    for node in ast.walk(tree):
        parent = parents.get(node)
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func).endswith("Said")
            and not _is_text(_first(node))
        ):
            yield f"{node.lineno}: {ast.unparse(node)}"
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func) == "VersionText"
            and "version" not in ast.unparse(node.args[0]).lower()
        ):
            # A support package shows it. "7.5.2016" can be the name of a light.
            yield f"{node.lineno}: {ast.unparse(node)} is no version"
        if not is_logger(node):
            continue
        if not isinstance(parent, ast.Attribute):
            is_kept = isinstance(
                parent, (ast.Assign, ast.AnnAssign)
            ) and _is_get_logger(node)
            if not is_kept and not isinstance(parent, ast.Import):
                yield f"{node.lineno}: a logger that is handed on"
            continue
        if parent.attr not in LEVELS | {"log"}:
            if ast.unparse(node) != "logging" and parent.attr not in HARMLESS:
                yield f"{node.lineno}: {ast.unparse(parent)}"
            continue
        call = parents.get(parent)
        if not isinstance(call, ast.Call) or call.func is not parent:
            yield f"{node.lineno}: {ast.unparse(parent)} is handed on"
        elif not _is_text(_first(call, 1 if parent.attr == "log" else 0)):
            yield f"{node.lineno}: {ast.unparse(call)}"


@pytest.mark.parametrize(
    "path", sorted(LEDFX.rglob("*.py")), ids=lambda path: str(path.relative_to(LEDFX))
)
def test_no_text_is_put_together_before_it_is_logged(path: Path) -> None:
    found = list(problems(path.read_text(encoding="utf-8")))
    assert not found, "Log a text as it is, and its values after it: ('Light %s', name)"


@pytest.mark.parametrize(
    "line",
    [
        "_LOGGER.info(message)",
        "_LOGGER.info(f'Light {name}')",
        "_LOGGER.info('Light ' + name)",
        "_LOGGER.info('Light %s' % name)",
        "_LOGGER.info('Light {}'.format(name))",
        "_LOGGER.info(msg=message)",
        "_LOGGER.log(level, message)",
        "_LOGGER.info(str(error))",
        "_LOGGER.info('a' if x else name)",
        "logging.info(message)",
        "logging.getLogger(__name__).warning(message)",
        "run(_LOGGER.info, message)",
        "run(_LOGGER, message)",
        "say = _LOGGER.info",
        "tell = _LOGGER",
        "def log():\n    return _LOGGER",
        "getattr(_LOGGER, level)(message)",
        "_LOGGER.handle(record)",
        "log = logging.getLogger('a')\nlog.info(message)",
        "self._log = logging.getLogger('a')\nself._log.info(message)",
        "def _log(text):\n    _LOGGER.info(text)",
        "Said(f'cannot send: {error}')",
        "Said(text, error)",
        "VersionText(name)",
    ],
)
def test_it_finds(line: str) -> None:
    assert list(problems(line))


@pytest.mark.parametrize(
    "line",
    [
        "_LOGGER = logging.getLogger(__name__)",
        "_LOGGER.info('Light %s', name)",
        "_LOGGER.info('one text ' 'in two parts')",
        "_LOGGER.log(level, 'Light %s', name, exc_info=error)",
        "_LOGGER.warning('%s', Said('cannot send: %s', error))",
        "logging.getLogger('PIL').setLevel(logging.WARNING)",
        "_LOGGER.info('Now %s', VersionText(package.version))",
        "if _LOGGER.isEnabledFor(logging.DEBUG): pass",
    ],
)
def test_it_lets_pass(line: str) -> None:
    assert not list(problems(line))


# Each of these has a log_name: "Kitchen (dev_7k2m9x4qwe)". The id stays when somebody
# renames it, and finds it when another has its name by now.
WITH_A_LOG_NAME = {"self", "device", "other", "virtual", "wled", "integration"}


def _bare_names(source: str) -> Iterator[str]:
    """Where source logs only the name of a device, a virtual or an integration."""
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in LEVELS | {"log"}
            and ast.unparse(node.func.value) == "_LOGGER"
        ):
            for value in node.args:
                if ast.unparse(value) in {f"{one}.name" for one in WITH_A_LOG_NAME}:
                    yield f"{node.lineno}: {ast.unparse(node)}"


@pytest.mark.parametrize(
    "path",
    [
        *sorted((LEDFX / "devices").rglob("*.py")),
        *sorted((LEDFX / "integrations").rglob("*.py")),
        LEDFX / "found.py",
        LEDFX / "virtuals.py",
    ],
    ids=lambda path: str(path.relative_to(LEDFX)),
)
def test_what_has_an_id_is_logged_with_it(path: Path) -> None:
    assert not list(_bare_names(path.read_text(encoding="utf-8"))), "Use log_name"


def test_it_finds_a_bare_name() -> None:
    assert list(_bare_names("_LOGGER.info('Device %s is off', self.name)"))
    assert not list(_bare_names("_LOGGER.info('Device %s is off', self.log_name)"))
