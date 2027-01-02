"""Update an installed LedFx to a new build, as its own button does it.

Only for CI: it installs LedFx, and deletes nothing.

Usage: uv run python .github/scripts/check_update.py VERSION PACKAGE OLDER
PACKAGE is the folder with the package of the new build and Velopack's list of it. The
LedFx that gets updated is the newest release before VERSION that can update itself. If
there is none, or VERSION is a dev version, which no release gets, it is the one whose
setup is in the folder OLDER.

This computer stands in for GitHub: the installed LedFx is told to ask a server here, and
to trust a key that is made here. First comes what LedFx must not install.
"""

import io
import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from base64 import b64encode
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psutil
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey
from cryptography.hazmat.primitives.hashes import SHA384
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from packaging.version import Version

from ledfx.update_list import (
    Signature,
    list_name,
    package_name,
    signed_bytes,
    velopack_version,
    write_list,
)

REPOSITORY = "LedFx/LedFx"
PORT = 8899  # not the usual one: the new LedFx has to get the options of the old one
API = f"http://127.0.0.1:{PORT}/api/v2"
RUN_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
OLDER_THAN_ALL = "0.0.0"

# What LedFx says, by the key of the sentence.
NOT_ACCEPTED = "update_not_accepted"
NONE_KNOWN = "update_none_known"


class Key:
    """A key for updates, which is two."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.ecdsa_p384 = ec.generate_private_key(ec.SECP384R1())
        self.ml_dsa_87 = MLDSA87PrivateKey.generate()

    def public(self) -> dict[str, str]:
        """The public halves, as update_source.json has them."""
        point = self.ecdsa_p384.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )
        return {
            "ecdsa_p384": b64encode(point).decode(),
            "ml_dsa_87": b64encode(
                self.ml_dsa_87.public_key().public_bytes_raw()
            ).decode(),
        }

    def sign(self, feed: bytes) -> Signature:
        message = signed_bytes(feed)
        return Signature(
            self.name,
            self.ecdsa_p384.sign(message, ec.ECDSA(SHA384())),
            self.ml_dsa_87.sign(message),
        )


class Offer(NamedTuple):
    """What GitHub's stand-in calls the latest release, and the files of it."""

    version: str
    signed_list: bytes
    package: bytes


class Refusal(NamedTuple):
    what: str
    offer: Offer
    sentence: str


def refusals(right: Offer, feed: bytes, key: Key) -> Iterator[Refusal]:
    """What LedFx must not install, and what it says then."""

    def signed_with(signature: Signature, of: bytes = feed) -> Offer:
        return right._replace(signed_list=write_list(of, [signature]))

    good = key.sign(feed)
    stranger = Key("stranger").sign(feed)
    yield Refusal("an unknown key", signed_with(stranger), NOT_ACCEPTED)
    yield Refusal("a wrong signature", signed_with(key.sign(feed + b" ")), NOT_ACCEPTED)
    yield Refusal(
        "only the ECDSA signature",
        signed_with(good._replace(ml_dsa_87=stranger.ml_dsa_87)),
        NOT_ACCEPTED,
    )
    yield Refusal(
        "only the ML-DSA signature",
        signed_with(good._replace(ecdsa_p384=stranger.ecdsa_p384)),
        NOT_ACCEPTED,
    )

    (asset,) = json.loads(feed)["Assets"]
    names = {
        "Version": velopack_version(OLDER_THAN_ALL),
        "FileName": package_name(OLDER_THAN_ALL),
    }
    older_feed = json.dumps({"Assets": [asset | names]}).encode()
    older = signed_with(key.sign(older_feed), older_feed)
    yield Refusal("an older version under the new number", older, NOT_ACCEPTED)
    yield Refusal(
        "an older version", older._replace(version=OLDER_THAN_ALL), NONE_KNOWN
    )

    changed = right.package[:-1] + bytes([right.package[-1] ^ 1])
    yield Refusal("a changed package", right._replace(package=changed), NOT_ACCEPTED)


class GitHub(ThreadingHTTPServer):
    """Stands in for GitHub."""

    daemon_threads = True

    def __init__(self, offer: Offer) -> None:
        super().__init__(("127.0.0.1", 0), _Answers)
        self.offer = offer
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def source(self, key: Key) -> dict[str, object]:
        """The update_source.json of a LedFx that asks here."""
        address = f"http://127.0.0.1:{self.server_port}"
        return {
            "latest": f"{address}/latest",
            "releases": f"{address}/releases",
            "files": f"{address}/v{{version}}/",
            "keys": {key.name: key.public()},
        }


