"""Vendor the Scalar API reference bundle that /api/v2/docs serves offline.

Usage:
    uv run python tools/update_scalar.py <version>   e.g. 1.72.2
    uv run python tools/update_scalar.py --sync

The bundle comes from the npm registry tarball and is verified against its
dist.integrity (sha512); a mismatch refuses. Each bump adds about 1.25 MB of
compressed history (the bundle is 4.4 MB), so bump deliberately.

Writes ledfx/api/v2/docs/scalar.standalone.js, scalar.sha256 (checked by
tests/api_v2/test_scalar_vendored.py), SCALAR_VERSION and SCALAR_LICENSE, and
points the ?v= cache-buster on the script tag in docs.html at the version.

--sync takes the target from SCALAR_VERSION and rebuilds only if docs.html's
?v= differs. Renovate bumps SCALAR_VERSION; the scalar-vendored prek hook runs
--sync in the autofix workflow, which commits the rebuilt bundle to the PR.
In step, --sync exits 0 without touching the network.
"""

import base64
import hashlib
import io
import json
import re
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "ledfx" / "api" / "v2" / "docs"
# The registry's metadata carries dist.tarball and dist.integrity (sha512 of
# the tarball), so the bundle is verified against npm, not trusted from a CDN.
REGISTRY = "https://registry.npmjs.org/{name}/{version}"
SCALAR = "@scalar/api-reference"
MEMBER = "package/dist/browser/standalone.js"
# The npm package ships no LICENSE file and the scalar repo has no per-package
# release tags, so the text comes from the repo; the verified tarball's own
# package.json must declare MIT.
LICENSE = "https://raw.githubusercontent.com/scalar/scalar/main/LICENSE"
MANIFEST = "package/package.json"
# A folder in the source maps: that of a package that is packed into the bundle.
PACKED = re.compile(
    r"node_modules/\.pnpm/[^/]+?@(\d[^_/]*)[^/]*/node_modules/((?:@[^/]+/)?[^/]+)/"
)
# Also in a package's folders: some have code of others in them.
LICENSE_FILE = re.compile(r"/licen[cs]e(-[\w.]+)?(\.md|\.txt)?$", re.IGNORECASE)
MAX_BYTES = 20 * 1024 * 1024


def fetch(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(MAX_BYTES + 1)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(f"could not fetch {url}: {exc}") from exc
    if len(data) > MAX_BYTES:
        raise SystemExit(f"{url} is larger than {MAX_BYTES} bytes; refusing")
    return data


def fetch_package(name: str, version: str) -> dict[str, bytes]:
    """The files of a package's registry tarball, after checking dist.integrity."""
    url = REGISTRY.format(name=name, version=version)
    try:
        dist = json.loads(fetch(url))["dist"]
        tarball, integrity = dist["tarball"], dist["integrity"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"{url}: no dist.tarball and dist.integrity") from exc
    # urlopen also takes http:// and file://; the sha512 check only runs after
    # the download, so refuse anything but https before fetching.
    if not str(tarball).startswith("https://"):
        raise SystemExit(f"{url}: dist.tarball {tarball!r} is not an https URL")
    data = fetch(tarball)
    algorithm, _, expected = integrity.partition("-")
    if algorithm != "sha512":
        raise SystemExit(f"{url}: integrity {integrity!r} is not sha512")
    actual = base64.b64encode(hashlib.sha512(data).digest()).decode()
    if actual != expected:
        raise SystemExit(
            f"{tarball}: sha512 does not match the registry; not vendoring"
        )
    files: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for member in archive:
                if content := archive.extractfile(member):
                    files[member.name] = content.read(MAX_BYTES + 1)
    except tarfile.TarError as exc:
        raise SystemExit(f"{tarball}: {exc}") from exc
    return files


def bundle_of(scalar: dict[str, bytes]) -> bytes:
    try:
        bundle, manifest = scalar[MEMBER], json.loads(scalar[MANIFEST])
    except (KeyError, ValueError) as exc:
        raise SystemExit(f"{SCALAR}: no {MEMBER} or {MANIFEST}: {exc}") from exc
    declared = manifest.get("license")
    if declared != "MIT":
        raise SystemExit(f"{SCALAR}: package.json declares {declared!r}, not MIT")
    if len(bundle) > MAX_BYTES:
        raise SystemExit(f"{MEMBER} is larger than {MAX_BYTES} bytes; refusing")
    return bundle


def licenses_of_packed(scalar: dict[str, bytes]) -> str:
    """The licenses of the packages in the bundle, which its source maps name."""
    packed = {
        (name, version)
        for path, content in scalar.items()
        if path.endswith(".map")
        for source in json.loads(content)["sources"]
        for version, name in PACKED.findall(source)
    }
    sections = []
    for name, version in sorted(packed):
        files = fetch_package(name, version)
        texts = [
            content.decode("utf-8", "replace")
            for path, content in files.items()
            if LICENSE_FILE.search(path)
        ]
        manifest = next(p for p in files if re.fullmatch(r"[^/]+/package\.json", p))
        kind = json.loads(files[manifest]).get("license")
        text = "\n\n".join(texts) or "The package has no license text."
        sections.append(f"\n## {name} - {version} ({kind})\n\n{text}\n")
    if not sections:
        return ""
    lines = "\n# Packed in scalar.standalone.js\n" + "".join(sections)
    return "\n".join(line.rstrip() for line in lines.splitlines()) + "\n"


SCRIPT_TAG = r"(scalar\.standalone\.js\?v=)\d+\.\d+\.\d+"


def main(version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"not a version: {version!r}")
    # Fetch everything before writing anything, so a bad fetch leaves the tree intact.
    scalar = fetch_package(SCALAR, version)
    bundle = bundle_of(scalar)
    license_text = fetch(LICENSE)
    if not license_text.startswith(b"MIT License"):
        raise SystemExit(
            "licence text does not start with 'MIT License'; not vendoring"
        )
    license_text += licenses_of_packed(scalar).encode()
    html = (DOCS / "docs.html").read_text(encoding="utf-8")
    html, count = re.subn(SCRIPT_TAG, rf"\g<1>{version}", html)
    if count != 1:
        raise SystemExit(
            f"docs.html: expected one scalar script tag with ?v=, found {count}"
        )
    digest = hashlib.sha256(bundle).hexdigest()
    (DOCS / "scalar.standalone.js").write_bytes(bundle)
    (DOCS / "scalar.sha256").write_text(
        f"{digest}  scalar.standalone.js\n", encoding="utf-8", newline="\n"
    )
    (DOCS / "SCALAR_VERSION").write_text(f"{version}\n", encoding="utf-8", newline="\n")
    (DOCS / "SCALAR_LICENSE").write_bytes(license_text)
    (DOCS / "docs.html").write_text(html, encoding="utf-8", newline="\n")
    print(f"Scalar {version}: {len(bundle)} bytes, sha256 {digest}")


def sync() -> None:
    target = (DOCS / "SCALAR_VERSION").read_text(encoding="utf-8").strip()
    match = re.search(SCRIPT_TAG, (DOCS / "docs.html").read_text(encoding="utf-8"))
    built = match.group(0).rsplit("=", 1)[1] if match else None
    if built == target:
        return
    print(f"Scalar bundle is {built}, SCALAR_VERSION wants {target}: rebuilding")
    main(target)


if __name__ == "__main__":
    if sys.argv[1:] == ["--sync"]:
        sync()
    elif len(sys.argv) == 2 and not sys.argv[1].startswith("-"):
        main(sys.argv[1])
    else:
        raise SystemExit(__doc__)
