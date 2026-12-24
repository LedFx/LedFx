"""QLC+ integration connection lifecycle, with aiohttp mocked out."""

import asyncio
from collections.abc import Callable
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientConnectorError, WSServerHandshakeError, web
from pydantic import JsonValue

from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import Conflict, NotReady
from ledfx.integrations import Status
from ledfx.integrations.qlc import QLC, QLCWebsocketClient, level_of
from ledfx.trouble import TroubleCode
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.recorded_troubles import RecordedTroubles
from tests.test_utilities.stand_in_qlc import ConsoleAnswer, StandInQlc


def make_qlc() -> QLC:
    ledfx = MagicMock()
    ledfx.loop = asyncio.get_running_loop()
    return QLC(ledfx, QLC.Config(), False, None)


def qlc_integration(port: int) -> QLC:
    """One that is switched off, for the QLC+ at port on this machine."""
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.thread_executor = None  # the loop's own
    return QLC(ledfx, QLC.Config(port=port), False, None)


def websocket_client() -> QLCWebsocketClient:
    domain = "127.0.0.1:9999"
    return QLCWebsocketClient(domain, AsyncMock(return_value=domain))


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.fixture
def troubles(monkeypatch: pytest.MonkeyPatch) -> RecordedTroubles:
    return RecordedTroubles(monkeypatch)


async def test_client_disconnect_closes_its_session() -> None:
    with patch("ledfx.integrations.qlc.aiohttp.ClientSession") as session_cls:
        session_cls.return_value.close = AsyncMock()
        client = websocket_client()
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


async def test_client_can_connect_after_a_handshake_error() -> None:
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
        client = websocket_client()

    with patch.object(client, "read_console", AsyncMock(return_value=[])):
        with pytest.raises(WSServerHandshakeError):
            await client.connect()
        await client.connect()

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


async def test_no_widgets_once_disconnected_while_qlc_sends_them() -> None:
    integration = make_qlc()
    client = MagicMock(disconnect=AsyncMock())

    async def read_console() -> list[JsonValue]:
        await integration.disconnect()
        return [{"id": 116, "typeId": 1, "caption": "8 Off"}]

    client.read_console = read_console
    integration._client = client

    assert await integration.get_widgets() == []


async def _not_found(_: web.Request) -> web.Response:
    return web.Response(status=404)


async def _html_page(_: web.Request) -> web.Response:
    return web.Response(text="<html></html>", content_type="text/html")


async def _other_json(_: web.Request) -> web.Response:
    return web.json_response({"version": 1})


async def _wants_a_login(_: web.Request) -> web.Response:
    return web.Response(status=401)


async def _server_error(_: web.Request) -> web.Response:
    return web.Response(status=500)


async def _never_answer(_: web.Request) -> web.Response:
    await asyncio.Event().wait()
    raise AssertionError("unreachable")


NEEDS_NEWER = (
    "LedFx needs QLC+ 5.2 or newer, and 127.0.0.1 did not answer as that does."
)


async def check_it_says_why_it_does_not_connect(
    answer_console: ConsoleAnswer, code: TroubleCode, reason: str
) -> None:
    async with StandInQlc(answer_console=answer_console) as qlc:
        integration = qlc_integration(qlc.port)
        await integration.activate()
        await until(lambda: integration.trouble is not None)
        assert integration.trouble is not None
        assert integration.trouble.reason == reason
        assert integration.trouble.code == code
        assert integration.status == Status.CONNECTING
        assert await integration.get_widgets() == []
        await integration.deactivate()
        assert qlc.sockets == []


