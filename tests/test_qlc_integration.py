"""QLC+ integration connection lifecycle, with aiohttp mocked out."""

import asyncio
from collections.abc import Awaitable, Callable
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohttp import WSServerHandshakeError, web
from aiohttp.test_utils import TestServer

from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.integrations import Status
from ledfx.integrations.qlc import QLC, QLCWebsocketClient


def make_qlc() -> QLC:
    ledfx = MagicMock()
    ledfx.loop = asyncio.get_running_loop()
    return QLC(ledfx, QLC.Config(), False, None)


async def test_client_disconnect_closes_its_session() -> None:
    with patch("ledfx.integrations.qlc.aiohttp.ClientSession") as session_cls:
        session_cls.return_value.close = AsyncMock()
        client = QLCWebsocketClient(
            "http://127.0.0.1:9999/qlcplusWS", "x", connect_failed=MagicMock()
        )
    client.websocket = AsyncMock()

    await client.disconnect()

    client.websocket.close.assert_awaited_once()
    session_cls.return_value.close.assert_awaited_once()


@pytest.mark.parametrize("teardown", ["disconnect", "on_delete", "deactivate"])
async def test_teardown_disconnects_and_drops_the_client(teardown: str) -> None:
    integration = make_qlc()
    client = MagicMock(disconnect=AsyncMock())
    integration._client = client

    await getattr(integration, teardown)()

    client.disconnect.assert_awaited_once()
    assert integration._client is None
    assert integration.status == Status.DISCONNECTED


async def test_send_payload_without_a_client_is_a_noop() -> None:
    integration = make_qlc()
    await integration._send_payload({"1": 255})


async def test_client_connect_retries_after_a_handshake_error() -> None:
    websocket = MagicMock()
    with patch("ledfx.integrations.qlc.aiohttp.ClientSession") as session_cls:
        session_cls.return_value.ws_connect = AsyncMock(
            side_effect=[
                WSServerHandshakeError(
                    MagicMock(), (), message="Invalid response status"
                ),
                websocket,
            ]
        )
        client = QLCWebsocketClient(
            "http://127.0.0.1:9999/qlcplusWS", "x", connect_failed=MagicMock()
        )

    with patch("ledfx.integrations.qlc.asyncio.sleep", AsyncMock()):
        assert await client.connect() is True

    assert client.websocket is websocket
    assert session_cls.return_value.ws_connect.await_count == 2


async def test_unresolvable_host_warns_and_leaves_the_integration_disconnected(
    caplog: pytest.LogCaptureFixture,
) -> None:
    integration = make_qlc()
    integration._active = True  # as activate() leaves it
    integration._status = Status.CONNECTING
    failure = OutputNotReady("not-a-host did not resolve")

    with patch("ledfx.integrations.qlc.look_up", AsyncMock(side_effect=failure)):
        await integration.connect()

    assert integration.status == Status.DISCONNECTED
    assert integration._client is None
    assert [
        r.levelname for r in caplog.records if r.name == "ledfx.integrations.qlc"
    ] == ["WARNING"]


async def test_switched_off_before_it_began_to_connect_it_stays_off() -> None:
    """activate() only schedules connect(), and deactivate() runs at once."""
    integration = make_qlc()
    address = IPv4Address("127.0.0.1")
    with (
        patch("ledfx.integrations.qlc.look_up", AsyncMock(return_value=address)),
        patch("ledfx.integrations.qlc.QLCWebsocketClient") as client_cls,
    ):
        client_cls.return_value.connect = AsyncMock(return_value=True)
        await integration.activate()
        await integration.deactivate()
        for _ in range(10):
            await asyncio.sleep(0)

    client_cls.assert_not_called()
    assert integration.status == Status.DISCONNECTED


