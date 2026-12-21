"""Which item is up, and in what order the rest follows, after a playing
playlist changed."""

import pytest

from ledfx.playlist_order import PlayOrder, order_after_change


def in_sequence(old: str, playing: int, new: str) -> PlayOrder:
    return order_after_change(
        list(old),
        range(len(old)),
        playing,
        list(new),
        was_shuffled=False,
        shuffled=False,
    )


@pytest.mark.parametrize(
    ("old", "playing", "new", "position"),
    [
        ("abc", 1, "bca", 0),  # moved
        ("abc", 1, "xaybc", 3),  # others added before it
        ("abc", 1, "b", 0),
        # A scene that is there twice: the second copy stays the second.
        ("aba", 2, "axa", 2),
        ("aba", 0, "axa", 0),
        ("aba", 2, "ba", 1),  # one copy left: it is that one
        ("aba", 0, "ba", 1),
    ],
)
def test_the_scene_that_plays_goes_on_at_its_new_place(
    old: str, playing: int, new: str, position: int
) -> None:
    assert in_sequence(old, playing, new) == PlayOrder(
        list(range(len(new))), position, goes_on=True
    )


@pytest.mark.parametrize(
    ("old", "playing", "new", "position"),
    [
        ("abc", 1, "ac", 1),
        ("abcd", 1, "ad", 1),
        ("abcd", 1, "dca", 1),  # c came after it, wherever c is now
        ("abc", 2, "ab", 0),  # the last one: the first is next
        ("abc", 1, "xy", 0),
    ],
)
def test_the_next_one_still_there_is_up_when_it_is_gone(
    old: str, playing: int, new: str, position: int
) -> None:
    assert in_sequence(old, playing, new) == PlayOrder(
        list(range(len(new))), position, goes_on=False
    )


def names(new: str, order: list[int]) -> str:
    assert sorted(order) == list(range(len(new)))
    return "".join(new[index] for index in order)


def changed_round(position: int, new: str, *, shuffled: bool = True) -> PlayOrder:
    """A shuffled round plays d, b, a, e, c, and has come to position."""
    return order_after_change(
        list("abcde"),
        [3, 1, 0, 4, 2],
        position,
        list(new),
        was_shuffled=True,
        shuffled=shuffled,
    )


@pytest.mark.parametrize("_", range(20))
def test_a_shuffled_round_repeats_nothing_it_has_played(_: int) -> None:
    new = "exadyc"  # without b, with x and y, and in another order
    change = changed_round(2, new)
    played = names(new, change.order)
    assert change.goes_on
    assert played[: change.position + 1] == "da"
    to_come = played[change.position + 1 :]
    assert sorted(to_come) == list("cexy")
    assert to_come.index("e") < to_come.index("c")  # as they were to come


def test_new_scenes_can_come_anywhere_in_the_rest_of_a_shuffled_round() -> None:
    places = {
        order_after_change(
            list("ab"), [0, 1], 0, list("abx"), was_shuffled=True, shuffled=True
        ).order.index(2)
        for _ in range(200)
    }
    assert places == {1, 2}


def test_a_shuffled_round_goes_on_without_the_scene_that_played() -> None:
    change = changed_round(2, "bcde")
    assert names("bcde", change.order) == "dbec"
    assert (change.position, change.goes_on) == (2, False)


def test_a_new_round_begins_when_the_last_of_a_shuffled_one_is_gone() -> None:
    change = changed_round(4, "abde")
    assert sorted(change.order) == [0, 1, 2, 3]
    assert (change.position, change.goes_on) == (0, False)


@pytest.mark.parametrize("_", range(20))
def test_all_others_follow_when_shuffle_is_switched_on(_: int) -> None:
    change = order_after_change(
        list("abcd"), range(4), 2, list("abcd"), was_shuffled=False, shuffled=True
    )
    assert names("abcd", change.order)[0] == "c"
    assert (change.position, change.goes_on) == (0, True)


def test_the_list_follows_when_shuffle_is_switched_off() -> None:
    change = changed_round(3, "abcde", shuffled=False)
    assert change == PlayOrder([0, 1, 2, 3, 4], 4, goes_on=True)
