"""LedFx takes an update only if one of its keys signed the list twice, and the list is
right."""

import hashlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from base64 import b64decode, b64encode
from collections.abc import Callable, Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Literal
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, mldsa
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)
from cryptography.hazmat.primitives.hashes import SHA3_384, SHA384
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
)
from typing_extensions import override

from ledfx import signed_update, update_list
from ledfx.errors import Conflict, LedFxError, NotReady
from ledfx.signed_update import check_update, signed_package
from ledfx.update_list import (
    MAX_LIST_BYTES,
    PublicKeys,
    Signature,
    SignedPackage,
    UpdateRefused,
    list_name,
    package_name,
    private_halves,
    read_list,
    signed_bytes,
    update_source,
    velopack_version,
    write_list,
)
from ledfx.utilities import security_utils
from tests.test_utilities.slow_server import slow_server

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).with_name("signed_update")
ECDSA = ec.ECDSA(SHA384())


def pem(*private_keys: ec.EllipticCurvePrivateKey | mldsa.MLDSA87PrivateKey) -> str:
    return b"".join(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        for key in private_keys
    ).decode()


def point_of(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


class Signer:
    """A key of LedFx's, which is two."""

    def __init__(self) -> None:
        self.ecdsa_p384 = ec.generate_private_key(ec.SECP384R1())
        self.ml_dsa_87 = mldsa.MLDSA87PrivateKey.generate()
        self.public = PublicKeys(
            point_of(self.ecdsa_p384), self.ml_dsa_87.public_key().public_bytes_raw()
        )
        self.key_file = pem(self.ecdsa_p384, self.ml_dsa_87)

    def sign(self, message: bytes, name: str = "a") -> Signature:
        return Signature(
            name, self.ecdsa_p384.sign(message, ECDSA), self.ml_dsa_87.sign(message)
        )


# Made anew for each run: no private key is ever in the repository.
OURS = Signer()
SPARE = Signer()
KEYS = {"a": OURS.public, "b": SPARE.public}


def package_of(version: str, package_id: str = "LedFx") -> bytes:
    """As little of Velopack's package as the release job reads."""
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as files:
        files.writestr(
            f"{package_id}.nuspec",
            '<?xml version="1.0" encoding="utf-8"?>\n<package xmlns='
            '"http://schemas.microsoft.com/packaging/2010/07/nuspec.xsd"><metadata>'
            f"<id>{package_id}</id><version>{version}</version></metadata></package>",
        )
    return content.getvalue()


PACKAGE = package_of("3.1.0")
SHA256 = hashlib.sha256(PACKAGE).hexdigest()


def asset(version: str = "3.1.0", **changed: object) -> dict[str, object]:
    """A package as Velopack describes it, which writes hashes in capitals."""
    return {
        "PackageId": "LedFx",
        "Version": velopack_version(version),
        "Type": "Full",
        "FileName": package_name(version),
        "SHA1": hashlib.sha1(PACKAGE).hexdigest().upper(),
        "SHA256": SHA256.upper(),
        "Size": len(PACKAGE),
    } | changed


def feed_of(*assets: dict[str, object]) -> bytes:
    return json.dumps({"Assets": assets}).encode()


def signed(feed: bytes, signer: Signer = OURS, name: str = "a") -> bytes:
    return write_list(feed, [signer.sign(signed_bytes(feed), name)])


def check(
    answer: bytes, wanted: str = "3.1.0", running: str = "3.0.0"
) -> SignedPackage:
    return check_update(answer, KEYS, wanted=wanted, running=running)


@pytest.mark.parametrize(
    ("wanted", "running", "for_velopack"),
    [
        ("3.1.0", "3.0.0", "3.1.0"),
        ("3.1.0", "3.1.0rc1", "3.1.0"),
        ("3.1.0rc1", "3.1.0-dev0", "3.1.0-rc.1"),
        ("3.1.0-dev0", "3.0.0", "3.1.0-dev0"),
        ("3.1.0rc10", "3.1.0rc9", "3.1.0-rc.10"),
        ("3.10.0", "3.9.0", "3.10.0"),
    ],
)
def test_a_signed_newer_version_is_taken(
    wanted: str, running: str, for_velopack: str
) -> None:
    assert check(signed(feed_of(asset(wanted))), wanted, running) == SignedPackage(
        version=wanted,
        velopack_version=for_velopack,
        file_name=f"LedFx-{wanted}-full.nupkg",
        size=len(PACKAGE),
        sha256=SHA256,
    )


def test_one_known_key_is_enough() -> None:
    """So the spare key can sign, and a key can go."""
    feed = feed_of(asset())
    assert check(signed(feed, SPARE, "b")).version == "3.1.0"
    unknown = Signer().sign(signed_bytes(feed), "z")
    known = SPARE.sign(signed_bytes(feed), "b")
    assert check(write_list(feed, [unknown, known])).version == "3.1.0"


def test_a_feed_with_a_delta_beside_the_package_is_taken() -> None:
    delta = asset(Type="Delta", FileName="LedFx-3.1.0-delta.nupkg")
    assert check(signed(feed_of(asset(), delta))).file_name == package_name("3.1.0")


def test_the_format_stays_the_same() -> None:
    """The list was made once, with a key that nobody has any more. LedFx that people have
    installed reads this format for ever: if this test fails, they would get no update
    again."""
    source = json.loads((DATA / "update_source.json").read_text())
    keys = {
        name: PublicKeys(**{kind: b64decode(half) for kind, half in key.items()})
        for name, key in source["keys"].items()
    }
    fixed = (DATA / list_name("3.1.0")).read_text().encode()
    package = check_update(fixed, keys, wanted="3.1.0", running="3.0.0")
    assert (package.size, package.sha256) == (5, hashlib.sha256(b"LedFx").hexdigest())
    assert write_list(*read_list(fixed)) == fixed


NOT_SIGNED = "No key that LedFx knows has signed this"
FEED = feed_of(asset())


GOOD_SIGNATURE = OURS.sign(signed_bytes(FEED))
OTHER_SIGNATURE = SPARE.sign(signed_bytes(FEED))


def with_signatures(*signatures: Signature, feed: bytes = FEED) -> bytes:
    return write_list(feed, list(signatures))


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(signed(FEED, Signer(), "z"), id="an unknown key"),
        pytest.param(signed(FEED, Signer()), id="an unknown key under a known name"),
        pytest.param(signed(FEED, SPARE), id="a known key under another's name"),
        pytest.param(with_signatures(), id="no signature"),
        pytest.param(with_signatures(Signature("a", b"", b"")), id="empty signatures"),
        pytest.param(
            with_signatures(GOOD_SIGNATURE, feed=FEED + b" "),
            id="a byte more in the feed",
        ),
        pytest.param(
            with_signatures(GOOD_SIGNATURE, feed=FEED.replace(b"3.1.0", b"3.1.1", 1)),
            id="a changed byte in the feed",
        ),
        pytest.param(with_signatures(OURS.sign(FEED)), id="the feed alone signed"),
        pytest.param(
            with_signatures(OURS.sign(b"LedFx update osx-arm64 v2\n" + FEED)),
            id="another platform's list",
        ),
        pytest.param(
            with_signatures(OURS.sign(b"LedFx update win-x64 v1\n" + FEED)),
            id="another format's list",
        ),
        # What it holds would be refused too, but nothing reads it.
        pytest.param(
            with_signatures(GOOD_SIGNATURE, feed=b"no feed"), id="checked before read"
        ),
    ],
)
def test_a_list_without_a_valid_signature_is_refused(answer: bytes) -> None:
    with pytest.raises(UpdateRefused, match=NOT_SIGNED):
        check(answer)


