"""Where a playing playlist goes on after its list or its mode has changed."""

import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class PlayOrder:
    """The order to play the changed list in."""

    order: list[int]  # the index in the list of each item, as they play
    position: int  # of the item that is up, in order
    goes_on: bool  # whether that is the item that was playing already


def order_after_change(
    old_scenes: Sequence[str],
    old_order: Sequence[int],
    old_position: int,
    new_scenes: Sequence[str],
    *,
    was_shuffled: bool,
    shuffled: bool,
) -> PlayOrder:
    """The item that plays goes on when its scene is still in the list, wherever
    it is now. Otherwise the next one that is still there is up. A shuffled round
    doesn't repeat what it has played, and mixes what is new into what is to
    come. new_scenes is not empty."""
    playing = old_order[old_position]
    places = _new_places(old_scenes, new_scenes, playing)
    place = places[playing]
    if not shuffled:
        order = list(range(len(new_scenes)))
        if place is not None:
            return PlayOrder(order, place, goes_on=True)
        return PlayOrder(order, _first(places[playing + 1 :]), goes_on=False)

    if was_shuffled:
        played = _still_there(places, old_order[:old_position])
        to_come = _still_there(places, old_order[old_position + 1 :])
        for new_index in sorted(set(range(len(new_scenes))) - set(places)):
            to_come.insert(random.randint(0, len(to_come)), new_index)
    else:
        played = list[int]()
        to_come = _shuffle([i for i in range(len(new_scenes)) if i != place])
    if place is not None:
        return PlayOrder([*played, place, *to_come], len(played), goes_on=True)
    if to_come:
        return PlayOrder([*played, *to_come], len(played), goes_on=False)
    # The one that was playing was the last of its round.
    return PlayOrder(_shuffle(range(len(new_scenes))), 0, goes_on=False)


def _new_places(
    old_scenes: Sequence[str], new_scenes: Sequence[str], playing: int
) -> list[int | None]:
    """For each old item, the index in the new list of the same one, or None. Of
    a scene that is there more than once, the first copy stays the first. The one
    that plays gets its place before the others, so it is only gone when no copy
    is left."""
    free: defaultdict[str, list[int]] = defaultdict(list)
    for index, scene in enumerate(new_scenes):
        free[scene].append(index)
    places: list[int | None] = [None] * len(old_scenes)
    playing_scene = old_scenes[playing]
    copies = free[playing_scene]
    if copies:
        copies_before = old_scenes[:playing].count(playing_scene)
        places[playing] = copies.pop(min(copies_before, len(copies) - 1))
    for index, scene in enumerate(old_scenes):
        if index != playing and free[scene]:
            places[index] = free[scene].pop(0)
    return places


def _still_there(places: Sequence[int | None], indexes: Sequence[int]) -> list[int]:
    return [place for i in indexes if (place := places[i]) is not None]


def _first(places: Sequence[int | None]) -> int:
    """The first place that is one, else the start of the list."""
    return next((place for place in places if place is not None), 0)


def _shuffle(indexes: Sequence[int]) -> list[int]:
    return random.sample(indexes, len(indexes))