class _Answers(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        assert isinstance(self.server, GitHub)
        offer = self.server.offer
        latest = {
            "tag_name": f"v{offer.version}",
            "published_at": "2026-12-01T00:00:00Z",
            "html_url": f"https://github.com/{REPOSITORY}/releases",
            "body": "",
        }
        files = {
            "/latest": json.dumps(latest).encode(),
            "/releases": b"[]",
            f"/v{offer.version}/{list_name(offer.version)}": offer.signed_list,
            f"/v{offer.version}/{package_name(offer.version)}": offer.package,
        }
        content = files.get(self.path)
        self.send_response(404 if content is None else 200)
        self.send_header("Content-Length", str(len(content or b"")))
        self.end_headers()
        self.wfile.write(content or b"")


def ask(method: str, path: str, body: object = None) -> tuple[int, bytes]:
    """LedFx's answer, which is JSON. Raises an OSError when no LedFx is there."""
    request = Request(
        API + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=60) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def press_update_now() -> str | None:
    """Do what the button of LedFx's page does. Returns which sentence says why LedFx
    didn't install the update, or None: then it ends, for the new one."""
    status, answer = ask("POST", "/system/update/install")
    job = json.loads(answer)
    if status != 202:
        return job["message"]["key"]
    while job["status"] == "running":
        time.sleep(0.2)
        try:
            status, answer = ask("GET", f"/jobs/{job['id']}")
        except OSError:
            return None
        if status != 200:  # the new LedFx doesn't know the job
            return None
        job = json.loads(answer)
    return job["problem"]["message"]["key"] if job["status"] == "failed" else None


def wait_until(what: str, is_so: Callable[[], bool], seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if is_so():
                return
        except OSError:  # LedFx doesn't answer
            pass
        time.sleep(1)
    sys.exit(f"Not in {seconds:.0f} seconds: {what}")


def expect(what: str, found: object, wanted: object) -> None:
    if found != wanted:
        sys.exit(f"{what}: {found!r} instead of {wanted!r}")
    print(f"ok: {what}: {found}", flush=True)


def running_version() -> str:
    return json.loads(ask("GET", "/system")[1])["version"]


class Installation:
    """The LedFx that its setup puts on this Windows."""

    def __init__(self, setup: Path) -> None:
        subprocess.run([setup, "/S"], check=True, timeout=300)
        self.folder = Path(os.environ["LOCALAPPDATA"], "LedFx", "current")
        self.program = self.folder / "LedFx.exe"

    def processes(self) -> list[psutil.Process]:
        return [
            process
            for process in psutil.process_iter(["exe"])
            if process.info["exe"] and Path(process.info["exe"]) == self.program
        ]

    def start_on_login(self) -> None:
        subprocess.run(
            ["reg", "add", RUN_KEY, "/v", "LedFx", "/d", f'"{self.program}"', "/f"],
            check=True,
        )

    def login(self) -> str:
        """How Windows starts it when the user signs in."""
        return subprocess.run(
            ["reg", "query", RUN_KEY, "/v", "LedFx"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def logs(self) -> Iterator[Path]:
        yield Path(os.environ["LOCALAPPDATA"], "velopack", "velopack_LedFx.log")


class Kept(NamedTuple):
    """What an update leaves as it is."""

    options: list[str]
    login: str
    lights: list[tuple[str, bool, str, float]]


def what_is_there(ledfx: Installation) -> Kept:
    processes = ledfx.processes()
    expect("how many LedFx run", len(processes), 1)
    lights = [
        (
            light["name"],
            light["active"],
            light["effect"]["type"],
            light["effect"]["config"]["speed"],
        )
        for light in json.loads(ask("GET", "/virtuals")[1])
    ]
    return Kept(processes[0].cmdline()[1:], ledfx.login(), lights)


def add_a_light() -> None:
    light = {"type": "dummy", "config": {"name": "Kept", "pixel_count": 50}}
    device = json.loads(ask("POST", "/devices", light)[1])
    effect = {"type": "rainbow", "config": {"speed": 3.0}}
    status, _ = ask("PUT", f"/virtuals/{device['own_virtual_id']}/effect", effect)
    expect("an effect on a light", status, 200)


def gh(*args: str) -> str:
    return subprocess.run(
        ["gh", *args], check=True, stdout=subprocess.PIPE, encoding="utf-8"
    ).stdout


def published_setup(version: str, folder: Path) -> Path | None:
    """The setup of the newest release before this version that can update itself. None
    for a dev version, such as 3.1.0-dev0: no release gets that, and 3.0 refuses it."""
    if Version(version).is_devrelease:
        return None
    releases = json.loads(gh("api", f"repos/{REPOSITORY}/releases?per_page=100"))
    older = [
        found
        for release in releases
        if not release["draft"]
        and Version(found := release["tag_name"].removeprefix("v")) < Version(version)
        and f"LedFx-{found}-update.json" in {file["name"] for file in release["assets"]}
    ]
    if not older:
        return None
    newest = max(older, key=Version)
    archive = f"LedFx-{newest}-win-x64-setup.zip"
    download = ("release", "download", f"v{newest}", "--repo", REPOSITORY)
    gh(*download, "--pattern", archive, "--dir", str(folder))
    with zipfile.ZipFile(folder / archive) as files:
        files.extractall(folder)
    return folder / f"LedFx-{newest}-setup.exe"


def source_file(app: Path) -> Path:
    """The update_source.json of an installed LedFx. The one that gets the update can be
    older than this code, with the file in another folder of ledfx/."""
    (file,) = (app / "_internal" / "ledfx").rglob("update_source.json")
    return file


def check_update(
    ledfx: Installation, settings: Path, version: str, package: Path
) -> str:
    """Returns the version that LedFx had before."""
    key = Key("trial")
    feed = (package / "releases.win.json").read_bytes()
    right = Offer(
        version,
        write_list(feed, [key.sign(feed)]),
        (package / package_name(version)).read_bytes(),
    )
    github = GitHub(right)
    source_file(ledfx.folder).write_text(json.dumps(github.source(key)))

    subprocess.Popen(
        [ledfx.program, "-c", settings, "-p", str(PORT), "-vv"],
        cwd=ledfx.folder,  # as from its shortcut
        env=os.environ | {"IS_RELEASE": "true"},  # a test build doesn't update itself
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wait_until("LedFx answers", lambda: bool(running_version()), 120)
    old = running_version()
    add_a_light()
    ledfx.start_on_login()
    before = what_is_there(ledfx)

    was_running = ledfx.processes()
    for what, offer, sentence in refusals(right, feed, key):
        github.offer = offer
        expect(f"LedFx refuses {what}", press_update_now(), sentence)
        expect("the LedFx that runs", running_version(), old)
        expect("it never ended", ledfx.processes() == was_running, True)

    # The page's sentence is the same for all of them.
    for log in settings.glob("*.log"):
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if " Refused " in line:
                print(f"LedFx's log: {line}", flush=True)

    github.offer = right
    if (sentence := press_update_now()) is not None:
        sys.exit(f"LedFx refuses the right update: {sentence}")
    wait_until(f"LedFx {version} runs", lambda: running_version() == version, 180)
    expect("what the update left as it was", what_is_there(ledfx), before)
    last = json.loads(ask("GET", "/system/update")[1])["last_install"]
    versions = last["from_version"], last["to_version"], last["succeeded"]
    expect("what LedFx says about its last update", versions, (old, version, True))
    return old


def main(version: str, package: Path, older: Path) -> None:
    if not os.environ.get("CI"):
        sys.exit("Only for CI: this installs LedFx")
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # LedFx's log can have any character
    work = Path(os.environ["RUNNER_TEMP"], "check-update")
    work.mkdir()
    setup = published_setup(version, work)
    kind = "the newest release before this one"
    if setup is None:
        (setup,) = older.glob("*.exe")
        kind = f"made from this code, as no release would update itself to {version}"
    print(f"Starting from {setup.name}, {kind}.", flush=True)
    settings = work / "My lights"
    ledfx = Installation(setup)
    try:
        old = check_update(ledfx, settings, version, package)
    except BaseException:
        for log in (*settings.glob("*.log"), *ledfx.logs()):
            if log.exists():
                print(f"::group::{log.name}")
                print(log.read_text(encoding="utf-8", errors="replace")[-20000:])
                print("::endgroup::", flush=True)
        raise
    finally:
        for process in ledfx.processes():
            process.kill()
    print(f"::notice::LedFx {old} ({kind}) updated itself to {version}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
