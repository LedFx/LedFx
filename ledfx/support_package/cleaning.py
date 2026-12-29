"""Makes a text fit for everybody to read, from a list of what may be in it.

What a user or a device said is taken apart. A part stays if it is in LedFx's own code
(ledfx.support_package.own_texts), or a short number. A name or an address that is
known becomes its word, and the rest becomes [...]. So what nobody thought of is left
out, and not let through.

still_private() looks through the finished text in another way, as a last check.
"""

import ipaddress
import re
from collections.abc import Callable, Iterable, Iterator
from typing import Literal, NamedTuple

from ledfx.support_package.own_texts import OwnTexts
from ledfx.support_package.private_values import (
    LEFT_OUT,
    SHORTEST_SECRET_INSIDE,
    PrivateValues,
    forms_of,
    is_public_address,
)

# A longer value is a whole list or answer of a device. Its start says what it was.
_LONGEST_VALUE = 2000
_MOST_DIGITS = 6

_URL = r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s'\"<>\\]+"
_EMAIL = r"[^\s@'\"<>(),;:=]+@[^\s@'\"<>(),;:]+"
_MAC = r"(?<![\w:-])[0-9A-Fa-f]{2}(?P<gap>[:-])(?:[0-9A-Fa-f]{2}(?P=gap)){4}[0-9A-Fa-f]{2}(?![\w:-])"
_MAC_WITHOUT_COLONS = r"(?<!\w)[0-9A-Fa-f]{12}(?!\w)"
_IPV6 = r"(?<![\w:.])[0-9A-Fa-f]{0,4}:[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*(?:%[\w.-]+)?"
_IPV4 = r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?!\w|\.\d|-[A-Za-z])"
_HOST = r"(?<![\w.-])(?:[\w-]+\.)+(?:local|lan|home|internal|box|arpa|localdomain|com|net|org|io|de|dev|app|me|tv)\.?(?![\w-])"
_PLACES = re.compile(
    f"(?P<url>{_URL})|(?P<email>{_EMAIL})|(?P<mac>{_MAC})|(?P<bare>{_MAC_WITHOUT_COLONS})"
    f"|(?P<ipv6>{_IPV6})|(?P<ipv4>{_IPV4})|(?P<host>{_HOST})",
    re.IGNORECASE,
)
_VERSION = r"\d+(?:\.\d+){1,3}(?:[-.]?(?:dev|rc|alpha|beta|post|a|b)\.?\d*)?"
_NUMBER = (
    rf"0x[0-9A-Fa-f]{{1,4}}|\d{{1,{_MOST_DIGITS}}}"
    r"(?:x\d{1,4}|ms|s|fps|Hz|kHz|dB|KB|MB|kB|D|px)?"
)
_PARTS = re.compile(
    rf"(?P<version>(?<![\w.]){_VERSION}(?![\w]))|(?P<word>\w+(?:\.\w+)*)|(?P<between>[ -/:-@\[-`{{-~]+)"
    r"|(?P<other>.)",
    re.DOTALL,
)
_FRACTION = re.compile(rf"\d{{1,{_MOST_DIGITS}}}\.\d+(?:e-?\d+)?|\d(?:\.\d+)?e-?\d+")
_SHORT_NUMBER = re.compile(_NUMBER)
# Several in a row, with what stands between them, say no more than one.
_LEFT_OUT_IN_A_ROW = re.compile(r"\[\.\.\.\](?:[\s/\\.,:;_@%&=?#'\"-]*\[\.\.\.\])+")
_PLACEHOLDER = re.compile(
    r"\[(?:Address|Color|Computer|Connection|Effect|Folder|Gradient|Hub|Light|Playlist"
    r"|Preset|Scene|Sound input|Sound range|Sound server|User|Venue) \d+\]|\[\.\.\.\]"
)


class _Span(NamedTuple):
    start: int
    end: int
    shown: str
    what: Literal["replaced", "secret", "own text"] = "replaced"


def _pattern_for(forms: Iterable[str], shortest_inside: int | None) -> re.Pattern[str]:
    """Finds each of forms, the longest first. One that has at least shortest_inside
    characters also counts within a word."""
    within, alone = _Tree(), _Tree()
    for form in forms:
        if shortest_inside is not None and len(form) >= shortest_inside:
            within.add(form, "")
        elif _is_word(form[0]):
            alone.add(form, r"(?!\w)" if _is_word(form[-1]) else "")
        else:
            within.add(form, r"(?!\w)" if _is_word(form[-1]) else "")
    patterns = []
    if within.next:
        patterns.append(within.pattern())
    if alone.next:
        patterns.append(rf"(?<!\w){alone.pattern()}")
    # Without one, a pattern that finds nothing.
    return re.compile("|".join(patterns) or r"(?!)", re.IGNORECASE)


