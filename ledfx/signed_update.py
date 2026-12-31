"""Proves that an update is ours, before Velopack gets anything of it. What it gets then
comes from signed_package() alone."""

import logging
from collections.abc import Mapping
from http.client import HTTPException, IncompleteRead
from urllib.parse import urlsplit
from urllib.request import Request

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA384
from packaging.version import Version

from ledfx.consts import PROJECT_VERSION
from ledfx.errors import Conflict, NotReady
from ledfx.log_records import VersionText
from ledfx.messages import Message, Sentence
from ledfx.update_list import (
    MAX_LIST_BYTES,
    PublicKeys,
    Signature,
    SignedPackage,
    UpdateRefused,
    checked_version,
    list_name,
    package_in,
    read_list,
    signed_bytes,
    update_source,
)
from ledfx.utilities.security_utils import (
    Server,
    error_for_log,
    safe_urlopen_within,
)

_LOGGER = logging.getLogger(__name__)

LIST_SECONDS = 15.0

NOT_ACCEPTED = Sentence(
    "update_not_accepted",
    "The update to LedFx {version} failed LedFx's check, so it won't be installed.",
)
NOT_DOWNLOADED = Sentence(
    "update_not_downloaded", "LedFx couldn't download the update to {version}."
)


def signed_package(version: str) -> SignedPackage:
    """The package that updates this LedFx to the version, as the signed list of that
    release describes it. Raises Conflict or NotReady with a sentence for people. Blocks
    for LIST_SECONDS, and longer if no DNS server answers: never on the loop."""
    try:
        source = update_source()
        if not source.keys:
            raise Conflict(
                Message(
                    "update_without_key",
                    "This copy of LedFx can't update itself because it has no key to "
                    "check updates with.",
                )
            )
        answer = download_from_github(source.address_of(version, list_name(version)))
        return check_update(
            answer, source.keys, wanted=version, running=PROJECT_VERSION
        )
    except UpdateRefused as error:
        _LOGGER.warning("Refused the update to %r: %s", VersionText(version), error)
        raise NotReady(NOT_ACCEPTED(version=version)) from error
    except (ImportError, UnsupportedAlgorithm) as error:
        _LOGGER.warning("Can't check the update to %r: %s", VersionText(version), error)
        raise Conflict(
            Message(
                "update_check_missing",
                "This copy of LedFx can't update itself because its cryptography "
                "library can't check updates.",
            )
        ) from error
    except (OSError, HTTPException, ValueError) as error:
        _LOGGER.warning(
            "No signed list of %r: %s", VersionText(version), error_for_log(error)
        )
        raise NotReady(NOT_DOWNLOADED(version=version)) from error


def check_update(
    answer: bytes, keys: Mapping[str, PublicKeys], *, wanted: str, running: str
) -> SignedPackage:
    """The package in a signed list that somebody answered with. Raises UpdateRefused
    unless one of the keys signed it, and it is the wanted version and above the running
    one."""
    if Version(checked_version(wanted)) <= Version(running):
        raise UpdateRefused(f"{wanted} is not newer than {running}")
    feed, signatures = read_list(answer)
    # Nothing reads the feed before this.
    if not any(
        signature.key in keys and _is_valid(signature, feed, keys[signature.key])
        for signature in signatures
    ):
        raise UpdateRefused("No key that LedFx knows has signed this")
    return package_in(feed, wanted)


def _is_valid(signature: Signature, feed: bytes, key: PublicKeys) -> bool:
    """Whether both signatures are. Each raises InvalidSignature if it isn't."""
    # Not at the top: a cryptography older than 48 has no ML-DSA, and LedFx starts with
    # it all the same.
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PublicKey

    try:
        # Each refuses a key of another kind, and a point of another curve.
        ecdsa_p384 = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP384R1(), key.ecdsa_p384
        )
        ml_dsa_87 = MLDSA87PublicKey.from_public_bytes(key.ml_dsa_87)
    except ValueError as error:
        raise UpdateRefused(f"The key {signature.key!r} is not one: {error}") from error
    message = signed_bytes(feed)
    try:
        ecdsa_p384.verify(signature.ecdsa_p384, message, ec.ECDSA(SHA384()))
        ml_dsa_87.verify(signature.ml_dsa_87, message)
    except InvalidSignature:
        return False
    return True


def server_of(address: str) -> Server:
    parts = urlsplit(address)
    default_port = 443 if parts.scheme == "https" else 80
    return parts.hostname or "", parts.port or default_port


def download_from_github(address: str) -> bytes:
    """What is there, up to one byte more than a list may have. For the signed list, and
    for the answer which release is the newest. Raises an OSError or an HTTPException."""
    # GitHub wants a name. Python's own would tell its version.
    request = Request(address, headers={"User-Agent": "LedFx"})
    with safe_urlopen_within(
        LIST_SECONDS,
        request,
        max_bytes=MAX_LIST_BYTES,
        # A cache in the home network may answer for GitHub: the signature decides
        # what gets installed.
        allow_private=True,
        # The address is LedFx's own, so it may be on this computer, as in a test.
        own_server=server_of(address),
    ) as response:
        answer = response.read(MAX_LIST_BYTES + 1)
        # Python doesn't say itself that the connection ended too early.
        length = int(response.headers.get("Content-Length") or 0)
        if len(answer) < min(length, MAX_LIST_BYTES + 1):
            raise IncompleteRead(answer, length - len(answer))
        return answer
