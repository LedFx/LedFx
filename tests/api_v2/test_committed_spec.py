"""openapi/ledfx-v2.json is the spec this code builds.

Only the canonical environment sets LEDFX_CANONICAL_SPEC=1: Linux, Python
3.12, every extra (the CI openapi job). Elsewhere optional plugins may be
missing, and the build is then a subset of the committed spec.
"""

import gzip
import json
import os
from pathlib import Path

import pytest

from ledfx.api.v2.core.registry import build_standalone_spec
from tests.catalogue import COMMAND, as_file, catalogue

ROOT = Path(__file__).resolve().parents[2]
COMMITTED = ROOT / "openapi" / "ledfx-v2.json"
CATALOGUE = ROOT / "ledfx" / "translations" / "en.json"

canonical_only = pytest.mark.skipif(
    os.environ.get("LEDFX_CANONICAL_SPEC") != "1",
    reason="the committed spec is generated on Linux, Python 3.12, all extras "
    "(the CI openapi job sets LEDFX_CANONICAL_SPEC=1)",
)


@canonical_only
def test_committed_spec_is_current() -> None:
    committed = json.loads(COMMITTED.read_text(encoding="utf-8"))
    built = json.loads(json.dumps(build_standalone_spec()))
    assert built == committed, (
        "openapi/ledfx-v2.json is stale: run "
        "`uv run ledfx --dump-openapi openapi/ledfx-v2.json` "
        "(Linux, Python 3.12, uv sync --all-extras --dev). "
        "info.version is API_VERSION in ledfx/api/v2/core/app.py: bump it by hand "
        "when the contract changes."
    )


def test_v2_calls_a_venue_a_pad_set() -> None:
    """v1 and config.json have the old word, and v2 must not take it over."""
    for name in ("ledfx-v2.json", "ledfx-v2-asyncapi.json"):
        assert "venue" not in COMMITTED.with_name(name).read_text("utf-8").lower()


@canonical_only
def test_committed_catalogue_is_current() -> None:
    """As text, so that a merge by lines can't leave a key in it twice."""
    committed = CATALOGUE.read_text(encoding="utf-8")
    assert committed == as_file(catalogue()), f"{CATALOGUE} is stale: run `{COMMAND}`"


# The spec-size budget, on the gzipped file: about 60% of the file is
# indentation, which says nothing about duplicated components. History, on
# the indented size: 800 KB with the virtuals routes (367 KB measured), 1.3 MB
# with the effect routes (1.11 MB, 36 KB gzipped, with the tools routes), 1 MB
# once PATCH bodies reused what they leave unchanged (#2025; 823 KB, 32 KB
# gzipped). Moved to the gzipped size, at twice the measured size rounded up to
# the next 10 KB, once requests and responses share one component per model
# (#2039): 543 KB measured, 28 KB gzipped. Raised by the same rule with the
# scenes routes, once devices, settings, jobs and presets were in too: 60 KB
# measured, no model under two names. Raised by the same rule once v2 had nearly
# all of 3.0.0 (190 routes, bridges and discovery among them): 121 KB measured,
# no model under two names. Raise it deliberately, with the reason in the PR.
SPEC_BUDGET_GZIPPED_BYTES = 250_000


def test_committed_spec_size_within_budget() -> None:
    size = len(gzip.compress(COMMITTED.read_bytes(), compresslevel=9, mtime=0))
    assert size <= SPEC_BUDGET_GZIPPED_BYTES, (
        f"openapi/ledfx-v2.json is {size} bytes gzipped, over the "
        f"{SPEC_BUDGET_GZIPPED_BYTES}-byte budget; check for duplicated components "
        "before raising it"
    )
