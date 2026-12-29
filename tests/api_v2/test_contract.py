"""Contract tests: a running LedFx answers every v2 operation as its OpenAPI
spec says: no 500s, bodies match their schemas, and every status it
returns is documented.

They run against a LedFx of their own: they change its settings to anything
the spec allows (a brightness of 0, say), which must not reach another test.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
import requests
import schemathesis
from hypothesis import assume, settings
from schemathesis.checks import not_a_server_error
from schemathesis.specs.openapi.checks import (
    response_schema_conformance,
    status_code_conformance,
)

from tests.test_utilities.running_ledfx import start_ledfx
from tests.test_utilities.test_utils import TEST_CONFIG_DIR

if TYPE_CHECKING:
    from schemathesis.specs.openapi.schemas import OpenApiCase

# These restart LedFx, and import_config gives it another port and
# devices. test_config_routes.py checks their answers against the spec.
RESTARTING = ["import_config", "reset_config"]

# These stop LedFx. test_system_routes.py checks their answers.
STOPPING = ["shut_down", "restart"]

# These reach for any address that schemathesis makes up. test_images_routes.py
# has them, with a stand-in for the web.
DOWNLOADING = ["refresh_cached_image"]

# These connect to any address that schemathesis makes up. test_hubs_routes.py and
# test_pairing_routes.py have them, with servers of their own.
CONNECTING = ["create_hub", "start_pairing"]

# aiohttp refuses a longer URL before any route sees it. A src may have 2048
# characters, for the long URLs there are; those are ASCII, and schemathesis
# also tries characters that take twelve in a URL.
MAX_URL_LENGTH = 8000

# schemathesis.check is typed as returning a function or a check class; these
# three are functions.
CHECKS = cast(
    "list[schemathesis.CheckFunction]",
    [not_a_server_error, response_schema_conformance, status_code_conformance],
)


def _fetch_spec(base_url: str) -> dict[str, object]:
    response = requests.get(f"{base_url}/api/v2/openapi.json", timeout=10)
    assert response.status_code == 200, response.text
    spec: dict[str, object] = response.json()
    return spec


@pytest.fixture(scope="module")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Where these tests' own LedFx answers. Its log is put beside the shared
    one's, where CI uploads it."""
    ledfx = start_ledfx(tmp_path_factory.mktemp("contract"))
    yield f"http://127.0.0.1:{ledfx.port}"
    ledfx.kill()
    log = Path(TEST_CONFIG_DIR) / "ledfx-contract.log"
    log.write_text(ledfx.log(), encoding="utf-8")


@pytest.fixture(scope="module")
def session() -> Iterator[requests.Session]:
    """Keeps its connection to LedFx for the next request. With a new one for each of
    the 1200, Windows can choose a port again that it still keeps for a closed one,
    and refuses to connect (WinError 10048)."""
    with requests.Session() as session:
        yield session


@pytest.fixture(scope="module")
def live_v2_schema(base_url: str) -> schemathesis.BaseSchema:
    # The coverage phase sends ~30,000 requests for the schema-heavy effect
    # routes (about 50 s on manager-clients); fuzzing finds the same server
    # errors, schema mismatches and undocumented statuses in a few seconds.
    # A 503 says that this LedFx lacks a feature (Sendspin on Python 3.11). The
    # spec still has to document it, or status_code_conformance fails.
    config = schemathesis.config.SchemathesisConfig.from_dict(
        {
            "phases": {"coverage": {"enabled": False}},
            "checks": {
                "not_a_server_error": {"expected-statuses": ["2XX", "4XX", 503]}
            },
        }
    )
    return schemathesis.openapi.from_dict(_fetch_spec(base_url), config=config)


# Lazy: the spec is fetched when the test runs, not at collection. The exclusion
# belongs here: this schema's filters replace those of the fixture's.
schema = schemathesis.pytest.from_fixture("live_v2_schema").exclude(
    operation_id=[*RESTARTING, *STOPPING, *DOWNLOADING, *CONNECTING]
)


# aiohttp's own limit for a request line. It answers a longer one with a 400,
# before any route sees it.
LONGEST_REQUEST_LINE = 8190


def _request_line(case: "OpenApiCase", base_url: str) -> str:
    request = requests.Request(**case.as_transport_kwargs(base_url=base_url)).prepare()
    return f"{request.method} {request.path_url} HTTP/1.1"


@pytest.mark.timeout(180)
@schema.parametrize()
@settings(max_examples=5, deadline=None, derandomize=True, database=None)
def test_v2_contract(
    case: "OpenApiCase", base_url: str, session: requests.Session
) -> None:
    # A query value that can be repeated can make one too long.
    assume(len(_request_line(case, base_url)) <= LONGEST_REQUEST_LINE)
    response = case.call(base_url=base_url, session=session)
    assume(len(str(response.request.url)) < MAX_URL_LENGTH)
    case.validate_response(response, checks=CHECKS)
