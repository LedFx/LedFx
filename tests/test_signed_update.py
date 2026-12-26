"""LedFx takes an update only if one of its keys signed the list, and the list is right."""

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
from urllib.parse import urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from typing_extensions import override

from ledfx import signed_update, update_list
from ledfx.errors import Conflict, LedFxError, NotReady
from ledfx.signed_update import check_update, signed_package
from ledfx.update_list import (
    MAX_LIST_BYTES,
    Signature,
    SignedPackage,
    UpdateRefused,
    list_name,
    package_name,
    read_list,
    signed_bytes,
    update_source,
    velopack_version,
    write_list,
)
from ledfx.utilities import security_utils
from tests.test_utilities.slow_server import slow_server

ROOT = Path(__file__).resolve().parents[1]
# Made anew for each run: no private key is ever in the repository.
OURS = Ed25519PrivateKey.generate()
SPARE = Ed25519PrivateKey.generate()
KEYS = {
    "a": OURS.public_key().public_bytes_raw(),
    "b": SPARE.public_key().public_bytes_raw(),
}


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


def signed(feed: bytes, signer: Ed25519PrivateKey = OURS, name: str = "a") -> bytes:
    return write_list(feed, [Signature(name, signer.sign(signed_bytes(feed)))])


def check(
    answer: bytes, wanted: str = "3.1.0", running: str = "3.0.0"
) -> SignedPackage:
    return check_update(answer, KEYS, wanted=wanted, running=running)


@pytest.mark.parametrize(
    ("wanted", "running", "for_velopack"),
    [
        ("3.1.0", "3.0.0", "3.1.0"),
        ("3.1.0", "3.1.0rc1", "3.1.0"),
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
    unknown = Signature("z", Ed25519PrivateKey.generate().sign(signed_bytes(feed)))
    known = Signature("b", SPARE.sign(signed_bytes(feed)))
    assert check(write_list(feed, [unknown, known])).version == "3.1.0"


def test_a_feed_with_a_delta_beside_the_package_is_taken() -> None:
    delta = asset(Type="Delta", FileName="LedFx-3.1.0-delta.nupkg")
    assert check(signed(feed_of(asset(), delta))).file_name == package_name("3.1.0")


# Made once with a key that nobody has any more. LedFx that people have installed reads
# this format for ever: if this test fails, they would get no update again.
FIXED_PUBLIC = bytes.fromhex(
    "df0c77b39dc71ddc06f31dcde4a67bd86a91c430a0411128b64acb42c29feb6c"
)
FIXED_LIST = b"""\
{
  "feed": "eyJBc3NldHMiOlt7IlBhY2thZ2VJZCI6IkxlZEZ4IiwiVmVyc2lvbiI6IjMu\
MS4wIiwiVHlwZSI6IkZ1bGwiLCJGaWxlTmFtZSI6IkxlZEZ4LTMuMS4wLWZ1\
bGwubnVwa2ciLCJTSEEyNTYiOiJEMUM5NzlGNDE4QzlBN0M5NkYyRjgwNEFD\
Qzg1NzBGMEZDMDAzQUNFMUEzQUQ3MUZDQzRGRTAwMzlCM0RDNDdBIiwiU2l6\
ZSI6NX1dfQ==",
  "signatures": [
    {
      "key": "a",
      "signature": "HQuEbiG49X4Rbqo2af8ofPKlsF4K4GicfhtTCQdHsGc/b5+yFspkIHaXodQu\
3GbxEoiiILx0ZxaRJGMAWc17Cw=="
    }
  ]
}"""


def test_the_format_stays_the_same() -> None:
    package = check_update(
        FIXED_LIST, {"a": FIXED_PUBLIC}, wanted="3.1.0", running="3.0.0"
    )
    assert (package.size, package.sha256) == (5, hashlib.sha256(b"LedFx").hexdigest())
    assert write_list(*read_list(FIXED_LIST)) == FIXED_LIST


NOT_SIGNED = "No key that LedFx knows has signed this"
FEED = feed_of(asset())


def with_signature(signature: bytes, feed: bytes = FEED) -> bytes:
    return write_list(feed, [Signature("a", signature)])


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(
            signed(FEED, Ed25519PrivateKey.generate(), "z"), id="an unknown key"
        ),
        pytest.param(
            signed(FEED, Ed25519PrivateKey.generate()),
            id="an unknown key under a known name",
        ),
        pytest.param(signed(FEED, SPARE), id="a known key under another's name"),
        pytest.param(write_list(FEED, []), id="no signature"),
        pytest.param(with_signature(b""), id="an empty signature"),
        pytest.param(with_signature(OURS.sign(signed_bytes(FEED))[:-1]), id="cut off"),
        pytest.param(
            with_signature(OURS.sign(signed_bytes(FEED)), FEED + b" "),
            id="a byte more in the feed",
        ),
        pytest.param(
            with_signature(
                OURS.sign(signed_bytes(FEED)), FEED.replace(b"3.1.0", b"3.1.1", 1)
            ),
            id="a changed byte in the feed",
        ),
        pytest.param(with_signature(OURS.sign(FEED)), id="the feed alone signed"),
        pytest.param(
            with_signature(OURS.sign(b"LedFx update osx-arm64 v1\n" + FEED)),
            id="another platform's list",
        ),
        # What it holds would be refused too, but nothing reads it.
        pytest.param(with_signature(bytes(64), b"no feed"), id="checked before read"),
    ],
)
def test_a_list_without_a_valid_signature_is_refused(answer: bytes) -> None:
    with pytest.raises(UpdateRefused, match=NOT_SIGNED):
        check(answer)