@pytest.mark.parametrize(
    ("answer_console", "code", "reason"),
    [
        # QLC+ 4, 5.0 and 5.1
        pytest.param(_not_found, TroubleCode.TOO_OLD, NEEDS_NEWER, id="404"),
        pytest.param(_html_page, TroubleCode.TOO_OLD, NEEDS_NEWER, id="html-200"),
        pytest.param(_other_json, TroubleCode.TOO_OLD, NEEDS_NEWER, id="other-json"),
        pytest.param(
            _wants_a_login,
            TroubleCode.WRONG_LOGIN,
            "QLC+ at 127.0.0.1 asks for a login, and LedFx can't give one.",
            id="login",
        ),
        pytest.param(
            _server_error,
            TroubleCode.NOT_THIS_SERVICE,
            "127.0.0.1 did not answer as QLC+ does.",
            id="error",
        ),
    ],
)
async def test_without_a_console_it_does_not_connect_and_says_why(
    answer_console: ConsoleAnswer, code: TroubleCode, reason: str
) -> None:
    await check_it_says_why_it_does_not_connect(answer_console, code, reason)


async def test_when_qlc_never_answers_it_says_so_after_the_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only here: a busy machine needs longer than this for an answer.
    monkeypatch.setattr("ledfx.integrations.qlc.CONSOLE_TIMEOUT", 0.2)
    await check_it_says_why_it_does_not_connect(
        _never_answer, TroubleCode.NO_ANSWER, "No answer from 127.0.0.1."
    )


async def test_it_connects_once_qlc_was_updated() -> None:
    answers = [web.Response(status=404), web.json_response({"pages": []})]

    async def newer_the_second_time(_: web.Request) -> web.Response:
        return answers.pop(0)

    async with StandInQlc(answer_console=newer_the_second_time) as qlc:
        integration = qlc_integration(qlc.port)
        with patch("ledfx.integrations.qlc.RETRY_AFTER", 0.01):
            await integration.activate()
            await until(lambda: integration.status == Status.CONNECTED)
        assert integration.trouble is None
        await integration.deactivate()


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
    integration._client = MagicMock(read_console=AsyncMock(return_value=vc["pages"]))

    assert sorted(await integration.get_widgets()) == [
        ("116", "Button", "8 Off"),
        ("160", "Audio Triggers", "Beat"),
        ("63", "Slider", "Dim"),
    ]


async def test_a_widget_it_can_not_read_is_left_out(
    caplog: pytest.LogCaptureFixture,
) -> None:
    integration = make_qlc()
    pages = [
        "damaged",
        {"typeId": 1, "caption": "a button with no id"},
        vc_widget(7, 4, "Frame", "Page 1", children=None),
        vc_widget(116, 1, "Button", "8 Off"),
    ]
    integration._client = MagicMock(read_console=AsyncMock(return_value=pages))

    assert await integration.get_widgets() == [("116", "Button", "8 Off")]
    assert caplog.text.count("left out a widget it can't read") == 2


async def test_what_each_widget_can_be_told_to_do() -> None:
    integration = make_qlc()
    pages = [
        vc_widget(1, 1, "Button", "Toggle", actionType=0),
        vc_widget(2, 1, "Button", "Flash", actionType=1),
        vc_widget(3, 1, "Button", "Blackout", actionType=2),
        vc_widget(4, 1, "Button", "Stop all", actionType=3),
        vc_widget(5, 2, "Slider", "Dim"),
        vc_widget(6, 9, "Audio triggers", "Beat"),
    ]
    integration._client = MagicMock(read_console=AsyncMock(return_value=pages))

    widgets = await integration.console_widgets()

    assert {widget.caption: widget.actions for widget in widgets} == {
        "Toggle": ("press",),
        "Flash": ("press", "release"),
        "Blackout": ("press",),
        "Stop all": ("press",),
        "Dim": (),
        "Beat": ("on", "off"),
    }


async def test_why_there_are_no_widgets() -> None:
    integration = make_qlc()
    with pytest.raises(Conflict, match="is not connected to QLC"):
        await integration.console_widgets()

    client = MagicMock(read_console=AsyncMock(side_effect=TimeoutError))
    integration._client = client
    with pytest.raises(NotReady, match="did not send its widgets"):
        await integration.console_widgets()

    client.is_connected.return_value = False
    with pytest.raises(Conflict, match="is not connected to QLC"):
        await integration.console_widgets()