async def test_disconnect_during_a_widget_query_stops_the_query() -> None:
    integration = make_qlc()
    client = MagicMock(disconnect=AsyncMock())

    async def query(message: str) -> str:
        if message.endswith("getWidgetsList"):
            return "getWidgetsList|1|Fader|2|Button"
        await integration.disconnect()  # the integration is torn down mid-query
        return "getWidgetType|Slider"

    client.query = AsyncMock(side_effect=query)
    client.get_vc_json = AsyncMock(return_value=None)
    integration._client = client

    assert await integration.get_widgets() == []
    assert client.query.await_count == 2


async def test_disconnect_during_the_last_widget_query_returns_no_widgets() -> None:
    integration = make_qlc()
    client = MagicMock(disconnect=AsyncMock())

    async def query(message: str) -> str:
        if message.endswith("getWidgetsList"):
            return "getWidgetsList|116|8 Off"
        await integration.disconnect()  # torn down during the only type query
        return "getWidgetType|116|Button"

    client.query = AsyncMock(side_effect=query)
    client.get_vc_json = AsyncMock(return_value=None)
    integration._client = client

    assert await integration.get_widgets() == []


async def _not_found(_: web.Request) -> web.Response:
    return web.Response(status=404)


async def _html_page(_: web.Request) -> web.Response:
    return web.Response(text="<html></html>", content_type="text/html")


async def _never_answer(_: web.Request) -> web.Response:
    await asyncio.Event().wait()
    raise AssertionError("unreachable")


@pytest.mark.parametrize(
    "handler",
    [
        pytest.param(_not_found, id="404"),
        pytest.param(_html_page, id="html-200"),
        pytest.param(_never_answer, id="timeout"),
    ],
)
async def test_vc_json_is_none_when_qlc_serves_none(
    handler: Callable[[web.Request], Awaitable[web.Response]],
) -> None:
    # QLC+ 4 has no /vc.json; get_widgets then falls back to the websocket.
    app = web.Application()
    app.router.add_get("/vc.json", handler)
    real_timeout = aiohttp.ClientTimeout

    def short_timeout(total: float) -> aiohttp.ClientTimeout:
        return real_timeout(total=0.2)

    async with TestServer(app, host="127.0.0.1") as server:
        client = QLCWebsocketClient(
            "unused", f"127.0.0.1:{server.port}", connect_failed=MagicMock()
        )
        try:
            with patch.object(aiohttp, "ClientTimeout", short_timeout):
                assert await client.get_vc_json() is None
        finally:
            await client.session.close()


async def test_widget_type_reply_with_echoed_id_is_parsed() -> None:
    # Reply shapes captured from QLC+ 5.3.1, after query() drops "QLC+API|"
    integration = make_qlc()
    replies = {
        "QLC+API|getWidgetsList": "getWidgetsList|138|Frame 139|116|8 Off|142|Par Fade",
        "QLC+API|getWidgetType|138": "getWidgetType|138|Frame",
        "QLC+API|getWidgetType|116": "getWidgetType|116|Button",
        "QLC+API|getWidgetType|142": "getWidgetType|142|Slider",
    }
    integration._client = MagicMock(
        query=AsyncMock(side_effect=replies.get),
        get_vc_json=AsyncMock(return_value=None),
    )

    assert await integration.get_widgets() == [
        ("116", "Button", "8 Off"),
        ("142", "Slider", "Par Fade"),
    ]


async def test_translated_widget_types_are_recognised() -> None:
    # QLC+ 4 in German answered "getWidgetType|1|Knopf" / "|0|Rahmen"
    integration = make_qlc()
    replies = {
        "QLC+API|getWidgetsList": "getWidgetsList|0|Rahmen 1|1|Black|2|Dim|3|Beat",
        "QLC+API|getWidgetType|0": "getWidgetType|0|Rahmen",
        "QLC+API|getWidgetType|1": "getWidgetType|1|Knopf",
        "QLC+API|getWidgetType|2": "getWidgetType|2|Слайдер",
        "QLC+API|getWidgetType|3": "getWidgetType|3|Audio-Trigger",
    }
    integration._client = MagicMock(
        query=AsyncMock(side_effect=replies.get),
        get_vc_json=AsyncMock(return_value=None),
    )

    assert await integration.get_widgets() == [
        ("1", "Button", "Black"),
        ("2", "Slider", "Dim"),
        ("3", "Audio Triggers", "Beat"),
    ]