def test_every_changed_byte_of_the_signature_is_noticed() -> None:
    signature = OURS.sign(signed_bytes(FEED))
    for place in range(len(signature)):
        changed = bytearray(signature)
        changed[place] ^= 1
        with pytest.raises(UpdateRefused, match=NOT_SIGNED):
            check(with_signature(bytes(changed)))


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
    signatures = [Signature("a", OURS.sign(signed_bytes(feed))) for feed in ours]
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
    ["", "3.1", "3.1.0.1", "v3.1.0", "3.1.0-rc.1", "3.01.0", "3.1.0\n", "3.1.0/../x"],
)
def test_only_versions_of_releases_get_into_names(version: str) -> None:
    for use in (velopack_version, list_name, package_name):
        with pytest.raises(UpdateRefused, match="not the version of a release"):
            use(version)


GOOD = signed(FEED)


def changed_list(**changed: object) -> bytes:
    return json.dumps(json.loads(GOOD) | changed).encode()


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
            changed_list(signatures=[{"key": "a", "signature": "é"}]),
            NOT_A_LIST,
            id="signature not base64",
        ),
        pytest.param(changed_list(signatures="a"), NOT_A_LIST, id="signatures a text"),
        pytest.param(
            changed_list(signatures=[{"key": [], "signature": ""}]),
            NOT_SIGNED,
            id="the key's name no text",
        ),
        pytest.param(GOOD + b" " * MAX_LIST_BYTES, "too long", id="huge"),
    ],
)
def test_an_answer_that_is_no_list_is_refused(answer: bytes, why: str) -> None:
    with pytest.raises(UpdateRefused, match=why):
        check(answer)


# The file with the addresses and the keys


def test_ledfx_gets_its_updates_from_its_own_releases() -> None:
    source = update_source()
    for address in (source.latest, source.files):
        assert address.startswith("https://")
        assert "/LedFx/LedFx/releases/" in urlsplit(address).path
    assert source.files.endswith("/v{version}/")
    # A weak key, such as one of zeros alone, has few different bytes.
    assert all(len(key) == 32 and len(set(key)) > 16 for key in source.keys.values())


Source = Callable[[str, dict[str, bytes]], None]


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    """Puts another update_source.json in the place of LedFx's."""

    def put(files: str, keys: dict[str, bytes]) -> None:
        path = tmp_path / "update_source.json"
        written = {name: b64encode(key).decode() for name, key in keys.items()}
        path.write_text(json.dumps({"latest": "", "files": files, "keys": written}))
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
        threading.Thread(target=server.serve_forever, daemon=True).start()
        source(f"http://127.0.0.1:{server.server_port}/v{{version}}/", KEYS)
        yield folder
        server.shutdown()


def test_the_list_is_downloaded_and_checked(site: Path) -> None:
    (site / "LedFx-3.1.0-update.json").write_bytes(GOOD)
    assert signed_package("3.1.0").sha256 == SHA256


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
        threading.Thread(target=server.serve_forever, daemon=True).start()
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
PRIVATE = OURS.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
needs_openssl_3 = pytest.mark.skipif(
    sys.platform != "linux", reason="The release job runs on Linux"
)


