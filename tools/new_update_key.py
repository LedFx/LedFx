# /// script
# requires-python = ">=3.11"
# dependencies = ["cryptography>=48"]
#
# [tool.uv]
# exclude-newer = "14 days"
# ///
"""Make a key that signs LedFx's updates, or look at one. For whoever publishes LedFx.
It needs uv and no checkout of LedFx, only this file, which uv can fetch by its address:

    uv run new_update_key.py NAME FILE
    uv run new_update_key.py NAME FILE --spare
    uv run new_update_key.py --check FILE

The first two write the private half to FILE and the public one beside it, and say where
each goes. The spare key is for the day when the one that signs is lost or stolen. The
last one says whether a copy of FILE is still whole.

A key is two keys, one for ECDSA with P-384 and one for ML-DSA-87.
ledfx/update_list.py says why, and reads what this writes: tests/test_signed_update.py
holds the two together.
"""

import argparse
import json
import re
import sys
from base64 import b64encode
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey
from cryptography.hazmat.primitives.hashes import SHA384
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
)

PRIVATE_HALF = re.compile(
    "-----BEGIN PRIVATE KEY-----.+?-----END PRIVATE KEY-----", re.DOTALL
)
# Not the text that signs an update
TRIED_WITH = b"Is this key whole?"


def public_half(file: Path) -> str:
    """What belongs to the private half in the file, as ledfx/update_source.json has it,
    once both keys in the file have signed something."""
    try:
        halves = PRIVATE_HALF.findall(
            file.read_text(encoding="utf-8", errors="replace")
        )
    except OSError as error:
        sys.exit(f"{file} can't be read: {error.strerror}.")
    if len(halves) != 2:
        sys.exit(f"{file} is no key for updates: it has {len(halves)} keys, not two.")
    try:
        ecdsa_p384, ml_dsa_87 = (
            load_pem_private_key(half.encode(), password=None) for half in halves
        )
    except ValueError:
        sys.exit(f"{file} is damaged: it can't sign.")
    if not (
        isinstance(ecdsa_p384, ec.EllipticCurvePrivateKey)
        and isinstance(ecdsa_p384.curve, ec.SECP384R1)
        and isinstance(ml_dsa_87, MLDSA87PrivateKey)
    ):
        sys.exit(f"{file} doesn't have a P-384 key and then an ML-DSA-87 key.")
    ecdsa = ec.ECDSA(SHA384())
    ecdsa_p384.public_key().verify(
        ecdsa_p384.sign(TRIED_WITH, ecdsa), TRIED_WITH, ecdsa
    )
    ml_dsa_87.public_key().verify(ml_dsa_87.sign(TRIED_WITH), TRIED_WITH)
    point = ecdsa_p384.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    return json.dumps(
        {
            "ecdsa_p384": b64encode(point).decode(),
            "ml_dsa_87": b64encode(ml_dsa_87.public_key().public_bytes_raw()).decode(),
        }
    )


def public_file(file: Path) -> Path:
    """Beside ledfx-a.pem it is ledfx-a.public.txt."""
    return file.with_suffix(".public.txt")


def new_key(name: str, file: Path, *, spare: bool) -> None:
    folder = file.resolve().parent
    if not folder.is_dir():
        sys.exit(f"There is no folder {folder}: make it first.")
    if any((each / ".git").exists() for each in (folder, *folder.parents)):
        sys.exit("The private half can't be in a repository: choose another folder.")
    for each in (file, public_file(file)):
        if each.exists():
            sys.exit(f"{each} is there already: choose another name.")
    file.touch(mode=0o600, exist_ok=False)
    file.write_bytes(
        b"".join(
            key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
            for key in (
                ec.generate_private_key(ec.SECP384R1()),
                MLDSA87PrivateKey.generate(),
            )
        )
    )
    # Read again from the file, so it is there and whole.
    public = public_half(file)
    public_file(file).write_text(f'"{name}": {public}\n', encoding="ascii")
    print(f"""\
The public half is in {public_file(file)}, as one line.
It goes into ledfx/update_source.json, under "keys". Anybody may see it.

The private half is in {file}. Whoever has it can sign updates as LedFx.
Show it to nobody, and never put it into a repository. On Windows, everybody who can
open its folder can read it: if that isn't only you, make a new key in another folder.
""")
    if spare:
        print("""\
Keep the private half offline. It never goes to GitHub. To see whether a copy of it is
whole, start this again with --check and the copy.""")
    else:
        print(f"""\
Give it to the release job, then delete that file. This works in PowerShell too:

cat "{file}" | gh secret set UPDATE_SIGNING_KEY --repo LedFx/LedFx --env production""")


def check_key(file: Path) -> None:
    public = public_half(file)
    print(f"{file} is whole: both keys in it can sign.")
    beside = public_file(file)
    if not beside.exists():
        print(f"Its public half, which anybody may see:\n\n{public}")
    elif public in beside.read_text(encoding="ascii", errors="replace"):
        print(f"Its public half is the one in {beside}.")
    else:
        sys.exit(f"But {beside} has the public half of another key.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("name", nargs="?")
    parser.add_argument("file", type=Path)
    parser.add_argument("--spare", action="store_true")
    parser.add_argument("--check", action="store_true")
    chosen = parser.parse_args()
    if chosen.check:
        check_key(chosen.file)
    elif chosen.name is None:
        parser.error("give the key a name, such as a")
    else:
        new_key(chosen.name, chosen.file, spare=chosen.spare)