Kind = Literal["ecdsa_p384", "ml_dsa_87"]


def good_but_for(kind: Kind, half: bytes) -> Signature:
    if kind == "ecdsa_p384":
        return GOOD_SIGNATURE._replace(ecdsa_p384=half)
    return GOOD_SIGNATURE._replace(ml_dsa_87=half)


@pytest.mark.parametrize("kind", ["ecdsa_p384", "ml_dsa_87"])
def test_one_valid_signature_of_the_two_is_not_enough(kind: Kind) -> None:
    """Whoever can forge one of the two kinds still has no update for LedFx."""
    good, others = GOOD_SIGNATURE._asdict()[kind], OTHER_SIGNATURE._asdict()[kind]
    for other in (b"", good[:-1], good + b"\0", others):
        forged = good_but_for(kind, other)
        with pytest.raises(UpdateRefused, match=NOT_SIGNED):
            check(with_signatures(forged))
        # Nor does the missing one count from another entry, or from another key.
        with pytest.raises(UpdateRefused, match=NOT_SIGNED):
            check(with_signatures(forged, GOOD_SIGNATURE._replace(key="b")))
    left_out = json.loads(GOOD)
    del left_out["signatures"][0][kind]
    with pytest.raises(UpdateRefused, match=NOT_A_LIST):
        check(json.dumps(left_out).encode())


@pytest.mark.parametrize(
    ("kind", "step"),
    # ML-DSA's are long: each 41st byte, which is in every part of it
    [("ecdsa_p384", 1), ("ml_dsa_87", 41)],
)
def test_a_changed_byte_of_a_signature_is_noticed(kind: Kind, step: int) -> None:
    signature = GOOD_SIGNATURE._asdict()[kind]
    for place in (*range(0, len(signature), step), len(signature) - 1):
        changed = bytearray(signature)
        changed[place] ^= 1
        with pytest.raises(UpdateRefused, match=NOT_SIGNED):
            check(with_signatures(good_but_for(kind, bytes(changed))))


P_384_ORDER = int(
    "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFC7634D81F4372DDF581A0DB248B0A77A"
    "ECEC196ACCC52973",
    16,
)


def test_the_other_way_to_write_a_signature_is_the_same_update() -> None:
    """Anybody can turn an ECDSA signature into a second valid one. LedFx only asks
    whether it is valid, so that changes nothing."""
    r, s = decode_dss_signature(GOOD_SIGNATURE.ecdsa_p384)
    twin = encode_dss_signature(r, P_384_ORDER - s)
    assert twin != GOOD_SIGNATURE.ecdsa_p384
    same = with_signatures(GOOD_SIGNATURE._replace(ecdsa_p384=twin))
    assert check(same) == check(GOOD)


def test_an_ecdsa_signature_with_another_hash_is_refused() -> None:
    other = OURS.ecdsa_p384.sign(signed_bytes(FEED), ec.ECDSA(SHA3_384()))
    with pytest.raises(UpdateRefused, match=NOT_SIGNED):
        check(with_signatures(GOOD_SIGNATURE._replace(ecdsa_p384=other)))