class ReleaseJob:
    """What the job checks out, and nothing installed beside Python."""

    def __init__(self, checkout: Path, keys: dict[str, bytes]) -> None:
        self.checkout = checkout
        self.feed = checkout / "releases.win.json"
        self.assets = checkout / "release-assets"
        self.assets.mkdir(parents=True)
        for path in (SCRIPT, Path("ledfx", "update_list.py")):
            (checkout / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, checkout / path)
        written = {name: b64encode(key).decode() for name, key in keys.items()}
        (checkout / "ledfx" / "update_source.json").write_text(
            json.dumps({"latest": "", "files": "", "keys": written})
        )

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


@needs_openssl_3
@pytest.mark.parametrize(
    "line_end", [pytest.param("\n", id="Linux"), pytest.param("\r\n", id="PowerShell")]
)
def test_ledfx_takes_what_the_release_job_signs(job: ReleaseJob, line_end: str) -> None:
    """Also with a key that came from a Windows computer through a pipe."""
    done = job.sign(key=PRIVATE.replace("\n", line_end))
    assert done.returncode == 0, done.stderr
    signed_list = (job.assets / "LedFx-3.1.0-update.json").read_bytes()
    assert check(signed_list).sha256 == SHA256
    # A rerun of the release must not make another file.
    job.sign()
    assert (job.assets / "LedFx-3.1.0-update.json").read_bytes() == signed_list
    assert signed_list == GOOD


NOT_IN_THE_FEED = "is not the package in the feed"
OLD = package_of("3.0.0")
OTHER = package_of("3.1.0", "Other")


def feed_with(package: bytes) -> bytes:
    """A feed that calls this package LedFx 3.1.0."""
    sha256 = hashlib.sha256(package).hexdigest()
    return feed_of(asset(SHA256=sha256, Size=len(package)))


@needs_openssl_3
def test_a_wrong_signature_is_never_published(job: ReleaseJob, tmp_path: Path) -> None:
    """The script checks what OpenSSL signed."""
    real = shutil.which("openssl")
    fake = tmp_path / "bin" / "openssl"
    fake.parent.mkdir()
    fake.write_text(
        f'#!/bin/sh\ncase "$*" in\n*" -sign") head -c 64 /dev/zero ;;\n'
        f'*) exec {real} "$@" ;;\nesac\n'
    )
    fake.chmod(0o755)
    done = job.sign(path=f"{fake.parent}:{os.environ['PATH']}")
    assert "'-verify'" in done.stderr
    assert done.returncode != 0
    assert not list(job.assets.glob("*.json"))


@needs_openssl_3
def test_a_secret_that_is_no_key_signs_nothing(job: ReleaseJob) -> None:
    done = job.sign(key="not a key")
    assert "'openssl', 'pkey'" in done.stderr
    assert done.returncode != 0
    assert not list(job.assets.glob("*.json"))


@needs_openssl_3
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
            Ed25519PrivateKey.generate()
            .private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
            .decode(),
            "The signing key is not in ledfx/update_source.json",
        ),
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


@pytest.fixture
def new_key(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    return importlib.import_module("new_update_key").new_key


@pytest.mark.parametrize("spare", [False, True])
def test_ledfx_takes_what_a_new_key_signs(
    new_key: Callable[..., None],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    spare: bool,
) -> None:
    private = tmp_path / "key a.pem"
    new_key("a", private, spare=spare)

    told = capsys.readouterr().out
    line = next(line for line in told.splitlines() if line.startswith('"a": '))
    public = b64decode(json.loads(f"{{{line}}}")["a"])
    secret = private.read_text()
    assert not any(part in told for part in secret.splitlines()[1:-1])
    assert ("gh secret set" in told) is not spare
    if sys.platform != "win32":  # there the folder has the rights
        assert private.stat().st_mode & 0o777 == 0o600

    made = load_pem_private_key(secret.encode(), password=None)
    assert isinstance(made, Ed25519PrivateKey)
    package = check_update(
        signed(FEED, made), {"a": public}, wanted="3.1.0", running="3.0.0"
    )
    assert package.sha256 == SHA256


def test_a_key_goes_only_to_a_good_place(
    new_key: Callable[..., None], tmp_path: Path
) -> None:
    in_repository = ROOT / "tests" / "key.pem"
    with pytest.raises(SystemExit, match="can't be in the repository"):
        new_key("a", in_repository, spare=False)
    assert not in_repository.exists()
    with pytest.raises(SystemExit, match="There is no folder"):
        new_key("a", tmp_path / "missing" / "key.pem", spare=False)
    other = tmp_path / "key.pem"
    other.write_text("another key")
    with pytest.raises(SystemExit, match="is there already"):
        new_key("a", other, spare=False)
    assert other.read_text() == "another key"
