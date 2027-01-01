"""Audio inputs, and how LedFx knows one again.

PortAudio numbers its devices afresh when one comes or goes, so an index says
nothing for long. LedFx goes by the input's name and gives it an id for API
clients. The id is worked out from the name, not random like the ids in
ledfx.ids: LedFx stores no list of the inputs it has seen.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from ledfx.messages import Told

WEB_AUDIO = "WEB AUDIO"
SENDSPIN = "SENDSPIN"
SNAPCAST = "SNAPCAST"

_ID_PREFIX = "inp_"
_ID_DIGITS = 10

# ALSA ends a sound card's names with "(hw:<card>,<device>)". The card number
# moves when cards come and go; the device number belongs to the card.
_ALSA_CARD_NUMBER = re.compile(r"(?<=hw:)\d+(?=,\d+\)$)")


InputKind = Literal["system", "web", "sendspin", "snapcast"]
InputState = Literal["running", "silent", "failed", "idle"]


@dataclass(frozen=True, kw_only=True)
class KnownInput:
    """An audio input, whether or not it is there now."""

    id: str
    host_api: str
    name: str

    @property
    def full_name(self) -> str:
        """The name LedFx stores and v1 shows."""
        return f"{self.host_api}: {self.name}"

    @property
    def kind(self) -> InputKind:
        if self.host_api == WEB_AUDIO:
            return "web"
        if self.host_api == SENDSPIN:
            return "sendspin"
        if self.host_api == SNAPCAST:
            return "snapcast"
        return "system"


@dataclass(frozen=True, kw_only=True)
class AudioInput(KnownInput):
    """An audio input as listed now. index is the number that v1 and
    PortAudio know it by."""

    index: int
    # How many inputs in the list had this very name. It says nothing of this one.
    alike: int = field(default=1, compare=False)


@dataclass(frozen=True)
class InputStatus:
    """The audio inputs, and what LedFx does with them."""

    inputs: tuple[AudioInput, ...]
    # The chosen input when it isn't there now.
    missing: KnownInput | None
    chosen_id: str | None
    active_id: str | None
    state: InputState
    reason: Told | None
    # Why the beat isn't found in the chosen way.
    beat_reason: Told | None


def split_name(full_name: str) -> tuple[str, str]:
    """The host API and the name in a name as LedFx stores it."""
    host_api, separator, name = full_name.partition(": ")
    if not separator:
        return "", full_name
    return host_api, name


def recognised_name(full_name: str) -> str:
    """What stays the same in an input's name while it comes and goes."""
    host_api, _name = split_name(full_name)
    if host_api == "ALSA":
        return _ALSA_CARD_NUMBER.sub("", full_name)
    return full_name


def input_id(full_name: str, number: int = 1) -> str:
    """The id of the input with this name. number tells inputs with the same
    recognised name apart: 1 for the first in the list."""
    known_by = f"{recognised_name(full_name)}\0{number}"
    digest = hashlib.sha256(known_by.encode("utf-8", "surrogatepass")).hexdigest()
    return _ID_PREFIX + digest[:_ID_DIGITS]


def list_inputs(names: Mapping[int, str]) -> tuple[AudioInput, ...]:
    """The inputs with these names by index, in the order of the list."""
    seen: Counter[str] = Counter()
    alike = Counter(names.values())
    inputs: list[AudioInput] = []
    for index, full_name in names.items():
        recognised = recognised_name(full_name)
        seen[recognised] += 1
        host_api, name = split_name(full_name)
        inputs.append(
            AudioInput(
                id=input_id(full_name, seen[recognised]),
                host_api=host_api,
                name=name,
                index=index,
                alike=alike[full_name],
            )
        )
    return tuple(inputs)


def find_very_same(
    inputs: Sequence[AudioInput], before: AudioInput
) -> AudioInput | None:
    """The very input that was listed as before, or None, never one like it. If
    fewer have its name now, its id can have gone to another one."""
    if recognised_name(before.full_name) != before.full_name:
        return find_same_card(inputs, before)
    same_id = (i for i in inputs if i.id == before.id and i.alike >= before.alike)
    return next(same_id, None)


def find_same_card(
    inputs: Sequence[AudioInput], before: AudioInput
) -> AudioInput | None:
    """The sound card that was listed as before and is still plugged in, or
    None, also for any other kind of input. It keeps its card number while
    LedFx runs. Its id can change: that counts the equal cards."""
    if recognised_name(before.full_name) == before.full_name:
        return None
    for candidate in inputs:
        if candidate.full_name == before.full_name:
            return candidate
    return None


def find_input(
    inputs: Sequence[AudioInput], full_name: str, id: str | None, index: int | None
) -> AudioInput | None:
    """The input that was stored with this name, id and index, or None.

    Only an input with the same recognised name will do. Of several, it is
    the one with the id, then the one that still has the index, then the one
    with the very same name, then the first."""
    recognised = recognised_name(full_name)
    alike = [i for i in inputs if recognised_name(i.full_name) == recognised]
    for candidate in alike:
        if candidate.id == id:
            return candidate
    same_name = [i for i in alike if i.full_name == full_name]
    for candidate in same_name:
        if candidate.index == index:
            return candidate
    return next(iter(same_name or alike), None)


def find_again(inputs: Sequence[AudioInput], before: AudioInput) -> AudioInput | None:
    """The input that an earlier list had as before, or None."""
    return find_same_card(inputs, before) or find_input(
        inputs, before.full_name, before.id, before.index
    )