class _Tree:
    """Many texts in one pattern that goes on only with those that still fit. With a
    simple list of a hundred lights, each letter of the log would be compared to all."""

    _DEEPEST = 40  # the rest of a longer text stands there whole

    def __init__(self) -> None:
        self.next: dict[str, _Tree] = {}
        self.ends: set[str] = set()

    def add(self, text: str, end: str) -> None:
        tree = self
        for letter in text[: self._DEEPEST]:
            small = letter.lower()
            tree = tree.next.setdefault(small if len(small) == 1 else letter, _Tree())
        tree.ends.add(re.escape(text[self._DEEPEST :]) + end)

    def pattern(self) -> str:
        ways = [
            re.escape(letter) + tree.pattern() for letter, tree in self.next.items()
        ]
        ways += sorted(self.ends, key=len, reverse=True)
        return ways[0] if len(ways) == 1 else f"(?:{'|'.join(ways)})"


def _is_word(character: str) -> bool:
    return character.isalnum() or character == "_"


class Cleaner:
    """Cleans the texts of one support package.

    texts: all that it is going to clean, so that it only looks for what is there. A
    big setup has thousands of names and forms, and a log thousands of lines."""

    def __init__(
        self, private: PrivateValues, own: OwnTexts, texts: Iterable[str]
    ) -> None:
        self._private = private
        self._own = own
        self._cleaned: dict[str, str] = {}
        self._said: set[str] = set()
        everything = "\0".join(texts).casefold()

        def there(text: str) -> list[str]:
            return [form for form in forms_of(text) if form.casefold() in everything]

        self._words = {
            form.casefold(): word
            for name, word in private.names.items()
            for form in there(name)
        }
        self._names = _pattern_for(self._words, None)
        self._secrets = _pattern_for(
            {form for secret in private.secrets for form in there(secret)},
            SHORTEST_SECRET_INSIDE,
        )

    def value(self, text: str) -> str:
        """What everybody may read of a text by a user, a device or a library."""
        known = self._cleaned.get(text)
        if known is None:
            known = self._cleaned[text] = self._clean(text)
        return known

    def name(self, text: str) -> str:
        """The word for a whole text that should be a name."""
        return self._private.known_word(text) or LEFT_OUT

    def is_own_word(self, text: str) -> bool:
        return text in self._own.words

    def address(self, host: str) -> str:
        """The word for an address. The same one for each way to write it."""
        plain = host.strip().strip("[]").rstrip(".")
        if is_public_address(plain):
            return plain
        zoneless = plain.partition("%")[0]
        try:
            plain = str(ipaddress.ip_address(zoneless))
        except ValueError:
            digits = re.sub(r"[:-]", "", plain)
            if re.fullmatch(r"[0-9A-Fa-f]{12}", digits):
                plain = digits.lower()
        else:
            if is_public_address(plain):
                return plain
        return self._private.word_for("Address", plain)

    def own_text(self, text: str) -> str:
        """text, which is from LedFx's own code: the last check may meet it."""
        self._said.add(text)
        return text

    # ---- one text ----

    def _clean(self, text: str) -> str:
        if (word := self._private.known_word(text)) is not None:
            return word
        if text in self._own.whole_values:
            return text
        cut = ""
        if len(text) > _LONGEST_VALUE:
            # Not in the middle of something, whose start nobody would know again.
            text = re.sub(r"\S*$", "", text[:_LONGEST_VALUE])
            cut = LEFT_OUT
        shown: list[str] = []
        at = 0
        for span in _without_overlap(self._spans(text)):
            shown += [self._unknown(text[at : span.start]), span.shown]
            at = span.end
        shown += [self._unknown(text[at:]), cut]
        return _LEFT_OUT_IN_A_ROW.sub(LEFT_OUT, "".join(shown))

    def _spans(self, text: str) -> Iterator[_Span]:
        for found in self._secrets.finditer(text):
            yield _Span(found.start(), found.end(), LEFT_OUT, "secret")
        for found in self._names.finditer(text):
            word = self._words.get(found[0].casefold(), LEFT_OUT)
            if found[0].isdigit() or found[0].casefold() in self._own.words:
                # Such as a light called "a": the sentence around a [Light 1] in
                # each such place would tell what it is called.
                word = LEFT_OUT
            yield _Span(found.start(), found.end(), word)
        for found in _PLACES.finditer(text):
            span = self._place(found)
            if span is not None:
                yield span
        for start, end in self._own.phrases_in(text):
            yield _Span(start, end, self.own_text(text[start:end]), "own text")

    def _place(self, found: re.Match[str]) -> _Span | None:
        start, end = found.span()
        kind, place = found.lastgroup, found[0]
        if kind == "url":
            return _Span(start, end, self._url(place))
        if kind == "email":
            return _Span(start, end, LEFT_OUT)
        if kind in ("ipv6", "ipv4"):
            place = place.rstrip(".")
            try:
                ipaddress.ip_address(place.partition("%")[0])
            except ValueError:
                return None  # a time, or a version
        if kind == "bare" and place.isdigit():
            return _Span(start, end, LEFT_OUT)
        return _Span(start, start + len(place), self.address(place))

    def _url(self, url: str) -> str:
        scheme, _, rest = url.partition("://")
        place = re.split(r"[/?#]", rest, maxsplit=1)[0]
        path = rest[len(place) :]
        place = place.rpartition("@")[2]
        found = re.fullmatch(r"(\[[^\]]*\]|[^:]*)(?::(\d{1,5}))?\W*", place)
        host, port = found.groups() if found is not None else (place, None)
        shown = self.address(host) if host else LEFT_OUT
        scheme = scheme if scheme.lower() in self._own.words else LEFT_OUT
        return (
            f"{scheme}://{shown}"
            + (f":{port}" if port else "")
            + (f"/{LEFT_OUT}" if len(path) > 1 else path[:1])
        )

    def _unknown(self, text: str) -> str:
        """What stays of a text in which nothing was recognised."""
        return "".join(self._part(part) for part in _PARTS.finditer(text))

    def _part(self, part: re.Match[str]) -> str:
        said = part[0]
        if part["between"] is not None or part["version"] is not None:
            return said
        if part["word"] is None:
            return " " if said.isspace() else LEFT_OUT
        if said in self._own.words or said in self._own.modules:
            return said
        if said.isascii() and (
            _SHORT_NUMBER.fullmatch(said) or _FRACTION.fullmatch(said)
        ):
            return said
        return LEFT_OUT

    # ---- the last check ----

    def still_private(self, finished: str) -> tuple[str, int]:
        """A finished text again, without anything private that is in it after all,
        and how often there was. There should be none: it does not trust the rest."""
        found = 0

        def leave_out(_found: re.Match[str]) -> str:
            nonlocal found
            found += 1
            return LEFT_OUT

        # Without LedFx's own words, and with them for a name that has one in it.
        patterns: list[tuple[re.Pattern[str], bool]] = []
        folded = finished.casefold()
        said = "\n".join(self._said)

        def is_own(form: str, shortest_inside: int | None) -> bool:
            if form in self._own.words or form.strip().isdigit():
                return True
            return _pattern_for([form], shortest_inside).search(said) is not None

        for texts, shortest_inside in (
            (self._private.secrets, SHORTEST_SECRET_INSIDE),
            (self._private.names, None),
        ):
            there = {
                form
                for text in texts
                for form in forms_of(text)
                if form.casefold() in folded and not is_own(form, shortest_inside)
            }
            has_word = {form for form in there if _PLACEHOLDER.search(form)}
            whole_word = {form for form in there if _PLACEHOLDER.fullmatch(form)}
            patterns += [
                (_pattern_for(has_word - whole_word, shortest_inside), True),
                (_pattern_for(there - has_word, shortest_inside), False),
            ]
        # Line by line: nothing else in LedFx runs while one search does, and one
        # through megabytes would hold up the lights.
        lines = finished.splitlines(keepends=True)
        for pattern, also_in_words in patterns:
            for number, line in enumerate(lines):
                lines[number] = (
                    pattern.sub(leave_out, line)
                    if also_in_words
                    else _outside_words(pattern, leave_out, line)
                )
        return "".join(lines), found


