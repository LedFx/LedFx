"""Validate a config tree, quarantining the smallest invalid piece at a time."""

import copy
from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)
Quarantine = Callable[[str, object, list[str]], None]
Loc = tuple[int | str, ...]
_MISSING = object()
MAX_REPAIRS = 1000
# The error type for a list item to drop on its own (a virtual's segment).
MALFORMED_ENTRY = "malformed_entry"
# These errors mean that the failing value is an entry of its list: it should
# have been a model or dict, or its validator says so.
_ENTRY_ERRORS = frozenset({"missing", "model_type", "dict_type", MALFORMED_ENTRY})


def _get(container: object, key: int | str) -> object:
    if (
        isinstance(container, list)
        and isinstance(key, int)
        and 0 <= key < len(container)
    ):
        return container[key]
    if isinstance(container, dict) and key in container:
        return container[key]
    return _MISSING


def _pop_at(data: object, loc: Loc, entry: bool) -> tuple[Loc, object]:
    """Pop the deepest existing container item on loc; return (path, value).

    A list item is popped on its own only when it is an entry (entry: the error
    is one of _ENTRY_ERRORS), so the other entries survive. Any other list item
    resets the whole enclosing field to its default instead: popping it would
    shift the list (a melbank frequency list would lose a band).
    """
    node = data
    trail: list[tuple[object, int | str]] = []
    for key in loc:
        child = _get(node, key)
        if child is _MISSING:
            break
        trail.append((node, key))
        node = child
    if not entry:
        while len(trail) > 1 and isinstance(trail[-1][0], list):
            trail.pop()
    if not trail:
        return (), _MISSING
    container, key = trail[-1]
    path = tuple(k for _, k in trail)
    if isinstance(container, list) and isinstance(key, int):
        return path, container.pop(key)
    if isinstance(container, dict):
        return path, container.pop(key)
    return (), _MISSING


def _restore(value: object, rel: Loc, item: object) -> None:
    """Undo an earlier _pop_at inside value (rel is relative to value)."""
    node = value
    for key in rel[:-1]:
        node = _get(node, key)
    last = rel[-1]
    if isinstance(node, list) and isinstance(last, int):
        node.insert(last, item)
    elif isinstance(node, dict):
        node[last] = item


def lenient_validate(
    model: type[M], data: dict[str, object], path: str, quarantine: Quarantine
) -> M | None:
    """Validate data. For each error, remove the offending value (the field then
    falls back to its default) and quarantine it; a missing required field
    escalates to its parent. Returns None when the whole object is unusable.

    Records are written once validation settles, and a later removal that contains
    an earlier one replaces it, so each bad value is quarantined exactly once.
    """
    work = copy.deepcopy(data)
    prefix: list[str] = path.split(".") if path else []
    records: list[tuple[Loc, object, list[str]]] = []
    for _ in range(MAX_REPAIRS):
        try:
            result = model.model_validate(work)
        except ValidationError as err:
            errors = err.errors(include_url=False)
            failed = errors[:1]
            if failed[0]["type"] == MALFORMED_ENTRY:
                # The malformed entries of that list go in one pass, the last
                # first, so that each is still at its own index. Those of other
                # lists wait: an error before them may shift the path to them.
                in_list = failed[0]["loc"][:-1]
                failed = [
                    error
                    for error in reversed(errors)
                    if error["type"] == MALFORMED_ENTRY and error["loc"][:-1] == in_list
                ]
            for error in failed:
                loc: Loc = tuple(error["loc"])
                if error["type"] == "missing":
                    loc = loc[:-1]
                removed_at, value = _pop_at(work, loc, error["type"] in _ENTRY_ERRORS)
                if value is _MISSING:
                    # What was removed before can be why nothing fits now.
                    earlier = [reason for r in records for reason in r[2]]
                    quarantine(path, data, [*earlier, *(e["msg"] for e in errors)])
                    return None
                # Strictly inside: an equal path is a different item shifted into place.
                inside = [
                    r
                    for r in records
                    if len(r[0]) > len(removed_at)
                    and r[0][: len(removed_at)] == removed_at
                ]
                for sub_at, sub_value, _ in reversed(inside):
                    # Quarantine the escalated value whole, as it was on disk.
                    _restore(value, sub_at[len(removed_at) :], sub_value)
                records = [r for r in records if r not in inside]
                records.append(
                    (
                        removed_at,
                        value,
                        [f"{'.'.join(map(str, error['loc']))}: {error['msg']}"],
                    )
                )
            continue
        for removed_at, value, reasons in records:
            quarantine(".".join(str(k) for k in [*prefix, *removed_at]), value, reasons)
        return result
    quarantine(path, data, ["too many invalid values"])
    return None
