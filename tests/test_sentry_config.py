import json
import logging
from collections.abc import Iterator

import pytest
import sentry_sdk
import sentry_sdk.client
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from ledfx.sentry_config import setup_sentry


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[object]]:
    """Run setup_sentry, recording events instead of sending them."""
    events: list[object] = []

    class Recorder(Transport):
        def capture_envelope(self, envelope: Envelope) -> None:
            if (event := envelope.get_event()) is not None:
                events.append(event)

    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(sentry_sdk.client, "make_transport", Recorder)
    setup_sentry()
    yield events
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


@pytest.mark.parametrize("error", [ConnectionResetError, ConnectionAbortedError])
def test_client_disconnects_are_not_sent(
    sent: list[object], error: type[OSError]
) -> None:
    try:
        raise error("peer went away")
    except error:
        logging.getLogger("ledfx.core").exception("Exception in core event loop")
    sentry_sdk.capture_exception(error("peer went away"))
    assert sent == []


def test_other_errors_are_still_sent(sent: list[object]) -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("ledfx.core").exception("Exception in core event loop")
    assert len(sent) == 1


SECRET = "5ec2e7"


async def test_a_report_holds_nothing_secret_of_the_request(
    sent: list[object],
) -> None:
    async def handler(_request: web.Request) -> web.Response:
        logging.getLogger("ledfx.api").error("Could not open it")
        return web.Response()

    app = web.Application()
    app.router.add_get("/api/assets/download", handler)
    async with TestClient(TestServer(app)) as client:
        await client.get(
            "/api/assets/download",
            params={"path": f"http://me:{SECRET}@ha.local/a.png"},
            headers={
                "Origin": f"http://me:{SECRET}@ha.local",
                "Referer": f"http://ha.local/?token={SECRET}",
            },
        )
        url = str(client.make_url("/api/assets/download"))

    [event] = sent
    assert isinstance(event, dict)
    assert event["request"] == {"method": "GET", "url": url}
    assert SECRET not in json.dumps(event, default=str)


def test_a_report_holds_nothing_a_library_adds_to_a_record(
    sent: list[object],
) -> None:
    log = logging.getLogger("a.library")
    log.warning("Slow", extra={"peer": SECRET})
    log.error("Failed", extra={"peer": SECRET})

    [event] = sent
    text = json.dumps(event, default=str)
    assert "Slow" in text
    assert "Failed" in text
    assert SECRET not in text