P_256 = ec.generate_private_key(ec.SECP256R1())
ED25519 = ed25519.Ed25519PrivateKey.generate()


@pytest.mark.parametrize(
    ("key", "signature"),
    [
        pytest.param(
            OURS.public._replace(ecdsa_p384=point_of(P_256)),
            GOOD_SIGNATURE._replace(ecdsa_p384=P_256.sign(signed_bytes(FEED), ECDSA)),
            id="P-256",
        ),
        pytest.param(
            OURS.public._replace(ecdsa_p384=ED25519.public_key().public_bytes_raw()),
            GOOD_SIGNATURE._replace(ecdsa_p384=ED25519.sign(signed_bytes(FEED))),
            id="Ed25519",
        ),
        pytest.param(
            OURS.public._replace(
                ecdsa_p384=point_of(ec.generate_private_key(ec.BrainpoolP384R1()))
            ),
            GOOD_SIGNATURE,
            id="another curve of the same length",
        ),
        pytest.param(
            OURS.public._replace(
                ml_dsa_87=mldsa.MLDSA44PrivateKey.generate()
                .public_key()
                .public_bytes_raw()
            ),
            GOOD_SIGNATURE,
            id="ML-DSA-44",
        ),
    ],
)
def test_a_key_of_another_kind_is_refused(
    key: PublicKeys, signature: Signature
) -> None:
    """Also when what it signed is valid."""
    with pytest.raises(UpdateRefused, match="The key 'a' is not one"):
        check_update(
            with_signatures(signature), {"a": key}, wanted="3.1.0", running="3.0.0"
        )


def published_vectors() -> list[object]:
    """Of RFC 6979 (A.2.6, SHA-384) for P-384, and of NIST's ACVP server
    (ML-DSA-sigVer-FIPS204) for ML-DSA-87."""
    vectors = json.loads((DATA / "published_vectors.json").read_text())
    return [pytest.param(each, id=each["name"]) for each in vectors]


@pytest.mark.parametrize("vector", published_vectors())
def test_the_library_agrees_with_the_published_vectors(
    vector: dict[str, str | bool],
) -> None:
    key, message, context, signature = (
        bytes.fromhex(str(vector[part]))
        for part in ("public_key", "message", "context", "signature")
    )
    if vector["kind"] == "ecdsa_p384":
        point = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), key)
        verify = partial(point.verify, signature, message, ECDSA)
    else:
        ml_dsa = mldsa.MLDSA87PublicKey.from_public_bytes(key)
        verify = partial(ml_dsa.verify, signature, message, context)
    if vector["valid"]:
        verify()
    else:
        with pytest.raises(InvalidSignature):
            verify()


def without(name: str) -> dict[str, object]:
    package = asset()
    del package[name]
    return package


@pytest.mark.parametrize(
    ("feed", "why"),
    [
        (b"no feed", "not a feed of Velopack"),
        (b"[]", "not a feed of Velopack"),
        (feed_of(), "0 full packages"),
        (feed_of(asset(), asset()), "2 full packages"),
        (feed_of(asset(), asset(PackageId="Other")), "2 full packages"),
        (feed_of(asset(Type="Delta")), "0 full packages"),
        (feed_of(asset(PackageId="Other")), "PackageId is 'Other'"),
        (feed_of(asset("3.2.0")), "Version is '3.2.0'"),
        (feed_of(asset("3.0.0")), "Version is '3.0.0'"),
        (feed_of(asset("3.1.0rc1")), "Version is '3.1.0-rc.1'"),
        (feed_of(asset(FileName="LedFx-3.0.0-full.nupkg")), "FileName is"),
        (feed_of(without("SHA256")), "SHA256 is None"),
        (feed_of(asset(SHA256="")), "SHA256 is ''"),
        (feed_of(asset(SHA256=SHA256[:-1])), "SHA256 is"),
        (feed_of(asset(SHA256=SHA256 + "\n")), "SHA256 is"),
        (feed_of(without("Size")), "Size is None"),
        (feed_of(asset(Size=0)), "Size is 0"),
        (feed_of(asset(Size="13")), "Size is '13'"),
        (feed_of(asset(Size=True)), "Size is True"),
    ],
)
def test_a_signed_feed_with_a_fault_is_refused(feed: bytes, why: str) -> None:
    with pytest.raises(UpdateRefused, match=why):
        check(signed(feed))


def test_a_newer_version_cannot_bring_an_older_package() -> None:
    """Both of these are our own releases, but no signature of ours is over the version of
    one with the hash of the other."""
    old_hash = hashlib.sha256(b"the old LedFx").hexdigest()
    ours = [feed_of(asset("3.0.0", SHA256=old_hash)), feed_of(asset("3.1.0"))]
    mixed = feed_of(asset("3.1.0", SHA256=old_hash))
    signatures = [OURS.sign(signed_bytes(feed)) for feed in ours]
    with pytest.raises(UpdateRefused, match=NOT_SIGNED):
        check(write_list(mixed, signatures))


@pytest.mark.parametrize(
    "folder", ["../", "..\\..\\", "/", "C:\\", "\\\\server\\", "./", "packages/"]
)
def test_the_file_name_cannot_lead_to_another_folder(folder: str) -> None:
    """LedFx takes no name but the one that it makes itself, not even signed."""
    feed = feed_of(asset(FileName=folder + package_name("3.1.0")))
    with pytest.raises(UpdateRefused, match="FileName is"):
        check(signed(feed))


