"""LedFx's log for a support package, made from ledfx.log.json (ledfx.log_records)."""

import datetime
import errno
import json
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import suppress
from typing import NamedTuple

from ledfx.log_records import Named, Said
from ledfx.support_package.cleaning import LEFT_OUT, Cleaner, Plain
from ledfx.support_package.pause import pause
from ledfx.support_package.shipped import is_shipped

_LINES_AT_ONCE = 50

# The libraries that have a part in LedFx's faults, beside Python's own.
_LIBRARIES = frozenset(
    [
        "PIL",
        "aiohttp",
        "aiosendspin",
        "audio_hotplug",
        "flux_led",
        "ledfx_senders",
        "lifx",
        "mss",
        "numpy",
        "openrgb",
        "paho",
        "pydantic",
        "requests",
        "serial",
        "sounddevice",
        "urllib3",
        "xled",
        "zeroconf",
    ]
)
# The place of a value: %s, %-30s and %(name)s, or {name} in a Message.
_PLACE = re.compile(
    r"%(?:\((?P<name>\w+)\))?(?P<how>[-#0 +]*\d*(?:\.\d+)?)(?P<kind>[sdrfxXgeiu%])"
)
_PLACE_IN_MESSAGE = re.compile(r"\{(?P<name>\w+)[^{}]*\}")


class Line(NamedTuple):
    shown: str
    own_texts: list[str]
    values: list[str]


class _Writer:
    """Puts one line together again, and remembers what it is made of."""

    def __init__(self, cleaner: Cleaner) -> None:
        self._cleaner = cleaner
        self.own_texts: list[str] = []
        self.values: list[str] = []

    def value(self, value: object) -> str:
        # These two are never from a stored line, where each value is as JSON has it.
        if isinstance(value, Plain):
            self.own_texts.append(value)
            return value
        if isinstance(value, Named):
            return self._name(value)
        if isinstance(value, Mapping):
            if "error" in value:
                return self.error(value)
            if "stack" in value:
                return "\n".join(_stack(value["stack"]))
            if "version" in value:
                return self._keep(self._cleaner.version(str(value["version"])))
            if "name" in value:
                return self._name(str(value["name"]))
            if "text" in value:
                return self.text(value["text"], value.get("values"))
            return LEFT_OUT
        if isinstance(value, list):
            return f"[{', '.join(self.value(one) for one in value)}]"
        return self._keep(str(self._cleaner.value(value)))

    def _name(self, name: str) -> str:
        return self._keep(self._cleaner.word(name) or LEFT_OUT)

    def _keep(self, shown: str) -> str:
        self.values.append(shown)
        return shown

    def text(self, text: object, values: object) -> str:
        """A text of LedFx's own code, with its values in it."""
        said = str(text)
        self.own_texts.append(said)
        if isinstance(values, Mapping):
            place = _PLACE if _PLACE.search(said) else _PLACE_IN_MESSAGE
            return place.sub(
                lambda found: self.value(values.get(found["name"], {})), said
            )
        waiting = iter(values if isinstance(values, list) else ())

        def fill(found: re.Match[str]) -> str:
            if found["kind"] == "%":
                return "%"
            value = next(waiting, None)
            shown = self.value(value)
            if isinstance(value, (int, float)) and shown != LEFT_OUT:
                with suppress(TypeError, ValueError):
                    return f"%{found['how']}{found['kind']}" % self._cleaner.value(
                        value
                    )
            return shown

        return _PLACE.sub(fill, said) if values else said

    def error(self, error: Mapping[str, object]) -> str:
        """Its type, where in LedFx it came from, and what caused it."""
        of = str(error.get("of"))
        said = str(error.get("error")) if is_known(of) else LEFT_OUT
        number = error.get("errno")
        if isinstance(number, int):
            said += f" [Errno {number}] {errno.errorcode.get(number, '')}".rstrip()
        frames = list(_frames(error))
        # Somebody's own device can raise LedFx's errors with a text of its own.
        is_ours = is_shipped(frames[-1][0] if frames else of)
        if isinstance(error.get("said"), Mapping) and is_ours:
            said += f': "{self.value(error["said"])}"'
        ours = [frame for frame in frames if is_shipped(frame[0])]
        if ours:
            said += f" at {ours[-1][0]}:{ours[-1][1]}"
        cause = error.get("cause")
        if isinstance(cause, Mapping):
            said += f" from {self.error(cause)}"
        if isinstance(inner := error.get("errors"), list):
            said += f" of {'; '.join(self.value(one) for one in inner)}"
        return said


def is_known(module: str) -> bool:
    """Whether it is LedFx's, Python's or a library's: what its errors are called is
    nobody's secret."""
    top = module.partition(".")[0]
    return top in sys.stdlib_module_names or top in _LIBRARIES or is_shipped(module)


def _frames(error: Mapping[str, object]) -> Iterator[tuple[str, object]]:
    frames = error.get("frames")
    for frame in frames if isinstance(frames, list) else ():
        if isinstance(frame, list) and len(frame) == 2:
            yield str(frame[0]), frame[1]


def _stack(frames: object) -> Iterator[str]:
    """Where a thread was, but nothing about code that isn't LedFx's, Python's or a
    library's."""
    for module, function, line in frames if isinstance(frames, list) else ():
        yield (
            f"    {module}:{line} {function}" if is_known(module) else f"    {LEFT_OUT}"
        )


def shown_text(said: Said, cleaner: Cleaner) -> Line:
    """A text of LedFx's own with its values, as a line."""
    writer = _Writer(cleaner)
    shown = writer.text(said.text, list(said.values))
    return Line(shown, writer.own_texts, writer.values)


def shown_lines(records: Iterable[bytes], cleaner: Cleaner) -> Iterator[Line]:
    for number, record in enumerate(records, 1):
        if number % _LINES_AT_ONCE == 0:
            pause()
        try:
            parts = json.loads(record)
            when = datetime.datetime.fromtimestamp(parts["time"])
            yield _line(parts, f"{when:%Y-%m-%d %H:%M:%S.%f}"[:-3], cleaner)
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            continue  # half a line: the disk was full, or the computer lost its power


def _line(parts: Mapping[str, object], when: str, cleaner: Cleaner) -> Line:
    writer = _Writer(cleaner)
    module = "ledfx.__main__" if parts["module"] == "__main__" else str(parts["module"])
    # A module of somebody's own can log in the name of one of LedFx's.
    is_ours = is_shipped(module) and parts["file"] in (
        module.rpartition(".")[2],
        "__init__",
    )
    if is_ours:
        said = writer.text(parts["text"], parts["values"])
        place = f"{module}:{parts['line']}"
    elif is_known(module) and not module.startswith("ledfx."):
        said, place = "a line of a library", module
    else:
        said, place = LEFT_OUT, LEFT_OUT
    lines = [f"{when} {place:<36} {parts['level']:<8} {said}"]
    error = parts.get("error")
    if isinstance(error, Mapping):
        lines += [
            f"    {name}:{number}" if is_known(name) else f"    {LEFT_OUT}"
            for name, number in _frames(error)
        ]
        lines.append(f"    {writer.error(error)}")
    return Line("\n".join(lines), writer.own_texts, writer.values)