def _outside_words(
    pattern: re.Pattern[str],
    leave_out: Callable[[re.Match[str]], str],
    text: str,
) -> str:
    """text with leave_out for what pattern finds between LedFx's words."""
    shown: list[str] = []
    at = 0
    for word in _PLACEHOLDER.finditer(text):
        shown += [pattern.sub(leave_out, text[at : word.start()]), word[0]]
        at = word.end()
    shown.append(pattern.sub(leave_out, text[at:]))
    return "".join(shown)


def _which_counts(one: _Span, other: _Span) -> _Span:
    for span, own in ((one, other), (other, one)):
        # LedFx's own text is shown as it is, so not if a password is a part of it.
        if span.what == "secret" and own.what == "own text":
            return span
    return max(one, other, key=lambda span: span.end - span.start)


def _without_overlap(spans: Iterable[_Span]) -> Iterator[_Span]:
    """The spans from left to right. Two that overlap become one, and the longer one
    says what is shown for it."""
    waiting: _Span | None = None
    for span in sorted(spans, key=lambda span: (span.start, -span.end)):
        if waiting is None or span.start >= waiting.end:
            if waiting is not None:
                yield waiting
            waiting = span
            continue
        counts = _which_counts(waiting, span)
        end = max(waiting.end, span.end)
        waiting = _Span(waiting.start, end, counts.shown, counts.what)
    if waiting is not None:
        yield waiting