@pytest.mark.parametrize(
    ("wanted", "running"),
    [
        ("3.1.0", "3.1.0"),
        ("3.0.0", "3.1.0"),
        ("3.9.0", "3.10.0"),
        ("3.1.0rc1", "3.1.0"),
        ("3.1.0rc1", "3.1.0rc1"),
        ("3.1.0rc9", "3.1.0rc10"),
    ],
)
def test_ledfx_never_goes_back(wanted: str, running: str) -> None:
    """Also when somebody offers an old list again, whose signature is valid."""
    with pytest.raises(UpdateRefused, match="is not newer than"):
        check(signed(feed_of(asset(wanted))), wanted, running)


def test_a_candidate_is_not_its_release() -> None:
    with pytest.raises(UpdateRefused, match="Version is"):
        check(signed(feed_of(asset("3.1.0"))), "3.1.0rc1")


@pytest.mark.parametrize(
    "version",
    [
        "",
        "3.1",
        "3.1.0.1",
        "v3.1.0",
        "3.1.0-rc.1",
        "3.1.0.dev0",
        "3.01.0",
        "3.1.0\n",
        "3.1.0/../x",
    ],
)
def test_only_versions_of_releases_get_into_names(version: str) -> None:
    for use in (velopack_version, list_name, package_name):
        with pytest.raises(UpdateRefused, match="not the version of a release"):
            use(version)


GOOD = signed(FEED)


def changed_list(**changed: object) -> bytes:
    return json.dumps(json.loads(GOOD) | changed).encode()


def signature_without(field: str) -> dict[str, object]:
    (signature,) = json.loads(GOOD)["signatures"]
    del signature[field]
    return signature


NOT_A_LIST = "not a signed list"


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        pytest.param(b"", NOT_A_LIST, id="empty"),
        pytest.param(GOOD[: len(GOOD) // 2], NOT_A_LIST, id="cut off in the feed"),
        pytest.param(GOOD[:-1], NOT_A_LIST, id="cut off at the end"),
        pytest.param(b"<html>Sign in</html>", NOT_A_LIST, id="a web page"),
        pytest.param(b"\xff\xfe", NOT_A_LIST, id="no text"),
        pytest.param(b"[]", NOT_A_LIST, id="another JSON"),
        pytest.param(b"{}", NOT_A_LIST, id="an empty JSON"),
        pytest.param(b"[" * 500_000, NOT_A_LIST, id="very deep"),
        pytest.param(changed_list(feed="!" * 8), NOT_A_LIST, id="feed not base64"),
        pytest.param(changed_list(feed="abc"), NOT_A_LIST, id="base64 cut off"),
        pytest.param(changed_list(feed=7), NOT_A_LIST, id="feed no text"),
        pytest.param(
            changed_list(signatures=[{"key": "a", "ecdsa_p384": "é", "ml_dsa_87": ""}]),
            NOT_A_LIST,
            id="signature not base64",
        ),
        *(
            pytest.param(
                changed_list(signatures=[signature_without(field)]),
                NOT_A_LIST,
                id=f"a signature without {field}",
            )
            for field in ("key", "ecdsa_p384", "ml_dsa_87")
        ),
        pytest.param(changed_list(signatures="a"), NOT_A_LIST, id="signatures a text"),
        pytest.param(
            changed_list(signatures=[{"key": [], "ecdsa_p384": "", "ml_dsa_87": ""}]),
            NOT_SIGNED,
            id="the key's name no text",
        ),
        pytest.param(GOOD + b" " * MAX_LIST_BYTES, "too long", id="huge"),
        pytest.param(
            with_signatures(*[OTHER_SIGNATURE] * 8, GOOD_SIGNATURE),
            "too many signatures",
            id="nine signatures",
        ),
    ],
)
def test_an_answer_that_is_no_list_is_refused(answer: bytes, why: str) -> None:
    with pytest.raises(UpdateRefused, match=why):
        check(answer)


# The file with the addresses and the keys


def test_ledfx_gets_its_updates_from_its_own_releases() -> None:
    source = update_source()
    for address in (source.latest, source.releases, source.files):
        assert address.startswith("https://")
        assert "/LedFx/LedFx/releases" in urlsplit(address).path
    assert source.files.endswith("/v{version}/")
    for key in source.keys.values():
        assert (len(key.ecdsa_p384), len(key.ml_dsa_87)) == (97, 2592)
        # A weak key, such as one of zeros alone, has few different bytes.
        assert all(len(set(half)) > 48 for half in key)


def written(keys: dict[str, PublicKeys]) -> dict[str, dict[str, str]]:
    """As they are in update_source.json."""
    return {
        name: {kind: b64encode(half).decode() for kind, half in key._asdict().items()}
        for name, key in keys.items()
    }


Source = Callable[[str, dict[str, PublicKeys]], None]


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    """Puts another update_source.json in the place of LedFx's."""

    def put(files: str, keys: dict[str, PublicKeys]) -> None:
        path = tmp_path / "update_source.json"
        path.write_text(
            json.dumps(
                {"latest": "", "releases": "", "files": files, "keys": written(keys)}
            )
        )
        monkeypatch.setattr(update_list, "SOURCE_FILE", path)

    monkeypatch.setattr(signed_update, "PROJECT_VERSION", "3.0.0")
    return put


