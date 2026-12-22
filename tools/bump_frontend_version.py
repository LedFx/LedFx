"""Relabel the bundled UI for a backend patch without rebuilding its features.

It changes the version in the bundle and, where there is one, in BUILD_INFO.json.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

from update_frontend import (
    BUILD_INFO,
    ROOT,
    VENDORED,
    read_build_info,
    write_build_info,
)


def bump_frontend(root: Path, old_version: str, new_version: str) -> str:
    manifest_path = root / "asset-manifest.json"
    manifest_text = manifest_path.read_text()
    manifest = json.loads(manifest_text)
    bundle = root / manifest["files"]["main.js"].lstrip("/")
    old_name = bundle.name
    text = bundle.read_text()
    old_label = f'rE:"{old_version}"'
    new_label = f'rE:"{new_version}"'
    if text.count(old_label) != 1:
        raise ValueError(
            "Expected exactly one frontend version export; inspect the bundle"
        )
    text = text.replace(old_label, new_label)
    # Hash the executable body, excluding the license comment that names the file.
    body = text.split("\n", 1)[1]
    digest = hashlib.sha256(body.encode()).hexdigest()[:8]
    new_name = f"main.{digest}.js"
    new_bundle = bundle.with_name(new_name)
    license_path = bundle.with_name(old_name + ".LICENSE.txt")
    new_license = bundle.with_name(new_name + ".LICENSE.txt")
    if new_bundle.exists() or new_license.exists():
        raise ValueError("Destination assets already exist")
    if not license_path.is_file():
        raise ValueError("Missing bundle license file")

    index_path = root / "index.html"
    index_text = index_path.read_text()
    worker_path = root / "service-worker.js"
    worker_text = worker_path.read_text()
    for name, contents in (
        ("index", index_text),
        ("manifest", manifest_text),
        ("service worker", worker_text),
    ):
        if old_name not in contents:
            raise ValueError(f"Missing bundle reference in {name}")
    index_text = index_text.replace(old_name, new_name)
    worker_text = worker_text.replace(old_name, new_name)
    # Workbox caches index.html by revision; change it with the script reference.
    index_revision = hashlib.md5(index_text.encode(), usedforsecurity=False).hexdigest()
    worker_text, count = re.subn(
        r"('revision':')[^']+(',\s*'url':'/index\.html')",
        lambda match: match[1] + index_revision + match[2],
        worker_text,
    )
    if count != 1:
        raise ValueError("Expected exactly one index.html precache revision")

    build_info_path = root / BUILD_INFO
    build_info = read_build_info(build_info_path) if build_info_path.is_file() else None

    # Everything is read and checked: from here on the files change.
    new_bundle.write_text(text.replace(old_name, new_name))
    license_path.rename(new_license)
    bundle.unlink()
    index_path.write_text(index_text)
    manifest_path.write_text(manifest_text.replace(old_name, new_name))
    worker_path.write_text(worker_text)
    if build_info is not None:
        build_info["label"] = new_version
        write_build_info(build_info_path, build_info)
    return new_name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_version")
    parser.add_argument("new_version")
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="the LedFx checkout to change; without it, the one this tool is in",
    )
    args = parser.parse_args()
    bundle = args.root / VENDORED
    print(bump_frontend(bundle, args.old_version, args.new_version))


if __name__ == "__main__":
    main()
