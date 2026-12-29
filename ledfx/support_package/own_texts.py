"""What LedFx's own code says, to tell it from what a user or a device said.

The texts and words here are in LedFx's code and in that of its libraries, which
everybody can read. So they can be in a support package, and nothing else can that
isn't recognised in another way (ledfx.support_package.cleaning).

They are read from the compiled modules, which the apps for Windows and Mac have too:
those have no source files to look at.
"""

import builtins
import errno
import logging
import os
import re
import sys
from collections.abc import Iterable, Iterator, Sequence
from importlib import metadata
from importlib.util import find_spec
from types import CodeType

_LOGGER = logging.getLogger(__name__)

# The libraries whose errors end up in LedFx's log.
_LIBRARIES = frozenset(
    {
        "PIL",
        "aiohttp",
        "aiosendspin",
        "asyncio",
        "audio_hotplug",
        "flux_led",
        "icmplib",
        "json",
        "ledfx",
        "ledfx_senders",
        "lifx",
        "loopback",
        "openrgb",
        "paho",
        "requests",
        "serial",
        "socket",
        "sounddevice",
        "ssl",
        "urllib3",
        "xled",
        "zeroconf",
    }
)

# Words that say nothing about anybody, for errors that no code of these has whole.
_PLAIN_WORDS = frozenset(
    [
        "a",
        "after",
        "all",
        "an",
        "and",
        "are",
        "at",
        "be",
        "before",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "no",
        "none",
        "not",
        "of",
        "off",
        "on",
        "only",
        "or",
        "out",
        "so",
        "than",
        "that",
        "the",
        "then",
        "there",
        "this",
        "to",
        "was",
        "were",
        "when",
        "which",
        "while",
        "will",
        "with",
        "without",
        "address",
        "again",
        "already",
        "answer",
        "available",
        "bytes",
        "call",
        "certificate",
        "closed",
        "connect",
        "connected",
        "connecting",
        "connection",
        "count",
        "disconnected",
        "error",
        "errno",
        "exceeded",
        "expected",
        "failed",
        "failure",
        "false",
        "file",
        "found",
        "got",
        "host",
        "invalid",
        "line",
        "lost",
        "max",
        "message",
        "missing",
        "null",
        "number",
        "of",
        "open",
        "port",
        "protocol",
        "read",
        "refused",
        "request",
        "reset",
        "response",
        "retry",
        "seconds",
        "gaierror",
        "server",
        "socket",
        "status",
        "stopped",
        "timed",
        "timeout",
        "true",
        "type",
        "unable",
        "unexpected",
        "unknown",
        "unreachable",
        "value",
        "version",
        "write",
        "fps",
        "ms",
        "Hz",
        "kHz",
        "default",
        "False",
        "None",
        "True",
        "Errno",
        "Error",
        "WinError",
        "http",
        "https",
        "mqtt",
        "ssl",
        "tcp",
        "tls",
        "udp",
        "ws",
        "wss",
        "HTTP",
        "HTTPS",
        "JSON",
        "SSL",
        "TCP",
        "TLS",
        "UDP",
        "URL",
        "config.json",
        "ledfx.log",
        "ledfx.exe",
        "LedFx.exe",
        "Linux",
        "Windows",
        "Darwin",
        "CPython",
        "x86_64",
        "AMD64",
        "arm64",
        "aarch64",
        "armv7l",
        "DDP",
        "E131",
        "E1",
        "DNRGB",
        "DRGB",
        "RGB",
        "RGBW",
        "WLED",
        "LedFx",
        "ledfx",
        "LED",
        "LEDs",
    ]
)

# What stands for a value in a text: %s and %-30s, or {name}.
_HOLE = re.compile(r"%(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[sdrfxXgeiu]|\{[^{}]*\}")
# In a line of the log, only the first kind does.
_LOG_HOLE = re.compile(r"%(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[sdrfxXgeiu]")
_WORD = re.compile(r"[^\W\d_]{2,}")
_LONGEST = 1000
_FEWEST_WORDS = 3
_EXCEPTION = re.compile(
    r"[A-Z]\w*(?:Error|Exception|Interrupt|Timeout|Refused|Warning)"
)


def _constants(code: CodeType) -> Iterator[str]:
    """Every text in code, and in the functions and classes in it."""
    waiting: list[object] = [code]
    while waiting:
        one = waiting.pop()
        if isinstance(one, str):
            yield one
        elif isinstance(one, (tuple, frozenset)):
            waiting.extend(one)
        elif isinstance(one, CodeType):
            waiting.extend(one.co_consts)


def _functions(code: CodeType) -> Iterator[str]:
    """The name of each function and class in code."""
    yield code.co_name
    for one in code.co_consts:
        if isinstance(one, CodeType):
            yield from _functions(one)


def _code_of(module: str) -> CodeType | None:
    try:
        spec = find_spec(module)
        read = getattr(None if spec is None else spec.loader, "get_code", None)
        code = None if read is None else read(module)
    except Exception:  # noqa: BLE001 - any module can fail; it is only less to know
        return None
    return code if isinstance(code, CodeType) else None