def refusal(error: type[LedFxError], version: str = "3.1.0") -> str:
    """The key of the sentence that people get."""
    with pytest.raises(error) as raised:
        signed_package(version)
    assert raised.value.message is not None
    return raised.value.message.key


def test_without_a_key_ledfx_says_that_it_cannot_update_itself(source: Source) -> None:
    """And asks nobody: the tests' guard would notice."""
    source("https://github.com/LedFx/LedFx/releases/download/v{version}/", {})
    assert refusal(Conflict) == "update_without_key"


@pytest.mark.parametrize("kind", ["ecdsa_p384", "ml_dsa_87"])
def test_a_key_of_ledfx_without_one_half_is_refused(site: Path, kind: str) -> None:
    """Not left out, also when the other key has signed the list."""
    (site / "LedFx-3.1.0-update.json").write_bytes(GOOD)
    path = update_list.SOURCE_FILE
    content = json.loads(path.read_text())
    del content["keys"]["b"][kind]
    path.write_text(json.dumps(content))
    assert refusal(NotReady) == "update_not_accepted"
    with pytest.raises(UpdateRefused, match=f"is not whole: KeyError\\('{kind}'\\)"):
        update_source()


# The download


class QuietHandler(SimpleHTTPRequestHandler):
    @override
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def site(tmp_path: Path, source: Source) -> Iterator[Path]:
    """The folder of release 3.1.0, on a web server that LedFx takes for GitHub."""
    folder = tmp_path / "site" / "v3.1.0"
    folder.mkdir(parents=True)
    handler = partial(QuietHandler, directory=str(folder.parent))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        source(f"http://127.0.0.1:{server.server_port}/v{{version}}/", KEYS)
        yield folder
        server.shutdown()


def test_the_list_is_downloaded_and_checked(site: Path) -> None:
    (site / "LedFx-3.1.0-update.json").write_bytes(GOOD)
    assert signed_package("3.1.0").sha256 == SHA256


ML_DSA = "cryptography.hazmat.primitives.asymmetric.mldsa"


@pytest.mark.parametrize("version", [46, 47])
def test_a_cryptography_without_ml_dsa_is_told(
    site: Path, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    (site / "LedFx-3.1.0-update.json").write_bytes(GOOD)
    if version == 46:
        monkeypatch.setitem(sys.modules, ML_DSA, None)  # so it can't be imported
    else:
        no_ml_dsa = MagicMock(side_effect=UnsupportedAlgorithm("no ML-DSA"))
        monkeypatch.setattr(
            f"{ML_DSA}.MLDSA87PublicKey", MagicMock(from_public_bytes=no_ml_dsa)
        )
    assert refusal(Conflict) == "update_check_missing"


def test_ledfx_starts_without_ml_dsa() -> None:
    code = f"import sys; sys.modules[{ML_DSA!r}] = None; import ledfx.signed_update"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)


class ProxyHandler(QuietHandler):
    """Sends LedFx on, as GitHub does, to a name that leads to a private address."""

    @override
    def do_GET(self) -> None:
        host, _, port = self.headers["Host"].partition(":")
        if host == "localhost":
            super().do_GET()
            return
        self.send_response(302)
        self.send_header("Location", f"http://localhost:{port}{self.path}")
        self.end_headers()


def test_a_proxy_may_answer_for_github(
    tmp_path: Path, source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    # So this computer's address counts as private, and not as its own.
    monkeypatch.setattr(security_utils, "ALWAYS_BLOCKED_IP_NETWORKS", [])
    (tmp_path / list_name("3.1.0")).write_bytes(GOOD)
    handler = partial(ProxyHandler, directory=str(tmp_path))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        source(f"http://127.0.0.1:{server.server_port}/", KEYS)
        assert signed_package("3.1.0").sha256 == SHA256
        server.shutdown()


@pytest.mark.usefixtures("site")
def test_a_release_without_a_list_is_no_update() -> None:
    assert refusal(NotReady) == "update_not_downloaded"


@pytest.mark.parametrize(
    "answer", [signed(FEED, SPARE), GOOD[:-9], GOOD + b" " * MAX_LIST_BYTES]
)
def test_a_downloaded_list_with_a_fault_is_refused(site: Path, answer: bytes) -> None:
    (site / "LedFx-3.1.0-update.json").write_bytes(answer)
    assert refusal(NotReady) == "update_not_accepted"


@pytest.mark.usefixtures("site")
def test_a_version_that_is_none_is_not_asked_for() -> None:
    assert refusal(NotReady, "3.1.0/../../x") == "update_not_accepted"


HEADERS = b"HTTP/1.1 200 OK\r\n\r\n"


@pytest.mark.parametrize(
    ("drip", "why"),
    [
        pytest.param(b" ", "update_not_downloaded", id="byte by byte"),
        pytest.param(b"", "update_not_downloaded", id="stalls"),
        pytest.param(bytes(4 * MAX_LIST_BYTES), "update_not_accepted", id="endless"),
    ],
)
def test_the_download_has_an_end(
    source: Source, monkeypatch: pytest.MonkeyPatch, drip: bytes, why: str
) -> None:
    monkeypatch.setattr(signed_update, "LIST_SECONDS", 1.0)
    started = time.monotonic()
    with slow_server(HEADERS, drip) as port:
        source(f"http://127.0.0.1:{port}/", KEYS)
        assert refusal(NotReady) == why
    assert time.monotonic() - started < 10


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(b"", id="none"),
        pytest.param(b"nonsense\r\n\r\n", id="not HTTP"),
        pytest.param(b"HTTP/1.1 200 OK\r\nContent-Length: 999\r\n\r\n{", id="cut off"),
        pytest.param(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nff\r\n{",
            id="cut off in a chunk",
        ),
        pytest.param(b"HTTP/1.1 200 OK\r\nContent-Length: x\r\n\r\n{", id="no length"),
    ],
)
def test_a_broken_answer_is_no_download(source: Source, answer: bytes) -> None:
    with slow_server(answer, hangs_up=True) as port:
        source(f"http://127.0.0.1:{port}/", KEYS)
        assert refusal(NotReady) == "update_not_downloaded"


