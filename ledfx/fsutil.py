"""Helpers for writing files: that they survive a crash, and hold any text."""

import contextlib
import os
import tempfile

# The errors= for JSON as UTF-8, in a file or an answer. Text that was cut in
# the middle of an emoji holds half of it, which UTF-8 has no bytes for. Python
# then writes "\ud83d", which is also how JSON spells it, so it reads back the
# same.
HALF_AN_EMOJI_AS_JSON = "backslashreplace"


def escape_half_an_emoji(text: str) -> str:
    """text with half an emoji as "\\ud83d". For the message of a validator's
    error: pydantic can't pass on one that holds the half itself."""
    return text.encode(errors=HALF_AN_EMOJI_AS_JSON).decode()


def fsync_directory(directory: str | os.PathLike[str]) -> None:
    """Persist a rename or new file in `directory`.

    fsync on the file alone does not persist its directory entry on POSIX.
    Windows can't open a directory with os.open, and NTFS journals the rename,
    so this is a no-op there. Failure is ignored: the data is already written.
    """
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_atomically(path: str, text: str) -> None:
    """Replace the JSON file at path: after a crash it holds its old text or
    all of the new one. Only its owner can read it. Raises OSError."""
    directory = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(
        dir=directory, prefix=f".{os.path.basename(path)}.", suffix=".tmp"
    )
    try:
        with os.fdopen(
            descriptor, "w", encoding="utf-8", errors=HALF_AN_EMOJI_AS_JSON
        ) as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
        fsync_directory(directory)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
