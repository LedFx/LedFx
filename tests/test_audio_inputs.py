"""An audio input keeps its id while PortAudio's numbers move.

The names are as PortAudio writes them, checked against its source."""

import pytest

from ledfx.audio_inputs import (
    find_again,
    find_input,
    input_id,
    list_inputs,
    recognised_name,
)

CARD = "ALSA: HDA Intel PCH: ALC257 Analog"
USB = "ALSA: USB Audio Device: - "


def test_an_id_never_changes_its_form() -> None:
    """The chosen input's id is stored: another hash would lose it."""
    assert input_id("Windows WASAPI: Microphone (Realtek)") == "inp_dab38b970b"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (f"{CARD} (hw:0,0)", f"{CARD} (hw:1,0)"),
        (f"{CARD} (hw:9,0)", f"{CARD} (hw:10,0)"),
        (f"{CARD} (plughw:0,0)", f"{CARD} (plughw:2,0)"),
    ],
)
def test_an_alsa_card_with_another_number_is_the_same(before: str, after: str) -> None:
    assert input_id(before) == input_id(after)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (f"{CARD} (hw:0,0)", f"{CARD} (hw:0,2)"),
        (f"{CARD} (hw:0,0)", f"{CARD} (plughw:0,0)"),
        ("ALSA: default", "ALSA: pulse"),
        ("Windows WASAPI: Line (hw:0,0)", "Windows WASAPI: Line (hw:1,0)"),
        ("MME: Microphone", "Windows WASAPI: Microphone"),
        ("Windows WASAPI: Speakers", "Windows WASAPI: Speakers [Loopback]"),
        (
            "Windows WDM-KS: Input 1 (Realtek HD Audio)",
            "Windows WDM-KS: Input 2 (Realtek HD Audio)",
        ),
        ("WEB AUDIO: phone", "WEB AUDIO: tablet"),
        ("SENDSPIN: kitchen", "SENDSPIN: hall"),
        ("SENDSPIN: kitchen", "SNAPCAST: kitchen"),
        ("SNAPCAST: kitchen", "SNAPCAST: kitchen-2"),
    ],
)
def test_different_inputs_have_different_ids(one: str, other: str) -> None:
    assert input_id(one) != input_id(other)


@pytest.mark.parametrize(
    "name",
    [
        "PulseAudio: alsa_output.pci-0000_00_1f.3.analog-stereo.monitor",
        "Core Audio: MacBook Pro Microphone",
        "ALSA: default",
        "no host API",
    ],
)
def test_other_names_are_taken_as_they_are(name: str) -> None:
    assert recognised_name(name) == name


def test_equal_inputs_are_told_apart_by_their_order() -> None:
    first, other, second = list_inputs(
        {1: f"{USB}(hw:1,0)", 2: f"{CARD} (hw:2,0)", 5: f"{USB}(hw:3,0)"}
    )
    assert first.id != second.id
    assert (first.index, other.index, second.index) == (1, 2, 5)
    assert first.full_name == f"{USB}(hw:1,0)"
    assert (other.host_api, other.name) == (
        "ALSA",
        "HDA Intel PCH: ALC257 Analog (hw:2,0)",
    )


def test_a_name_that_is_no_text_has_an_id() -> None:
    """Windows can hand out half an emoji."""
    assert input_id("MME: Headset \ud83c") != input_id("MME: Headset")


def test_the_second_of_two_equal_inputs_stays_the_second() -> None:
    name = "Windows WASAPI: USB Microphone"
    _first, second = list_inputs({0: name, 1: name})
    moved = list_inputs({0: "MME: New", 1: name, 2: name})
    found = find_input(moved, name, second.id, index=1)
    assert found is not None
    assert found.index == 2


def test_a_card_is_found_when_another_has_its_old_number() -> None:
    before = list_inputs({0: f"{CARD} (hw:0,0)", 1: f"{USB}(hw:1,0)"})
    after = list_inputs({0: f"{USB}(hw:0,0)", 1: f"{CARD} (hw:1,0)"})
    for stored in before:
        found = find_input(after, stored.full_name, stored.id, stored.index)
        assert found is not None
        assert found.id == stored.id


def test_without_an_id_the_index_decides_between_equal_names() -> None:
    name = "Windows WASAPI: USB Microphone"
    found = find_input(list_inputs({0: name, 4: name}), name, None, index=4)
    assert found is not None
    assert found.index == 4


def test_an_id_of_another_name_is_ignored() -> None:
    """An older LedFx changes the name and leaves the id."""
    inputs = list_inputs({0: "MME: Line in", 1: "MME: Microphone"})
    found = find_input(inputs, "MME: Microphone", inputs[0].id, index=1)
    assert found is not None
    assert found.index == 1


def test_an_input_that_is_gone_is_not_found() -> None:
    inputs = list_inputs({0: "MME: Line in"})
    assert find_input(inputs, "MME: Microphone", None, index=0) is None


def test_a_card_is_found_again_after_an_equal_one_got_a_lower_number() -> None:
    """The new card has the id that the other had: the first of its name."""
    card, new_card = "ALSA: USB Audio (hw:2,0)", "ALSA: USB Audio (hw:1,0)"
    [before] = list_inputs({0: card})
    found = find_again(list_inputs({0: new_card, 1: card}), before)
    assert found is not None
    assert (found.full_name, found.index) == (card, 1)


def test_the_second_of_two_equal_names_is_found_again_after_a_shift() -> None:
    name = "MME: Microphone"
    before = list_inputs({0: name, 1: name})[1]
    found = find_again(list_inputs({0: "MME: Line", 1: name, 2: name}), before)
    assert found is not None
    assert found.index == 2


def test_an_input_that_went_is_not_found_again() -> None:
    [before] = list_inputs({0: "MME: Microphone"})
    assert find_again(list_inputs({0: "MME: Line"}), before) is None


def test_an_input_stays_equal_when_a_second_one_with_its_name_comes() -> None:
    [before] = list_inputs({0: "MME: Microphone"})
    after = list_inputs({0: "MME: Microphone", 1: "MME: Microphone"})
    assert after[0] == before
