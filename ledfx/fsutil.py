"""Durability helpers for files that must survive a crash."""

import contextlib
import os
import tempfile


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
    """Replace the file at path: after a crash it holds its old text or all of
    the new one. Only its owner can read it. Raises OSError, or ValueError
    when UTF-8 can't hold the text."""
    directory = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(
        dir=directory, prefix=f".{os.path.basename(path)}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
        fsync_directory(directory)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
