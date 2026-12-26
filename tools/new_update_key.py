"""Make a key that signs LedFx's updates. For the owner, on their own computer:

    uv run python tools/new_update_key.py NAME FILE
    uv run python tools/new_update_key.py NAME FILE --spare

It writes the private half to FILE, and says where each half goes. The spare key is for
the day when the one that signs is lost or stolen.
"""

import argparse
import sys
from base64 import b64encode
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)

ROOT = Path(__file__).resolve().parents[1]


def new_key(name: str, file: Path, *, spare: bool) -> None:
    if file.resolve().is_relative_to(ROOT):
        sys.exit("The private half can't be in the repository: choose another folder.")
    if not file.parent.is_dir():
        sys.exit(f"There is no folder {file.parent}: make it first.")
    try:
        file.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        sys.exit(f"{file} is there already: choose another name.")
    key = Ed25519PrivateKey.generate()
    file.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
    public = b64encode(key.public_key().public_bytes_raw()).decode()
    print(f"""\
The public half goes into ledfx/update_source.json, under "keys":

"{name}": "{public}"

The private half is in {file}. Whoever has it can sign updates as LedFx.
Show it to nobody, and never put it into the repository. On Windows, everybody who can
open its folder can read it: if that isn't only you, make a new key in another folder.
""")
    if spare:
        print("Keep this file offline. It never goes to GitHub.")
    else:
        print(f"""\
Give it to the release job, then delete the file. This works in PowerShell too:

cat "{file}" | gh secret set UPDATE_SIGNING_KEY --repo LedFx/LedFx --env production""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("name")
    parser.add_argument("file", type=Path)
    parser.add_argument("--spare", action="store_true")
    chosen = parser.parse_args()
    new_key(chosen.name, chosen.file, spare=chosen.spare)
