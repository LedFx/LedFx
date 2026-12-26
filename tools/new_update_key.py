"""Make a key that signs LedFx's updates. For the owner, on their own computer:

    uv run python tools/new_update_key.py NAME FILE

It writes the private half to FILE, and says where each half goes. FILE has to be in a
folder that only you can read, such as your user folder: on Windows it gets the rights of
that folder.
"""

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


def new_key(name: str, file: Path) -> None:
    if file.resolve().is_relative_to(ROOT):
        sys.exit("The private half can't be in the repository: choose another folder.")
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
Show it to nobody, and never put it into the repository.

- The key that signs the releases: give it to the release job, then delete the file.
  This works in PowerShell too:
  cat "{file}" | gh secret set UPDATE_SIGNING_KEY --repo LedFx/LedFx --env production
- The spare key: keep the file offline. It never goes to GitHub.""")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    new_key(sys.argv[1], Path(sys.argv[2]))
