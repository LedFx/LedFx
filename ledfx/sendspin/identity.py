"""Persistent Sendspin identity shared by streams in one config directory."""

import asyncio
import logging
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from aiosendspin.noise import (
    ClientPairingStore,
    FileClientPairingStore,
    Identity,
    InMemoryClientPairingStore,
    b64url_decode,
)

from ledfx.fsutil import fsync_directory

_LOGGER = logging.getLogger(__name__)


def _read_identity(path: Path) -> Identity:
    return Identity.from_private_bytes(b64url_decode(path.read_text("ascii").strip()))


def load_or_create_identity(directory: Path) -> Identity:
    """Publish a complete private key atomically, retaining any concurrent winner."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "sendspin_identity"
    corrupt = False
    try:
        return _read_identity(path)
    except FileNotFoundError:
        pass
    except ValueError:  # also text that is not ASCII
        _LOGGER.warning("Replacing unreadable Sendspin identity at %s", path)
        corrupt = True

    identity = Identity.generate()
    # mkstemp creates the private key file with mode 0600. Linking the completed
    # file avoids exposing an empty/partial key or replacing another stream's key.
    descriptor, temporary_name = tempfile.mkstemp(dir=directory, prefix=".sendspin-")
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as key_file:
            key_file.write(identity.private_b64u)
            key_file.flush()
            os.fsync(key_file.fileno())
        if corrupt:
            os.replace(temporary_path, path)
        else:
            try:
                os.link(temporary_path, path)
            except FileExistsError:
                return _read_identity(path)
            except OSError:
                # Filesystems without hard links (FAT, some SMB/FUSE mounts).
                os.replace(temporary_path, path)
        fsync_directory(directory)
        return identity
    finally:
        temporary_path.unlink(missing_ok=True)


async def load_identity_and_pairings(
    config_dir: str | None,
) -> tuple[Identity, ClientPairingStore]:
    """The client identity and the pairing store of a config directory."""
    identity: Identity | None = None
    pairing_store: ClientPairingStore | None = None
    # A read failure must not block connecting: the reconnect loop would
    # retry it forever. Fall back to a session-only identity/pairing store.
    if config_dir:
        directory = Path(config_dir)
        try:
            identity = await asyncio.to_thread(load_or_create_identity, directory)
        except OSError as err:
            _LOGGER.warning(
                "Sendspin identity unavailable (%s); using a temporary one", err
            )
        try:
            pairing_store = await FileClientPairingStore.open(
                directory / "sendspin_pairings.json"
            )
        except (OSError, ValueError, TypeError, KeyError) as err:
            _LOGGER.warning(
                "Sendspin pairing store unavailable (%s); pairings won't be saved",
                err,
            )
    if identity is None:
        identity = Identity.generate()
    if pairing_store is None:
        pairing_store = InMemoryClientPairingStore()
    pairing_config = await pairing_store.get_pairing_config()
    if not pairing_config.unpaired_access_enabled:
        try:
            await pairing_store.store_pairing_config(
                replace(pairing_config, unpaired_access_enabled=True)
            )
        except OSError as err:  # it holds for this session all the same
            _LOGGER.warning("Sendspin pairing settings couldn't be saved: %s", err)
    return identity, pairing_store