def vc_widget(
    wid: int, type_id: int, type_name: str, caption: str, **extra: object
) -> dict[str, object]:
    return {
        "id": wid,
        "typeId": type_id,
        "type": type_name,
        "caption": caption,
        **extra,
    }


async def test_vc_json_types_do_not_depend_on_the_qlc_language() -> None:
    # /vc.json layout captured from QLC+ 5.3.1 running in German
    vc = {
        "app": {"name": "Q Light Controller Plus", "version": "5.3.1"},
        "version": 1,
        "selectedPage": 0,
        "pages": [
            vc_widget(
                -2,
                4,
                "Rahmen",
                "Seite 1",
                index=0,
                children=[
                    vc_widget(
                        138,
                        4,
                        "Rahmen",
                        "Rahmen 139",
                        children=[
                            vc_widget(116, 1, "Knopf", "8 Off", state=0),
                            vc_widget(63, 2, "Schieberegler", "Dim", value=0),
                            vc_widget(150, 8, "Beschriftung", "Strobe"),
                        ],
                    ),
                    vc_widget(160, 9, "Audio-Auslöser", "Beat"),
                ],
            )
        ],
    }
    integration = make_qlc()
    client = MagicMock(get_vc_json=AsyncMock(return_value=vc), query=AsyncMock())
    integration._client = client

    assert sorted(await integration.get_widgets()) == [
        ("116", "Button", "8 Off"),
        ("160", "Audio Triggers", "Beat"),
        ("63", "Slider", "Dim"),
    ]
    client.query.assert_not_awaited()


async def test_delete_during_host_resolution_does_not_connect() -> None:
    integration = make_qlc()
    resolving = asyncio.Event()
    release = asyncio.Event()

    async def resolve(*_: object) -> IPv4Address:
        resolving.set()
        await release.wait()
        return IPv4Address("127.0.0.1")

    with (
        patch("ledfx.integrations.qlc.look_up", resolve),
        patch("ledfx.integrations.qlc.QLCWebsocketClient") as client_cls,
    ):
        connecting = asyncio.create_task(integration.connect())
        await resolving.wait()
        await integration.on_delete()
        release.set()
        await connecting

    client_cls.assert_not_called()
    assert integration._client is None
    assert integration.status == Status.DISCONNECTED


async def test_client_disconnect_closes_the_session_when_close_hangs() -> None:
    with patch("ledfx.integrations.qlc.aiohttp.ClientSession") as session_cls:
        session_cls.return_value.close = AsyncMock()
        client = QLCWebsocketClient(
            "http://127.0.0.1:9999/qlcplusWS", "x", connect_failed=MagicMock()
        )
    client.websocket = MagicMock(close=AsyncMock(side_effect=asyncio.Event().wait))

    real_timeout = asyncio.timeout

    def expire_now(_: float) -> asyncio.Timeout:
        return real_timeout(0)

    with patch("asyncio.timeout", expire_now):
        await client.disconnect()

    session_cls.return_value.close.assert_awaited_once()


async def test_stale_resolution_failure_keeps_the_newer_status() -> None:
    integration = make_qlc()
    release = asyncio.Event()

    async def resolve(*_: object) -> IPv4Address:
        await release.wait()
        raise OutputNotReady("the host did not resolve")

    with patch("ledfx.integrations.qlc.look_up", resolve):
        stale = asyncio.create_task(integration.connect())
        await asyncio.sleep(0)
        integration._connect_generation += 1  # a newer attempt started...
        integration._status = Status.CONNECTED  # ...and connected
        release.set()
        await stale

    assert integration.status == Status.CONNECTED
