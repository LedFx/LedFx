"""Make a key that signs LedFx's updates, or look at one. For whoever publishes LedFx:

    uv run python tools/new_update_key.py NAME FILE
    uv run python tools/new_update_key.py NAME FILE --spare
    uv run python tools/new_update_key.py --check FILE

The first two write the private half to FILE, and say where each half goes. The spare key
is for the day when the one that signs is lost or stolen. The last one says whether a
FILE is still whole, and shows its public half.

A key is two keys, one for ECDSA with P-384 and one for ML-DSA-87: see ledfx/update_list.py.
"""

import argparse
import json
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

from ledfx.update_list import (
    PublicKeys,
    UpdateRefused,
    private_halves,
    update_source,
)

ROOT = Path(__file__).resolve().parents[1]
# Not the text that signs an update
TRIED_WITH = b"Is this key whole?"


def public_half(file: Path) -> PublicKeys:
    """What belongs to the private half in the file, once both keys in it have signed
    something."""
    try:
        text = file.read_text(encoding="utf-8", errors="replace")
        ecdsa_p384, ml_dsa_87 = (
            load_pem_private_key(half.encode(), password=None)
            for half in private_halves(text)
        )
    except (OSError, UpdateRefused) as error:
        sys.exit(f"{file} is no key for updates: {error}.")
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
    return PublicKeys(
        ecdsa_p384=ecdsa_p384.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        ),
        ml_dsa_87=ml_dsa_87.public_key().public_bytes_raw(),
    )


def as_in_the_source(key: PublicKeys) -> str:
    """One line for ledfx/update_source.json."""
    return json.dumps(
        {name: b64encode(half).decode() for name, half in key._asdict().items()}
    )


def new_key(name: str, file: Path, *, spare: bool) -> None:
    if file.resolve().is_relative_to(ROOT):
        sys.exit("The private half can't be in the repository: choose another folder.")
    if not file.parent.is_dir():
        sys.exit(f"There is no folder {file.parent}: make it first.")
    try:
        file.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        sys.exit(f"{file} is there already: choose another name.")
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
    public = as_in_the_source(public_half(file))
    print(f"""\
The public half goes into ledfx/update_source.json, under "keys", as one line:

"{name}": {public}

The private half is in {file}. Whoever has it can sign updates as LedFx.
Show it to nobody, and never put it into the repository. On Windows, everybody who can
open its folder can read it: if that isn't only you, make a new key in another folder.
""")
    if spare:
        print("""\
Keep this file offline. It never goes to GitHub. To see whether a copy is whole:

uv run python tools/new_update_key.py --check COPY""")
    else:
        print(f"""\
Give it to the release job, then delete the file. This works in PowerShell too:

cat "{file}" | gh secret set UPDATE_SIGNING_KEY --repo LedFx/LedFx --env production""")


def check_key(file: Path) -> None:
    public = public_half(file)
    names = [name for name, key in update_source().keys.items() if key == public]
    known = f"the key {names[0]!r}" if names else "not"
    print(f"""\
{file} is whole: both keys in it can sign. This is its public half, which anybody may see:

{as_in_the_source(public)}

It is {known} in ledfx/update_source.json.""")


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
