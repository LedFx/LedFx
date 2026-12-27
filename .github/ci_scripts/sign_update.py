"""Write the signed list of a release, which LedFx checks before it updates itself.

Usage: python3 .github/ci_scripts/sign_update.py VERSION FEED FOLDER
FEED is the releases.win.json that Velopack made. FOLDER has the files of the release,
the package among them, and gets the list. The private key, as
tools/new_update_key.py made it, is in the variable UPDATE_SIGNING_KEY. Its public half
has to be in ledfx/update_source.json.

It installs nothing, as nobody else's code may come near the key: OpenSSL 3.5 or newer
signs, as Ubuntu 26.04 has it, and ledfx/update_list.py, which has the format, needs only
Python. Beside this script it needs that file and ledfx/update_source.json.
"""

import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

# Not as a part of LedFx: that would need all of it. At the end of the path, as LedFx has
# modules with ordinary names.
sys.path.append(str(Path(__file__).resolve().parents[2] / "ledfx"))

from update_list import (
    MAX_LIST_BYTES,
    PACKAGE_ID,
    PublicKeys,
    Signature,
    UpdateRefused,
    list_name,
    package_in,
    private_halves,
    signed_bytes,
    update_source,
    velopack_version,
    write_list,
)


def openssl(private_key: str, *arguments: str | Path) -> bytes:
    """What OpenSSL answers. It reads the key from a pipe, so no file ever has it."""
    return subprocess.run(
        ["openssl", *arguments],
        input=private_key.encode(),
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def public_half(private_key: str) -> bytes:
    return openssl(
        private_key, "pkey", "-in", "/dev/stdin", "-pubout", "-outform", "DER"
    )


def signature_of(
    message: Path, private_key: str, always_the_same: str, *digest: str
) -> bytes:
    """Signs, and checks what OpenSSL signed. Both kinds of keys sign with a random
    number, unless an option makes it from the key and the message. A rerun of the
    release needs that: it finds the list of the first run published, and may not make
    another one."""
    use_key = ("pkeyutl", "-inkey", "/dev/stdin", "-rawin", *digest, "-in", message)
    signature = message.with_name("signature")
    signature.write_bytes(
        openssl(private_key, *use_key, "-pkeyopt", always_the_same, "-sign")
    )
    openssl(private_key, *use_key, "-verify", "-sigfile", signature)
    return signature.read_bytes()


def sign(feed: bytes, key_file: str) -> Signature:
    ecdsa_p384, ml_dsa_87 = private_halves(key_file)
    # The key is at the end. What is before it says of which kind it is.
    public = PublicKeys(
        ecdsa_p384=public_half(ecdsa_p384)[-97:],
        ml_dsa_87=public_half(ml_dsa_87)[-2592:],
    )
    names = [name for name, key in update_source().keys.items() if key == public]
    if not names:
        raise UpdateRefused("The signing key is not in ledfx/update_source.json")
    with tempfile.TemporaryDirectory() as folder:
        message = Path(folder, "message")
        message.write_bytes(signed_bytes(feed))
        return Signature(
            key=names[0],
            ecdsa_p384=signature_of(
                message, ecdsa_p384, "nonce-type:1", "-digest", "sha384"
            ),
            ml_dsa_87=signature_of(message, ml_dsa_87, "deterministic:1"),
        )


def inside(package: Path) -> tuple[str | None, str | None]:
    """The id and the version that the package itself has, in its .nuspec."""
    with zipfile.ZipFile(package) as files:
        specs = [name for name in files.namelist() if name.endswith(".nuspec")]
        if len(specs) != 1:
            raise UpdateRefused(f"{package.name} has {len(specs)} .nuspec files")
        spec = ElementTree.fromstring(files.read(specs[0]))
    return spec.findtext("{*}metadata/{*}id"), spec.findtext("{*}metadata/{*}version")


def write_signed_list(version: str, feed: bytes, folder: Path, key_file: str) -> Path:
    """Refuses what LedFx would refuse, and a package that isn't the one in the feed."""
    package = package_in(feed, version)
    content = (folder / package.file_name).read_bytes()
    found = len(content), hashlib.sha256(content).hexdigest()
    if found != (package.size, package.sha256):
        raise UpdateRefused(f"{package.file_name} is not the package in the feed")
    it_is = inside(folder / package.file_name)
    if it_is != (PACKAGE_ID, velopack_version(version)):
        raise UpdateRefused(f"{package.file_name} is {it_is} inside")
    signed_list = write_list(feed, [sign(feed, key_file)])
    if len(signed_list) > MAX_LIST_BYTES:
        raise UpdateRefused("The list is too long: shorten the release notes in it")
    path = folder / list_name(version)
    path.write_bytes(signed_list)
    return path


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    version, feed, folder = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    try:
        written = write_signed_list(
            version, feed.read_bytes(), folder, os.environ["UPDATE_SIGNING_KEY"]
        )
    except UpdateRefused as error:
        sys.exit(f"Not signed: {error}")
    except subprocess.CalledProcessError as error:
        sys.exit(f"Not signed: {error} ML-DSA needs OpenSSL 3.5 or newer.")
    print(f"Signed {written}")


if __name__ == "__main__":
    main()