class LogText:
    """A text of a logging call, such as "Device %s: %s", with its values taken out."""

    def __init__(self, text: str) -> None:
        self.parts = [part.replace("%%", "%") for part in _LOG_HOLE.split(text)]
        self.weight = sum(len(part) for part in self.parts)

    def values_in(self, line: str) -> list[str] | None:
        """What line has in the places of the values, or None if it isn't this text."""
        first, *rest = self.parts
        if not line.startswith(first):
            return None
        if not rest:
            return [] if line == first else None
        at = len(first)
        values: list[str] = []
        for part in rest[:-1]:
            # An empty part between two values: the first value gets nothing.
            found = line.find(part, at)
            if found < 0:
                return None
            values.append(line[at:found])
            at = found + len(part)
        end = len(line) - len(rest[-1])
        if end < at or not line.endswith(rest[-1]):
            return None
        values.append(line[at:end])
        return values


class OwnTexts:
    """The texts, words and modules of LedFx's own code and its libraries'."""

    def __init__(
        self, extra_words: Iterable[str] = (), whole_values: Iterable[str] = ()
    ) -> None:
        """extra_words: more words that a text can have. whole_values: what a value of
        a line can be, but not a part of it, such as the name of an effect."""
        self.whole_values = _libraries() | frozenset(whole_values)
        self._log_texts: dict[str, list[LogText]] = {}
        self.modules = frozenset(
            name
            for name in list(sys.modules)
            if name.partition(".")[0] in _LIBRARIES
            and not name.startswith("requests.packages.")
        ) | {"ledfx.__main__"}  # python -m ledfx knows it by another name
        self._texts: dict[str, list[str]] = {}
        functions: set[str] = {"<module>"}
        for name in self.modules:
            code = _code_of(name)
            self._texts[name] = [] if code is None else list(_constants(code))
            functions.update(() if code is None else _functions(code))
        self.functions = frozenset(functions)
        everything = {text for texts in self._texts.values() for text in texts}
        everything |= {os.strerror(number) for number in errno.errorcode}
        everything |= _texts_of_the_system()
        self.words = (
            _PLAIN_WORDS
            | frozenset(extra_words)
            | frozenset(errno.errorcode.values())
            | {name for name in dir(builtins) if _EXCEPTION.fullmatch(name)}
            | {text for text in everything if _EXCEPTION.fullmatch(text)}
        )
        # The phrases by their first word, the longest first.
        self._phrases: dict[str, list[str]] = {}
        for phrase in sorted(_phrases_in(everything), key=len, reverse=True):
            first = _WORD.search(phrase)
            if first is not None:
                self._phrases.setdefault(first[0], []).append(phrase)

    def log_texts(self, module: str) -> Sequence[LogText]:
        """What module's lines in the log can say, the most telling first."""
        known = self._log_texts.get(module)
        if known is None:
            # Some libraries log everything in the name of the package.
            texts = {
                text
                for name, texts in self._texts.items()
                if name == module
                or (name.startswith(f"{module}.") and not module.startswith("ledfx"))
                for text in texts
                if _says(text)
            }
            known = sorted(
                map(LogText, texts), key=lambda text: text.weight, reverse=True
            )
            self._log_texts[module] = known
        return known

    def phrases_in(self, text: str) -> Iterator[tuple[int, int]]:
        """Where text has a phrase of LedFx's own."""
        for word in _WORD.finditer(text):
            for phrase in self._phrases.get(word[0], ()):
                if text.startswith(phrase, word.start()):
                    yield word.start(), word.start() + len(phrase)
                    break


def _texts_of_the_system() -> set[str]:
    """What the system says of the network's errors, which no Python code has."""
    texts = {
        "Name or service not known",
        "No address associated with hostname",
        "Temporary failure in name resolution",
        "nodename nor servname provided, or not known",
        "certificate verify failed: self-signed certificate",
        "certificate verify failed: unable to get local issuer certificate",
        "wrong version number",
    }
    if sys.platform == "win32":
        import ctypes

        # In the language of this Windows. 10000 and more are those of the network.
        for number in (*range(1, 200), *range(10000, 10113), *range(11001, 11005)):
            texts.add(ctypes.FormatError(number))
    return texts


def _libraries() -> frozenset[str]:
    """The packages that LedFx needs, and those that they need. Not all that are there:
    somebody may have installed one of their own."""
    found: set[str] = set()
    waiting = ["ledfx"]
    while waiting:
        name = waiting.pop()
        try:
            needed = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        if needed.name in found:
            continue
        found.add(needed.name)
        for requirement in needed.requires or ():
            said = re.match(r"[\w.-]+", requirement)
            if said is not None:
                waiting.append(said[0])
    return frozenset(found)


def _says(text: str) -> bool:
    """Whether a text can be known again by what it says around its values."""
    if len(text) > _LONGEST or "\n" in text:
        return False
    return len(_WORD.findall(_LOG_HOLE.sub(" ", text))) >= 2


def _phrases_in(texts: Iterable[str]) -> set[str]:
    """The parts of texts between their values, from the first word to the last."""
    phrases: set[str] = set()
    for text in texts:
        if len(text) > _LONGEST:
            continue
        for part in re.split(r"\n", _HOLE.sub("\n", text)):
            words = list(_WORD.finditer(part))
            if len(words) >= _FEWEST_WORDS:
                phrases.add(part[words[0].start() : words[-1].end()])
    return phrases