# The script that signs, and the one that makes a key

SCRIPT = Path(".github", "ci_scripts", "sign_update.py")
# With a line before the keys, as tools/new_update_key.py writes one
PRIVATE = f"SHA-256 of the two keys: {'0' * 64}\n{OURS.key_file}"


def openssl_signs_with_ml_dsa() -> bool:
    if sys.platform != "linux":  # as the release job has it
        return False
    if "CI" in os.environ:  # there it may not be missing unseen
        return True
    known = ["openssl", "list", "-signature-algorithms"]
    return (
        "ML-DSA-87"
        in subprocess.run(known, capture_output=True, text=True, check=False).stdout
    )


needs_openssl_3_5 = pytest.mark.skipif(
    not openssl_signs_with_ml_dsa(), reason="Needs Linux with OpenSSL 3.5"
)


class ReleaseJob:
    """What the job checks out, and nothing installed beside Python."""

    def __init__(self, checkout: Path, keys: dict[str, PublicKeys]) -> None:
        self.checkout = checkout
        self.feed = checkout / "releases.win.json"
        self.assets = checkout / "release-assets"
        self.assets.mkdir(parents=True)
        for path in (SCRIPT, Path("ledfx", "update_list.py")):
            (checkout / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, checkout / path)
        (checkout / "ledfx" / "update_source.json").write_text(
            json.dumps(
                {"latest": "", "releases": "", "files": "", "keys": written(keys)}
            )
        )
        # LedFx as a whole can't be imported there: only the one file may be needed.
        (checkout / "ledfx" / "__init__.py").write_text("raise ImportError")

    def sign(
        self, version: str = "3.1.0", key: str = PRIVATE, path: str = os.environ["PATH"]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            # Without the packages of these tests
            [sys.executable, "-I", "-S", SCRIPT, version, self.feed, self.assets],
            cwd=self.checkout,
            env=os.environ | {"UPDATE_SIGNING_KEY": key, "PATH": path},
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture
def job(tmp_path: Path) -> ReleaseJob:
    job = ReleaseJob(tmp_path / "checkout", KEYS)
    job.feed.write_bytes(FEED)
    (job.assets / package_name("3.1.0")).write_bytes(PACKAGE)
    return job


@needs_openssl_3_5
@pytest.mark.parametrize(
    "key",
    [
        pytest.param(PRIVATE, id="Linux"),
        pytest.param(PRIVATE.replace("\n", "\r\n"), id="PowerShell"),
        pytest.param("\ufeff" + PRIVATE.replace("\n", "\r\n") + "\r\n", id="Notepad"),
        pytest.param(PRIVATE.strip(), id="GitHub"),
    ],
)
def test_ledfx_takes_what_the_release_job_signs(job: ReleaseJob, key: str) -> None:
    """Also with a key that came from a Windows computer through a pipe."""
    done = job.sign(key=key)
    assert done.returncode == 0, done.stderr
    signed_list = (job.assets / "LedFx-3.1.0-update.json").read_bytes()
    assert check(signed_list).sha256 == SHA256
    # A rerun of the release must not make another file.
    job.sign()
    assert (job.assets / "LedFx-3.1.0-update.json").read_bytes() == signed_list
    # What RFC 6979 makes of the key and the message, without a random number
    without_chance = ec.ECDSA(SHA384(), deterministic_signing=True)
    [signature] = read_list(signed_list)[1]
    assert signature.ecdsa_p384 == OURS.ecdsa_p384.sign(
        signed_bytes(FEED), without_chance
    )


@needs_openssl_3_5
@pytest.mark.parametrize("kind", ["ecdsa_p384", "ml_dsa_87"])
def test_openssl_takes_what_cryptography_signs(tmp_path: Path, kind: Kind) -> None:
    message, signature = tmp_path / "message", tmp_path / "signature"
    message.write_bytes(signed_bytes(FEED))
    command = ["openssl", "pkeyutl", "-verify", "-rawin"]
    if kind == "ecdsa_p384":
        private = pem(OURS.ecdsa_p384)
        command += ["-digest", "sha384"]
    else:
        private = pem(OURS.ml_dsa_87)
    files = ["-inkey", "/dev/stdin", "-in", message, "-sigfile", signature]
    for made, code in ((GOOD_SIGNATURE, 0), (OTHER_SIGNATURE, 1)):
        signature.write_bytes(made._asdict()[kind])
        done = subprocess.run(
            [*command, *files], input=private.encode(), capture_output=True, check=False
        )
        assert done.returncode == code


NOT_IN_THE_FEED = "is not the package in the feed"
OLD = package_of("3.0.0")
OTHER = package_of("3.1.0", "Other")


def feed_with(package: bytes) -> bytes:
    """A feed that calls this package LedFx 3.1.0."""
    sha256 = hashlib.sha256(package).hexdigest()
    return feed_of(asset(SHA256=sha256, Size=len(package)))


@needs_openssl_3_5
@pytest.mark.parametrize("option", ["nonce-type:1", "deterministic:1"])
def test_a_wrong_signature_is_never_published(
    job: ReleaseJob, tmp_path: Path, option: str
) -> None:
    """The script checks what OpenSSL signed, with each half of the key."""
    real = shutil.which("openssl")
    fake = tmp_path / "bin" / "openssl"
    fake.parent.mkdir()
    fake.write_text(
        f'#!/bin/sh\ncase "$*" in\n*"{option} -sign") head -c 64 /dev/zero ;;\n'
        f'*) exec {real} "$@" ;;\nesac\n'
    )
    fake.chmod(0o755)
    done = job.sign(path=f"{fake.parent}:{os.environ['PATH']}")
    assert "'-verify'" in done.stderr
    assert done.returncode != 0
    assert not list(job.assets.glob("*.json"))


@needs_openssl_3_5
def test_an_openssl_without_ml_dsa_is_told(job: ReleaseJob, tmp_path: Path) -> None:
    fake = tmp_path / "bin" / "openssl"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    done = job.sign(path=f"{fake.parent}:{os.environ['PATH']}")
    assert "ML-DSA needs OpenSSL 3.5 or newer" in done.stderr
    assert "Traceback" not in done.stderr
    assert done.returncode != 0


@needs_openssl_3_5
@pytest.mark.parametrize(
    ("version", "feed", "package", "key", "why"),
    [
        ("3.1.0", FEED, b"another file", PRIVATE, NOT_IN_THE_FEED),
        ("3.1.0", FEED, PACKAGE[:-1] + b"x", PRIVATE, NOT_IN_THE_FEED),
        ("3.1.0", feed_with(OLD), OLD, PRIVATE, "is ('LedFx', '3.0.0') inside"),
        ("3.1.0", feed_with(OTHER), OTHER, PRIVATE, "is ('Other', '3.1.0') inside"),
        ("3.2.0", FEED, PACKAGE, PRIVATE, "Version is '3.1.0' instead of '3.2.0'"),
        ("3.1.0", feed_of(asset(), asset()), PACKAGE, PRIVATE, "2 full packages"),
        (
            "3.1.0",
            FEED,
            PACKAGE,
            Signer().key_file,
            "The signing key is not in ledfx/update_source.json",
        ),
        (
            "3.1.0",
            FEED,
            PACKAGE,
            pem(OURS.ecdsa_p384, SPARE.ml_dsa_87),
            "The signing key is not in ledfx/update_source.json",
        ),
        ("3.1.0", FEED, PACKAGE, pem(OURS.ecdsa_p384), "ML-DSA-87, but has 1."),
        ("3.1.0", FEED, PACKAGE, "not a key", "ML-DSA-87, but has 0."),
        ("3.1.0", FEED, PACKAGE, PRIVATE + pem(SPARE.ml_dsa_87), "but has 3."),
        (
            "3.1.0",
            feed_of(asset(NotesMarkdown="x" * MAX_LIST_BYTES)),
            PACKAGE,
            PRIVATE,
            "too long",
        ),
    ],
)
def test_the_release_job_signs_nothing_that_ledfx_would_refuse(
    job: ReleaseJob, version: str, feed: bytes, package: bytes, key: str, why: str
) -> None:
    job.feed.write_bytes(feed)
    (job.assets / package_name("3.1.0")).write_bytes(package)
    done = job.sign(version, key)
    assert done.returncode != 0
    assert why in done.stderr
    assert not list(job.assets.glob("*.json"))
    assert not any(line in done.stderr for line in key.splitlines()[1:-1])


KEY_TOOL = ROOT / "tools" / "new_update_key.py"


@pytest.fixture
def key_tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(KEY_TOOL.parent))
    return importlib.import_module("new_update_key")


