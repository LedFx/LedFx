"""Every v1 operation is replaced by v2, left out on purpose, or known to be
missing. The list, and how to change it, is in v1_coverage.py."""

import re
from unittest.mock import MagicMock

import pytest
from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.v2.core.app import V2_PREFIX
from ledfx.http_manager import HttpServer
from tests.api_v2.docs_sections import DOC
from tests.api_v2.v1_coverage import (
    COVERAGE,
    MISSING,
    NotCarriedOver,
    ReplacedBy,
    by,
    missing,
    v2_operations,
    with_tables,
)

OPERATION = re.compile(r"(GET|POST|PUT|PATCH|DELETE) /[a-z][a-z0-9_/{}-]*")


def operations_served(app: web.Application) -> set[str]:
    """Every v1 operation app answers. A RestEndpoint is registered for each
    method, and answers 405 to those it has no function for."""
    operations: set[str] = set()
    for route in app.router.routes():
        path = route.resource.canonical if route.resource is not None else ""
        if not path.startswith("/api/") or path.startswith(f"{V2_PREFIX}/"):
            continue
        endpoint = getattr(route.handler, "__self__", None)
        if isinstance(endpoint, RestEndpoint) and not hasattr(
            endpoint, route.method.lower()
        ):
            continue
        operations.add(f"{route.method} {path}")
    return operations


def test_every_v1_operation_is_listed() -> None:
    server = HttpServer(MagicMock(loop=None), "127.0.0.1", 0, 0)
    served = operations_served(server.app)
    listed = set(COVERAGE)
    assert served - listed == set(), "add these to COVERAGE in v1_coverage.py"
    assert listed - served == set(), "v1 no longer serves these: take them out"


def test_the_missing_list_only_shrinks() -> None:
    not_covered = missing(v2_operations())
    assert len(not_covered) <= MISSING, (
        "v1 has something new that v2 does not cover, or v2 lost a route; "
        f"missing now: {sorted(not_covered)}"
    )
    assert len(not_covered) == MISSING, (
        f"v2 covers more of v1: lower MISSING to {len(not_covered)}"
    )


def test_entries_name_operations_and_reasons() -> None:
    """A misspelt v2 operation would count as missing for good."""
    for operation, entry in COVERAGE.items():
        if isinstance(entry, NotCarriedOver):
            assert entry.reason, operation
            continue
        assert entry.operations, operation
        for replacement in entry.operations:
            assert OPERATION.fullmatch(replacement), (
                f"{operation}: {replacement!r} is not an operation"
            )


def test_an_unlisted_v1_route_is_noticed() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.Response()

    app = web.Application()
    app.router.add_get("/api/new", handler)
    app.router.add_get("/api/v2/new", handler)
    app.router.add_get("/", handler)
    assert "GET /api/new" in operations_served(app)
    assert not {op for op in operations_served(app) if "/v2/" in op or op == "GET /"}


def test_missing_reads_the_v2_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = COVERAGE["PUT /api/effects"]
    assert isinstance(entry, ReplacedBy)
    built = v2_operations()
    assert "PUT /api/effects" not in missing(built)
    assert "PUT /api/effects" in missing(built - {entry.operations[0]})
    # Its v2 route is there, but does less.
    less = by("GET /system", lacks="The version")
    monkeypatch.setitem(COVERAGE, "GET /api/info", less)
    assert "GET /api/info" in missing(built)


def test_the_docs_show_the_same_coverage() -> None:
    doc = DOC.read_text(encoding="utf-8")
    assert doc == with_tables(doc), (
        "docs/api_v2.md is out of date: run `uv run python -m tests.api_v2.v1_coverage`"
    )
