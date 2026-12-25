"""Reading and setting what a WLED needs to follow LedFx's sound. The WLED is a
stand-in on loopback, and loses what the real one loses."""

import copy
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Literal

import pytest
from pydantic import JsonValue

from ledfx import wled_audio_reactive
from ledfx.errors import Conflict, NotReady
from ledfx.utils import WLED, WLEDNoAnswer
from ledfx.wled_audio_reactive import (
    CannotSetUp,
    LockedWithPin,
    NotRestarted,
    NotSeenAgain,
    SettingChange,
    UnknownSettings,
    filled_in_page,
    read,
    set_up,
)
from tests.test_utilities.stand_in_wled import StandInWled, on_loopback

HERE = WLED("127.0.0.1")
PORT = 11990


@pytest.fixture(autouse=True)
def in_a_hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_BETWEEN_LOOKS", 0.02)
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_TO_RESTART", 2.0)


@pytest.fixture(params=["0.14.4", "0.15.4", "16.0.1", "16.1.0"])
async def wled(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[StandInWled]:
    wled = StandInWled(request.param)
    async with on_loopback(wled, monkeypatch):
        yield wled


async def test_it_tells_what_must_change(wled: StandInWled) -> None:
    assert (await read(HERE)).changes_for(PORT) == [
        SettingChange("enabled", False, True),
        SettingChange("mode", "off", "receive"),
        SettingChange("port", 11988, PORT),
    ]
    wled.set_audio(enabled=True, mode=1, port=PORT)
    assert (await read(HERE)).changes_for(PORT) == [
        SettingChange("mode", "send", "receive")
    ]
    assert wled.written == []


async def test_set_up_changes_only_what_it_says(wled: StandInWled) -> None:
    before = copy.deepcopy(wled.settings)

    done = await set_up(HERE, "shelf", PORT)

    assert (wled.audio["enabled"], wled.audio["sync"]) == (
        True,
        {"port": PORT, "mode": 2},
    )
    wled.set_audio(enabled=False, mode=0, port=11988)
    assert wled.settings == before
    assert wled.restarts == 1
    assert [change.setting for change in done.changed] == ["enabled", "mode", "port"]
    assert done.also_changed == []


async def test_it_says_what_else_has_changed(wled: StandInWled) -> None:
    wled.changes_by_itself = {"light": {"tr": {"dur": 9}}, "nw": {"linked_remote": []}}
    done = await set_up(HERE, "shelf", PORT)
    assert done.also_changed == ["light.tr.dur", "nw.linked_remote"]


async def test_what_a_new_version_adds_to_its_file_is_no_change(
    wled: StandInWled,
) -> None:
    """WLED writes it anew with the first save after an update."""
    wled.changes_by_itself = {"vid": 2412100}
    await set_up(HERE, "shelf", PORT)
    wled.uptime = 5000
    wled.changes_by_itself = {"vid": 2508020, "light": {"aseg": True}}
    done = await set_up(HERE, "shelf", PORT + 1)
    assert [change.setting for change in done.changed] == ["port"]
    assert done.also_changed == []


@pytest.mark.parametrize(
    "text", ["", "false", "true", "number", "int", "5", "a[]:&=+%"]
)
async def test_a_text_stays_a_text(wled: StandInWled, text: str) -> None:
    """WLED would take the first value for a name as its type."""
    wled.settings["um"]["Temperature"] = {"topic": text, "of": {"topic": text}}
    wled._store()
    assert (await set_up(HERE, "shelf", PORT)).also_changed == []
    assert wled.settings["um"]["Temperature"] == {"topic": text, "of": {"topic": text}}


async def test_one_that_is_set_right_is_only_restarted(wled: StandInWled) -> None:
    wled.set_audio(enabled=True, mode=2, port=PORT)
    done = await set_up(HERE, "shelf", PORT)
    assert (done.changed, done.also_changed) == ([], [])
    assert (wled.written, wled.restarts) == ([], 1)


async def test_a_pin_keeps_everything_as_it_is(wled: StandInWled) -> None:
    wled.has_pin = True
    before = copy.deepcopy(wled.settings)
    with pytest.raises(LockedWithPin, match="enter the PIN"):
        await set_up(HERE, "shelf", PORT)
    assert (wled.settings, wled.written, wled.restarts) == (before, [], 0)


@pytest.mark.parametrize("value", [1e-07, 0.1, -2.5, 3.0, 1e20, 2**31 - 1, 1 - 2**31])
async def test_a_number_comes_back_as_it_was(wled: StandInWled, value: float) -> None:
    wled.settings["um"]["Temperature"] = {"one": value, "some": [value, 1]}
    wled._store()
    done = await set_up(HERE, "shelf", PORT)
    assert done.also_changed == []
    assert wled.settings["um"]["Temperature"] == {
        "one": pytest.approx(value),
        "some": [pytest.approx(value), 1],
    }


@pytest.mark.parametrize(
    ("settings", "setting"),
    [
        ({"a": None}, "Temperature:a"),
        ({"a": 2**31}, "Temperature:a"),
        ({"a": []}, "Temperature:a"),
        ({"a": ["text"]}, "Temperature:a"),
        ({"a": [True]}, "Temperature:a"),
        ({"a": {"b": {"c": 1}}}, "Temperature:a:b"),
        ({"a:b": 1}, "Temperature:a:b"),
        ({"a[]": 1}, "Temperature:a[]"),
        ({"a[]b": [1]}, "Temperature:a[]b"),
        ({"": 1}, "Temperature:"),
        (5, "Temperature"),
    ],
)
async def test_nothing_is_written_when_the_page_would_change_something_else(
    wled: StandInWled, settings: dict[str, JsonValue], setting: str
) -> None:
    wled.settings["um"]["Temperature"] = settings
    wled._store()
    with pytest.raises(CannotSetUp) as refused:
        await set_up(HERE, "shelf", PORT)
    assert f"can't keep {setting} as it is" in refused.value.detail
    assert f"sync mode to Receive and the sync port to {PORT}" in refused.value.detail
    assert refused.value.message is not None
    assert refused.value.message.values == {"setting": setting, "port": PORT}
    assert (wled.written, wled.restarts) == ([], 0)


async def test_an_esp8266_with_other_pins_than_its_own_is_left_alone(
    wled: StandInWled,
) -> None:
    wled.chip = "esp8266"
    with pytest.raises(CannotSetUp, match="can't keep MOSI as it is"):
        await set_up(HERE, "shelf", PORT)
    assert (wled.written, wled.restarts) == ([], 0)

    wled.settings["hw"]["if"]["spi-pin"] = [13, 14, -1]
    wled._store()
    assert (await set_up(HERE, "shelf", PORT)).also_changed == []


async def test_a_wled_can_refuse_what_comes_from_another_network(
    wled: StandInWled,
) -> None:
    wled.is_in_another_network = True
    with pytest.raises(CannotSetUp, match="only from a computer in its own network"):
        await set_up(HERE, "shelf", PORT)
    assert (wled.written, wled.restarts) == ([], 0)


async def test_another_wled_can_answer_after_the_restart(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    come_back = wled._come_back

    def another_comes() -> None:
        wled.mac = "112233445566"
        come_back()

    monkeypatch.setattr(wled, "_come_back", another_comes)
    with pytest.raises(NotReady, match="Another WLED"):
        await set_up(HERE, "shelf", PORT)


async def test_audioreactive_can_be_gone_after_the_restart(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    come_back = wled._come_back

    def without_it() -> None:
        del wled.settings["um"]["AudioReactive"]
        wled._store()
        come_back()

    monkeypatch.setattr(wled, "_come_back", without_it)
    with pytest.raises(NotReady, match="without the new settings"):
        await set_up(HERE, "shelf", PORT)


@pytest.mark.parametrize(
    "version",
    ["0.13.3", "0.15.0-b7", "14.7.1", "16.0.\u0661", "16.1.0-rc1", "16.2.0", "17.0.0"],
)
async def test_nothing_is_written_to_a_version_that_ledfx_does_not_know(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    wled = StandInWled(version)
    async with on_loopback(wled, monkeypatch):
        with pytest.raises(UnknownSettings):
            await read(HERE)
        with pytest.raises(Conflict, match=f"settings of WLED {version}"):
            await set_up(HERE, "shelf", PORT)
    assert (wled.written, wled.restarts) == ([], 0)


async def test_nothing_is_written_when_its_settings_look_different(
    wled: StandInWled,
) -> None:
    wled.set_audio(enabled=True, mode=2, port=PORT)
    wled.audio["sync"]["mode"] = True  # no number any more
    wled._store()
    with pytest.raises(Conflict, match="doesn't know the settings"):
        await set_up(HERE, "shelf", PORT)
    assert (wled.written, wled.restarts) == ([], 0)


async def test_one_without_audioreactive_is_left_alone(wled: StandInWled) -> None:
    del wled.settings["um"]["AudioReactive"]
    wled._store()
    assert (await read(HERE)).audio is None
    with pytest.raises(Conflict, match="has no AudioReactive"):
        await set_up(HERE, "shelf", PORT)
    assert (wled.written, wled.restarts) == ([], 0)


async def test_one_that_does_not_answer(wled: StandInWled) -> None:
    wled.is_there = False
    with pytest.raises(WLEDNoAnswer):
        await read(HERE)
    with pytest.raises(NotReady, match="does not answer"):
        await set_up(HERE, "shelf", PORT)


@pytest.mark.parametrize("odd", ["busy", "half"])
async def test_an_odd_answer_is_none(
    wled: StandInWled, odd: Literal["busy", "half"]
) -> None:
    """WLED has much to do at times. It is still one that LedFx knows."""
    for is_about_the_settings in (False, True):  # or json/info, which comes first
        wled.next_answers = ["good", odd] if is_about_the_settings else [odd]
        with pytest.raises(WLEDNoAnswer):
            await read(HERE)
    before = await read(HERE)
    wled.next_answers = [odd]
    with pytest.raises(WLEDNoAnswer):
        await filled_in_page(HERE, before, PORT)
    wled.next_answers = [odd]
    with pytest.raises(NotReady, match="is busy, or its answer was cut off"):
        await set_up(HERE, "shelf", PORT)
    assert wled.written == []


async def test_odd_answers_after_the_restart_are_passed_over(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    come_back = wled._come_back

    def busily() -> None:
        come_back()
        wled.next_answers = ["busy", "half", "busy"]

    monkeypatch.setattr(wled, "_come_back", busily)
    done = await set_up(HERE, "shelf", PORT)
    assert (len(done.changed), wled.next_answers) == (3, [])


async def test_the_answer_to_the_save_can_get_lost(wled: StandInWled) -> None:
    wled.loses_its_answer = True
    done = await set_up(HERE, "shelf", PORT)
    assert (len(done.changed), wled.restarts) == (3, 1)


async def test_one_that_was_too_busy_to_take_the_settings(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It says that it has saved them."""
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_TO_RESTART", 0.2)
    wled.is_busy = True
    with pytest.raises(NotReady, match="did not take the settings"):
        await set_up(HERE, "shelf", PORT)


async def test_one_that_does_not_restart(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_TO_RESTART", 0.2)
    wled.ignores_restart = True
    with pytest.raises(NotRestarted, match="Switch it off and on again"):
        await set_up(HERE, "shelf", PORT)


async def test_what_is_no_wled_is_not_told_as_an_unknown_version(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def of_a_printer() -> object:
        return {"model": "Printer"}

    monkeypatch.setattr(HERE, "get_info", of_a_printer)
    with pytest.raises(Conflict, match="What answers at the address"):
        await set_up(HERE, "shelf", PORT)


LimitOnceGone = Callable[[str, float], Callable[[], Awaitable[WLED]]]


@pytest.fixture
def limit_once_gone(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> LimitOnceGone:
    """Gives a find_again that sets one of the limits as soon as the WLED has gone. Set
    before, a slow computer could reach it while the WLED still answers."""

    def find_and_limit(limit: str, seconds: float) -> Callable[[], Awaitable[WLED]]:
        async def find_again() -> WLED:
            if wled.restarts:
                monkeypatch.setattr(wled_audio_reactive, limit, seconds)
            return HERE

        return find_again

    return find_and_limit


async def test_one_that_does_not_come_back(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch, limit_once_gone: LimitOnceGone
) -> None:
    monkeypatch.setattr(wled, "_come_back", lambda: None)
    find_again = limit_once_gone("_SECONDS_TO_COME_BACK", 0.2)
    with pytest.raises(NotSeenAgain, match="can't see whether they arrived"):
        await set_up(HERE, "shelf", PORT, find_again=find_again)


async def test_one_that_does_not_come_back_with_settings_that_were_right(
    wled: StandInWled, monkeypatch: pytest.MonkeyPatch, limit_once_gone: LimitOnceGone
) -> None:
    monkeypatch.setattr(wled, "_come_back", lambda: None)
    wled.set_audio(enabled=True, mode=2, port=PORT)
    find_again = limit_once_gone("_SECONDS_TO_COME_BACK", 0.2)
    with pytest.raises(NotSeenAgain, match="LedFx let this WLED restart"):
        await set_up(HERE, "shelf", PORT, find_again=find_again)
    assert wled.written == []


async def test_one_that_is_long_in_getting_back_to_its_network(
    wled: StandInWled, limit_once_gone: LimitOnceGone
) -> None:
    """A real one took over five minutes, and was set up all the same."""
    wled.seconds_away = 0.5
    find_again = limit_once_gone("_SECONDS_TO_RESTART", 0.1)
    done = await set_up(HERE, "shelf", PORT, find_again=find_again)
    assert (len(done.changed), done.also_changed, wled.restarts) == (3, [], 1)


async def test_it_tells_whether_it_gets_sound(wled: StandInWled) -> None:
    assert not (await read(HERE)).gets_sound
    wled.gets_sound = True
    assert (await read(HERE)).gets_sound