def test_the_key_tool_needs_only_itself(tmp_path: Path) -> None:
    """uv fetches it alone, by its address, on a computer without LedFx."""
    alone = tmp_path / "somewhere" / "new_update_key.py"
    alone.parent.mkdir()
    shutil.copy(KEY_TOOL, alone)
    without_ledfx = (
        "import runpy, sys; sys.modules['ledfx'] = None; "
        "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    done = subprocess.run(
        [sys.executable, "-c", without_ledfx, alone, "a", tmp_path / "ledfx-a.pem"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "ledfx-a.public.txt").exists()


@pytest.mark.parametrize("spare", [False, True])
def test_ledfx_takes_what_a_new_key_signs(
    key_tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    spare: bool,
) -> None:
    private = tmp_path / "key a.pem"
    key_tool.new_key("a", private, spare=spare)

    told = capsys.readouterr().out
    line = (tmp_path / "key a.public.txt").read_text()
    secret = private.read_text()
    letters = [part for part in secret.splitlines() if "-----" not in part]
    assert not any(part in told + line for part in letters)
    assert ("gh secret set" in told) is not spare
    if sys.platform != "win32":  # there the folder has the rights
        assert private.stat().st_mode & 0o777 == 0o600

    # As somebody puts the line into LedFx's file
    in_ledfx = tmp_path / "update_source.json"
    in_ledfx.write_text(
        f'{{"latest": "", "releases": "", "files": "", "keys": {{{line}}}}}'
    )
    monkeypatch.setattr(update_list, "SOURCE_FILE", in_ledfx)

    ecdsa_p384, ml_dsa_87 = (
        load_pem_private_key(half.encode(), password=None)
        for half in private_halves(secret)
    )
    assert isinstance(ecdsa_p384, ec.EllipticCurvePrivateKey)
    assert isinstance(ml_dsa_87, mldsa.MLDSA87PrivateKey)
    signer = Signer()
    signer.ecdsa_p384, signer.ml_dsa_87 = ecdsa_p384, ml_dsa_87
    package = check_update(
        signed(FEED, signer), update_source().keys, wanted="3.1.0", running="3.0.0"
    )
    assert package.sha256 == SHA256


@pytest.fixture
def key_file(key_tool: ModuleType, tmp_path: Path) -> Path:
    file = tmp_path / "ledfx-a.pem"
    key_tool.new_key("a", file, spare=True)
    return file


def test_a_copy_of_a_key_can_be_checked(
    key_tool: ModuleType,
    key_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    copy = tmp_path / "copy.pem"
    # As Notepad may have saved it
    copy.write_bytes(b"\xef\xbb\xbf" + key_file.read_bytes().replace(b"\n", b"\r\n"))
    capsys.readouterr()
    key_tool.check_key(copy)
    told = capsys.readouterr().out
    assert "copy.pem is whole" in told
    public = (tmp_path / "ledfx-a.public.txt").read_text()
    assert public == f'"a": {told.splitlines()[-1]}\n'

    beside = tmp_path / "copy.public.txt"
    beside.write_text(public)
    key_tool.check_key(copy)
    assert f"the one in {beside}" in capsys.readouterr().out
    beside.write_text(f'"b": {json.dumps(written({"b": SPARE.public})["b"])}\n')
    with pytest.raises(SystemExit, match="of another key"):
        key_tool.check_key(copy)


def test_each_wrong_letter_in_a_key_is_found(
    key_tool: ModuleType, key_file: Path, tmp_path: Path
) -> None:
    """An ML-DSA key is only a seed there. With a wrong letter it is another key, and a
    valid one."""
    text = key_file.read_text()
    copy = tmp_path / "copy.pem"
    for place, letter in enumerate(text):
        if letter == "\n":  # one between the keys changes nothing in them
            continue
        copy.write_text(
            text[:place] + ("B" if letter == "A" else "A") + text[place + 1 :]
        )
        with pytest.raises(SystemExit):
            key_tool.check_key(copy)


def with_checksum(tool: ModuleType, key_file: str) -> str:
    return f"{tool.checksum_line(tool.PRIVATE_HALF.findall(key_file))}\n{key_file}"


@pytest.mark.parametrize(
    ("content", "why"),
    [
        (pem(OURS.ml_dsa_87, OURS.ecdsa_p384), "doesn't have a P-384 key and then"),
        (pem(P_256, OURS.ml_dsa_87), "doesn't have a P-384 key and then"),
        (pem(OURS.ecdsa_p384, SPARE.ecdsa_p384), "doesn't have a P-384 key and then"),
        (OURS.key_file.replace("MI", "AA"), "can't sign"),
        (OURS.key_file[:-40], "it has 1 keys"),
        (OURS.key_file + pem(SPARE.ml_dsa_87), "it has 3 keys"),
        ("", "it has 0 keys"),
    ],
    ids=[
        "turned round",
        "P-256",
        "two of P-384",
        "no key",
        "cut off",
        "three",
        "empty",
    ],
)
def test_a_file_with_other_keys_is_refused(
    key_tool: ModuleType, tmp_path: Path, content: str, why: str
) -> None:
    file = tmp_path / "copy.pem"
    file.write_text(with_checksum(key_tool, content))
    with pytest.raises(SystemExit, match=why):
        key_tool.check_key(file)


def test_a_key_without_a_checksum_is_not_called_whole(
    key_tool: ModuleType, tmp_path: Path
) -> None:
    file = tmp_path / "copy.pem"
    file.write_text(OURS.key_file)
    with pytest.raises(SystemExit, match="Can't tell whether"):
        key_tool.check_key(file)
    with pytest.raises(SystemExit, match="can't be read"):
        key_tool.check_key(tmp_path / "missing.pem")


def test_a_key_goes_only_to_a_good_place(key_tool: ModuleType, tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    (repository / "folder").mkdir()
    in_repository = repository / "folder" / "key.pem"
    with pytest.raises(SystemExit, match="can't be in a repository"):
        key_tool.new_key("a", in_repository, spare=False)
    assert not in_repository.exists()
    with pytest.raises(SystemExit, match="There is no folder"):
        key_tool.new_key("a", tmp_path / "missing" / "key.pem", spare=False)
    for taken in ("key.pem", "key.public.txt"):
        other = tmp_path / taken
        other.write_text("another key")
        with pytest.raises(SystemExit, match="is there already"):
            key_tool.new_key("a", tmp_path / "key.pem", spare=False)
        assert other.read_text() == "another key"
        other.unlink()
    assert not list(tmp_path.glob("key*"))