async def test_v1_lists_the_widgets_also_while_the_connection_is_down() -> None:
    integration = make_qlc()
    pages = [vc_widget(116, 1, "Button", "8 Off")]
    client = MagicMock(read_console=AsyncMock(return_value=pages))
    client.is_connected.return_value = False
    integration._client = client

    assert await integration.get_widgets() == [("116", "Button", "8 Off")]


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
        client = websocket_client()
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


async def test_it_connects_again_after_qlc_closed(
    troubles: RecordedTroubles, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.integrations.qlc.RETRY_AFTER", 0.02)
    async with StandInQlc() as qlc:
        integration = qlc_integration(qlc.port)
        await integration.activate()
        await until(lambda: integration.status == Status.CONNECTED)

        await qlc.close_connections()
        await troubles.first("The connection to 127.0.0.1 was lost.")
        await until(lambda: integration.status == Status.CONNECTED)
        assert integration.trouble is None
        assert troubles.codes == [TroubleCode.LOST]
        await integration._send_payload({"2": 0})
        await until(lambda: qlc.received == ["2|0"])
        await integration.deactivate()


async def test_it_connects_again_after_qlc_was_restarted(
    troubles: RecordedTroubles,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("ledfx.integrations.qlc.RETRY_AFTER", 0.02)
    port = port_of_its_own()
    integration = qlc_integration(port)
    async with StandInQlc(port=port):
        await integration.activate()
        await until(lambda: integration.status == Status.CONNECTED)
    lost = await troubles.first("The connection to 127.0.0.1 was lost.")
    not_answering = await troubles.first("No answer from 127.0.0.1.")
    assert not_answering.since == lost.since

    await integration._send_payload({"1": 255})
    assert "1|255 not sent: QLC+ is not connected" in caplog.text

    async with StandInQlc(port=port) as qlc:
        await until(lambda: integration.status == Status.CONNECTED)
        assert integration.trouble is None
        assert qlc.received == []
        await integration.deactivate()


async def test_it_notices_a_qlc_that_no_longer_answers(
    troubles: RecordedTroubles, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its computer was switched off, or the network is gone."""
    monkeypatch.setattr("ledfx.integrations.qlc.HEARTBEAT", 0.1)
    async with StandInQlc(answers_pings=False) as qlc:
        integration = qlc_integration(qlc.port)
        await integration.activate()
        await troubles.first("The connection to 127.0.0.1 was lost.")
        assert integration.status == Status.CONNECTING
        await integration.deactivate()


async def test_switched_off_it_closes_and_stays_off() -> None:
    async with StandInQlc() as qlc:
        integration = qlc_integration(qlc.port)
        with patch("ledfx.integrations.qlc.RETRY_AFTER", 0.01):
            await integration.activate()
            await until(lambda: integration.status == Status.CONNECTED)
            await integration.deactivate()
            await until(lambda: qlc.sockets[0].closed)
            await asyncio.sleep(0.1)
        assert len(qlc.sockets) == 1
        assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)


async def test_switched_off_while_it_connects_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.integrations.qlc.RETRY_AFTER", 0.01)
    asked_again = asyncio.Event()

    async def only_once(request: web.Request) -> web.Response:
        if qlc.sockets:
            asked_again.set()
            await asyncio.sleep(1)
        return web.json_response({"pages": []})

    async with StandInQlc(answer_console=only_once) as qlc:
        integration = qlc_integration(qlc.port)
        await integration.activate()
        await until(lambda: integration.status == Status.CONNECTED)
        await qlc.close_connections()
        await asked_again.wait()

        connecting = integration._connect_task
        assert connecting is not None
        await integration.deactivate()
        await asyncio.wait([connecting], timeout=5)
        assert connecting.cancelled()
        assert integration.status == Status.DISCONNECTED


async def test_a_message_for_a_connection_just_lost_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    integration = make_qlc()
    client = websocket_client()
    client.websocket = MagicMock(send_str=AsyncMock(side_effect=ConnectionResetError))
    integration._client = client

    await integration._send_payload({"1": 255})

    assert "1|255 not sent: the connection to QLC+ was lost" in caplog.text
    await client.session.close()


async def test_it_looks_up_the_address_again_after_a_loss(
    troubles: RecordedTroubles, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.integrations.qlc.RETRY_AFTER", 0.02)
    port = port_of_its_own()
    look_up = AsyncMock(return_value=IPv4Address("127.0.0.1"))
    monkeypatch.setattr("ledfx.integrations.qlc.look_up", look_up)
    integration = qlc_integration(port)
    async with StandInQlc(port=port):
        await integration.activate()
        await until(lambda: integration.status == Status.CONNECTED)
        assert look_up.await_count == 1
        look_up.side_effect = OutputNotReady("the host did not resolve")
    await troubles.first("127.0.0.1 was not found in the network.")
    assert integration.status == Status.CONNECTING

    look_up.side_effect = None
    async with StandInQlc(port=port):
        await until(lambda: integration.status == Status.CONNECTED)
        await integration.deactivate()


async def test_it_finds_a_qlc_that_has_another_address_now() -> None:
    async with StandInQlc() as qlc:
        old, new = f"127.0.0.1:{port_of_its_own()}", f"127.0.0.1:{qlc.port}"
        client = QLCWebsocketClient(old, AsyncMock(return_value=new))
        async with asyncio.timeout(5):
            with pytest.raises(ClientConnectorError):
                await client.connect()
            await client.connect()
        assert len(qlc.sockets) == 1
        await client.disconnect()


async def test_a_websocket_that_gets_no_answer_is_tried_again(
    troubles: RecordedTroubles, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.integrations.qlc.WEBSOCKET_OPEN_TIMEOUT", 0.1)
    async with StandInQlc(accepts_websockets=False) as qlc:
        integration = qlc_integration(qlc.port)
        await integration.activate()
        await troubles.first("No answer from 127.0.0.1.")
        assert integration.status == Status.CONNECTING
        await integration.deactivate()


async def test_switched_on_twice_it_has_one_connection() -> None:
    async with StandInQlc() as qlc:
        integration = qlc_integration(qlc.port)
        for connections in (1, 2):
            await integration.activate()
            await until(lambda n=connections: len(qlc.sockets) == n)
            await until(lambda: integration.status == Status.CONNECTED)
        await until(lambda: qlc.sockets[0].closed)
        assert not qlc.sockets[1].closed
        await integration.deactivate()


async def test_an_error_nobody_expected_shows(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("ledfx.integrations.qlc.RETRY_AFTER", 0.01)
    async with StandInQlc() as qlc:
        integration = qlc_integration(qlc.port)
        await integration.activate()
        await until(lambda: integration.status == Status.CONNECTED)
        monkeypatch.setattr(
            QLCWebsocketClient, "read_console", AsyncMock(side_effect=KeyError("bug"))
        )
        await qlc.close_connections()
        await until(lambda: integration.status == Status.DISCONNECTED)
        assert integration.trouble is not None
        assert integration.trouble.reason == "LedFx could not connect to 127.0.0.1."
        assert "does not connect again" in caplog.text
        await integration.deactivate()


@pytest.mark.parametrize(
    ("stored", "level"),
    [
        (255, 255),
        (300, 44),
        (-1, 255),
        (" +7 ", 7),
        (2**31 - 1, 255),
        # Too large for QLC+'s int, which is then 0.
        (2**31 + 5, 0),
        (2**40 + 5, 0),
        (12.5, 0),
        ("on", 0),
        (None, 0),
        ({"action": "press"}, 255),
        ({"action": "off"}, 0),
    ],
)
def test_the_level_that_qlc_reads_in_a_stored_value(stored: object, level: int) -> None:
    assert level_of(stored) == level
