"""The signed list of an update, LedFx-<version>-update.json: what is in it, and what is
signed. LedFx reads it (signed_update.py), and .github/ci_scripts/sign_update.py writes
it with this module, so both have one definition. That script runs where nothing is
installed: this module imports the standard library only.

The list is JSON. "feed" has the bytes of Velopack's releases.win.json in base64, and
"signatures" has the signatures of them, each with the name of its key.

A key is two keys, and its signature is two signatures, which both have to be valid:
ML-DSA-87, which is made to withstand quantum computers, and ECDSA with the curve P-384,
which has been tried for much longer. So an update stays safe if one of them is broken.

update_source.json says where LedFx gets updates, and has the public halves of the keys
by name. tools/new_update_key.py makes a key. Without one there, LedFx can't update
itself.
"""

import json
import re
from base64 import b64decode, b64encode
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

SOURCE_FILE = Path(__file__).with_name("update_source.json")
PACKAGE_ID = "LedFx"
# The feed has the release notes in it, twice.
MAX_LIST_BYTES = 1024 * 1024

# One is enough. Without a limit, a list full of false ones takes seconds to refuse.
MAX_SIGNATURES = 8

# It stands before the feed in what is signed. So a signature for another platform, or
# for another format, is not valid here.
_SIGNED_FOR = b"LedFx update win-x64 v2\n"
_PRIVATE_HALF = re.compile(
    "-----BEGIN PRIVATE KEY-----.+?-----END PRIVATE KEY-----", re.DOTALL
)
_NUMBER = "(0|[1-9][0-9]{0,4})"
# "-dev0" is what main has between two releases. Test builds make a package with it.
_RELEASE = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(rc{_NUMBER}|-dev0)?")
_SHA256 = re.compile("[0-9A-Fa-f]{64}")


class UpdateRefused(Exception):
    """This is no update for LedFx. The text says why, for the log."""


class PublicKeys(NamedTuple):
    """The public halves of one key."""

    ecdsa_p384: bytes  # the point, uncompressed
    ml_dsa_87: bytes


class UpdateSource(NamedTuple):
    latest: str  # GitHub's answer about the newest release
    releases: str  # and about the last ones, for whoever runs a candidate
    files: str  # the folder with the files of a release, for its {version}
    keys: Mapping[str, PublicKeys]

    def address_of(self, version: str, file_name: str) -> str:
        """Where a file of this release is."""
        return self.files.replace("{version}", checked_version(version)) + file_name


class Signature(NamedTuple):
    key: str  # its name
    ecdsa_p384: bytes
    ml_dsa_87: bytes


class SignedPackage(NamedTuple):
    """The package that updates LedFx, as the signed list describes it."""

    version: str
    velopack_version: str
    file_name: str
    size: int
    sha256: str  # as hashlib's hexdigest() writes it


def update_source() -> UpdateSource:
    source = json.loads(SOURCE_FILE.read_text(encoding="utf-8"))
    try:
        keys = {
            name: PublicKeys(
                ecdsa_p384=b64decode(key["ecdsa_p384"], validate=True),
                ml_dsa_87=b64decode(key["ml_dsa_87"], validate=True),
            )
            for name, key in source["keys"].items()
        }
    except (KeyError, TypeError, ValueError) as error:
        raise UpdateRefused(
            f"A key in {SOURCE_FILE.name} is not whole: {error!r}"
        ) from error
    return UpdateSource(source["latest"], source["releases"], source["files"], keys)


def checked_version(version: str) -> str:
    """The version, if it is one of a release, such as 3.1.0 or 3.1.0rc1. It goes into
    addresses and file names, and can come from the network."""
    if not _RELEASE.fullmatch(version):
        raise UpdateRefused(f"{version!r} is not the version of a release")
    return version


def velopack_version(version: str) -> str:
    """LedFx's version as Velopack writes it: 3.1.0rc1 is 3.1.0-rc.1 there, and
    3.1.0-dev0 stays as it is."""
    return checked_version(version).replace("rc", "-rc.")


def list_name(version: str) -> str:
    return f"LedFx-{checked_version(version)}-update.json"


def package_name(version: str) -> str:
    return f"LedFx-{checked_version(version)}-full.nupkg"


def signed_bytes(feed: bytes) -> bytes:
    """What both signatures of this feed are made over."""
    return _SIGNED_FOR + feed


def private_halves(key_file: str) -> tuple[str, str]:
    """The P-384 key and the ML-DSA-87 key in a file of tools/new_update_key.py, each
    as PEM. What an editor or a pipe has put around them doesn't matter."""
    halves = _PRIVATE_HALF.findall(key_file)
    if len(halves) != 2:
        raise UpdateRefused(
            "It needs two private keys, one for P-384 and one for ML-DSA-87, but has "
            f"{len(halves)}. tools/new_update_key.py makes a file with both"
        )
    return halves[0], halves[1]


def write_list(feed: bytes, signatures: list[Signature]) -> bytes:
    content = {
        "feed": b64encode(feed).decode(),
        "signatures": [
            {
                "key": signature.key,
                "ecdsa_p384": b64encode(signature.ecdsa_p384).decode(),
                "ml_dsa_87": b64encode(signature.ml_dsa_87).decode(),
            }
            for signature in signatures
        ],
    }
    return json.dumps(content, indent=2).encode()


def read_list(answer: bytes) -> tuple[bytes, list[Signature]]:
    """The feed and its signatures. Nobody has checked these yet: anybody can have
    written them."""
    if len(answer) > MAX_LIST_BYTES:
        raise UpdateRefused("The list is too long")
    try:
        content = json.loads(answer)
        if len(content["signatures"]) > MAX_SIGNATURES:
            raise UpdateRefused("The list has too many signatures")
        feed = b64decode(content["feed"], validate=True)
        signatures = [
            Signature(
                key=str(each["key"]),
                ecdsa_p384=b64decode(each["ecdsa_p384"], validate=True),
                ml_dsa_87=b64decode(each["ml_dsa_87"], validate=True),
            )
            for each in content["signatures"]
        ]
    except (LookupError, RecursionError, TypeError, ValueError) as error:
        raise UpdateRefused(f"This is not a signed list: {error!r}") from error
    return feed, signatures


def package_in(feed: bytes, version: str) -> SignedPackage:
    """The one full package in Velopack's feed, which has to be this version of LedFx.
    Only for a feed whose signature is checked."""
    try:
        full = [each for each in json.loads(feed)["Assets"] if each["Type"] == "Full"]
    except (LookupError, RecursionError, TypeError, ValueError) as error:
        raise UpdateRefused(f"This is not a feed of Velopack: {error!r}") from error
    if len(full) != 1:
        raise UpdateRefused(f"There are {len(full)} full packages instead of one")
    package = full[0]
    expected = {
        "PackageId": PACKAGE_ID,
        "Version": velopack_version(version),
        # Compared as a whole, so no path can be in it.
        "FileName": package_name(version),
    }
    for name, value in expected.items():
        if package.get(name) != value:
            raise UpdateRefused(f"{name} is {package.get(name)!r} instead of {value!r}")
    size, sha256 = package.get("Size"), package.get("SHA256")
    if type(size) is not int or size <= 0:
        raise UpdateRefused(f"Size is {size!r}")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise UpdateRefused(f"SHA256 is {sha256!r}")
    return SignedPackage(
        version=version,
        velopack_version=expected["Version"],
        file_name=expected["FileName"],
        size=size,
        sha256=sha256.lower(),
    )
