"""Build the web UI from an exact frontend commit, and vendor it as ledfx_frontend/.

Usage:
    uv run python tools/update_frontend.py build --repository YeonV/LedFx-Frontend-v2 \
        --ref 2.2.0-b16 --out DIR [--label 3.0.0] [--work DIR]
    uv run python tools/update_frontend.py vendor DIR
    uv run python tools/update_frontend.py check

build resolves --ref (a tag, a branch or a full commit SHA) to one commit of an
allowed repository, checks it out, installs its locked dependencies without
their install scripts, adds the pinned visualiser module after checking its
sha256, and runs the frontend's own buildledfx script. DIR receives the built
files and BUILD_INFO.json, which records where they came from. It needs git,
node and yarn (classic) on PATH, and about 2 GB under --work for node_modules.

--label sets the version the UI shows (and compares with LedFx's latest
release) to X.Y.Z. To change it without a new build, for a patch release, use
tools/bump_frontend_version.py. Until the UI asks the backend for its version, a bundle
must not show a version below the LedFx release that ships it, or it offers
that release as an update forever.

vendor replaces ledfx_frontend/ with DIR (LedFx's own __init__.py stays),
points the frontend submodule at the built commit and repository, and stages
the change. check exits non-zero unless the bundle (with the version it shows),
BUILD_INFO.json and the submodule agree.

.github/workflows/frontend-update.yml runs build and vendor and opens the PR.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import TypedDict

ROOT = Path(__file__).resolve().parents[1]
VENDORED = "ledfx_frontend"
SUBMODULE = "frontend"
BUILD_INFO = "BUILD_INFO.json"

# The upstream, and the owner's fork for builds of work that upstream has not
# merged yet. A fork build ships only as an exception, with a release note.
ALLOWED_REPOSITORIES = (
    "YeonV/LedFx-Frontend-v2",
    "shauneccles/LedFx-Frontend-v2",
)

# The audio visualiser is not on npm: it is a release asset. Renovate bumps
# the tag; the sha256 is filled in by hand from the release's asset digest
# (gh release view <tag> -R YeonV/audio-visualiser --json assets), so a new
# module gets a person's look before it ships.
# renovate: datasource=github-releases depName=YeonV/audio-visualiser
VISUALISER_TAG = "v0.2.6"
VISUALISER_SHA256 = "9426a5e459a3eca087b9f1c69abc02c26c3ac3f78030c458dd98e8ea34d291bd"
VISUALISER = "yz-audio-visualiser.js"
VISUALISER_URL = (
    "https://github.com/YeonV/audio-visualiser/releases/download/{tag}/" + VISUALISER
)

# Files LedFx keeps from its own tree whatever the build contains.
LEDFX_OWNED = ("__init__.py", "__pycache__")
# Build output that is not part of the served UI (Electron's splash screen,
# the release workflow's notes).
NOT_SHIPPED = ("splash.html", "messages.md")

FULL_SHA = re.compile(r"[0-9a-f]{40}")
# BUILD_INFO.json values become workflow outputs and PR text: one line each.
CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
RELEASE_VERSION = re.compile(r"\d+\.\d+\.\d+")
# How the built UI exports the version it shows (package.json's). Every bundle so
# far has the short name rE for it.
SHOWN_VERSION = re.compile(r'rE:"([^"\s]*)"')
# The name has no slash, so it stays inside the bundle.
MAIN_SCRIPT = re.compile(r'src="/static/js/(main\.[^"/\\]+\.js)"')
BETA_SUFFIX = re.compile(r"(\d+\.\d+\.\d+)-b.*")
MAX_BYTES = 20 * 1024 * 1024


class BuildInfo(TypedDict):
    repository: str
    ref: str
    sha: str
    package_version: str  # package.json's version at that commit
    label: str  # the version the built UI shows
    node_version: str
    yarn_version: str
    visualiser_tag: str
    visualiser_sha256: str
    built_by: str  # the Actions run URL, or "local"


def run(command: Sequence[str], cwd: Path) -> str:
    """Run a command and return its stdout; a failure ends the tool."""
    program = shutil.which(command[0]) or command[0]  # yarn is yarn.cmd on Windows
    try:
        result = subprocess.run(
            [program, *command[1:]],
            cwd=cwd,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"{' '.join(command)} failed: {exc}") from exc
    return result.stdout


def fetch(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(MAX_BYTES + 1)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(f"could not fetch {url}: {exc}") from exc
    if len(data) > MAX_BYTES:
        raise SystemExit(f"{url} is larger than {MAX_BYTES} bytes; refusing")
    return data


def require_allowed(repository: str) -> None:
    if repository not in ALLOWED_REPOSITORIES:
        allowed = ", ".join(ALLOWED_REPOSITORIES)
        raise SystemExit(
            f"{repository!r} is not an allowed frontend repository ({allowed})"
        )


def clone_url(repository: str) -> str:
    return f"https://github.com/{repository}.git"


def resolve_ref(repository: str, ref: str) -> str:
    """The commit a tag, a branch or a full SHA names in the repository."""
    if FULL_SHA.fullmatch(ref.lower()):
        return ref.lower()
    tag, branch = f"refs/tags/{ref}", f"refs/heads/{ref}"
    listed = run(
        ["git", "ls-remote", clone_url(repository), tag, f"{tag}^{{}}", branch],
        ROOT,
    )
    commits: dict[str, str] = {}
    for line in listed.splitlines():
        sha, _, name = line.partition("\t")
        commits[name] = sha
    # An annotated tag lists its tag object, then the commit as <tag>^{}.
    tag_commit = commits.get(f"{tag}^{{}}", commits.get(tag))
    branch_commit = commits.get(branch)
    if tag_commit and branch_commit:
        raise SystemExit(f"{ref!r} is both a tag and a branch in {repository}")
    commit = tag_commit or branch_commit
    if commit is None:
        raise SystemExit(
            f"{repository} has no tag or branch {ref!r}; give a tag, a branch "
            "or a full 40-character commit SHA"
        )
    return commit


def shown_version(version: str) -> str:
    """The version buildledfx builds into the UI: it drops a -bN suffix."""
    beta = BETA_SUFFIX.fullmatch(version)
    return beta.group(1) if beta else version


def set_label(package_json: Path, label: str) -> None:
    package = json.loads(package_json.read_text(encoding="utf-8"))
    package["version"] = label
    # Indented as buildledfx's own edits leave it: JSON.stringify(pkg, null, 2).
    package_json.write_text(
        json.dumps(package, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def fetch_visualiser(destination: Path) -> None:
    module = fetch(VISUALISER_URL.format(tag=VISUALISER_TAG))
    digest = hashlib.sha256(module).hexdigest()
    if digest != VISUALISER_SHA256:
        raise SystemExit(
            f"{VISUALISER} {VISUALISER_TAG} has sha256 {digest}, "
            f"expected {VISUALISER_SHA256}; not building"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(module)


def built_by() -> str:
    run_id = os.environ.get("GITHUB_RUN_ID")
    if not run_id:
        return "local"
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{run_id}"


def build(
    repository: str, ref: str, out: Path, label: str | None, workdir: Path
) -> BuildInfo:
    """Build the UI at repository@ref into out, and record its source there."""
    require_allowed(repository)
    if label is not None and not RELEASE_VERSION.fullmatch(label):
        raise SystemExit(f"--label {label!r} is not a release version X.Y.Z")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    sha = resolve_ref(repository, ref)
    workdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="frontend-", dir=workdir) as checkout:
        source = Path(checkout)
        run(["git", "init", "--quiet"], source)
        run(
            ["git", "fetch", "--depth=1", "--no-tags", clone_url(repository), sha],
            source,
        )
        run(["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"], source)
        checked_out = run(["git", "rev-parse", "HEAD"], source).strip()
        if checked_out != sha:
            raise SystemExit(f"checked out {checked_out}, expected {sha}")

        package_json = source / "package.json"
        package_version = json.loads(package_json.read_text(encoding="utf-8"))[
            "version"
        ]
        if label is not None:
            set_label(package_json, label)
        # buildledfx fetches the latest visualiser only when none is there.
        fetch_visualiser(source / "public" / "modules" / VISUALISER)
        # Install scripts would fetch Electron, Playwright browsers and an
        # unpinned visualiser; patch-package is the one the build needs.
        run(["yarn", "install", "--frozen-lockfile", "--ignore-scripts"], source)
        # Outside CI, patch-package exits 0 when a patch does not apply.
        run(["yarn", "patch-package", "--error-on-fail"], source)
        run(["yarn", "buildledfx"], source)

        info = BuildInfo(
            repository=repository,
            ref=ref,
            sha=sha,
            package_version=package_version,
            label=label or shown_version(package_version),
            node_version=run(["node", "--version"], source).strip(),
            yarn_version=run(["yarn", "--version"], source).strip(),
            visualiser_tag=VISUALISER_TAG,
            visualiser_sha256=VISUALISER_SHA256,
            built_by=built_by(),
        )
        shutil.copytree(
            source / "build",
            out,
            ignore=shutil.ignore_patterns(*NOT_SHIPPED),
            dirs_exist_ok=True,
        )
    write_build_info(out / BUILD_INFO, info)
    print(
        f"Built {repository}@{sha} ({package_version}, shows {info['label']}) in {out}"
    )
    return info


def write_build_info(path: Path, info: BuildInfo) -> None:
    path.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8", newline="\n")


def read_build_info(path: Path) -> BuildInfo:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"{path} is not a JSON object")

    def text(key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str):
            raise SystemExit(f"{path}: {key!r} is missing or not a string")
        if CONTROL_CHARACTER.search(value):
            raise SystemExit(f"{path}: {key!r} has a control character")
        return value

    info = BuildInfo(
        repository=text("repository"),
        ref=text("ref"),
        sha=text("sha"),
        package_version=text("package_version"),
        label=text("label"),
        node_version=text("node_version"),
        yarn_version=text("yarn_version"),
        visualiser_tag=text("visualiser_tag"),
        visualiser_sha256=text("visualiser_sha256"),
        built_by=text("built_by"),
    )
    require_allowed(info["repository"])
    if not FULL_SHA.fullmatch(info["sha"]):
        raise SystemExit(f"{path}: sha {info['sha']!r} is not a full commit SHA")
    return info


def missing_assets(bundle: Path) -> list[str]:
    """Files index.html or asset-manifest.json name that the bundle lacks."""
    index = (bundle / "index.html").read_text(encoding="utf-8")
    # Every root-relative src or href: scripts, styles, fonts.css, favicons.
    named = set(re.findall(r'(?:src|href)="/(?!/)([^"#?]+)"', index))
    manifest = json.loads((bundle / "asset-manifest.json").read_text(encoding="utf-8"))
    named.update(path.lstrip("/") for path in manifest["files"].values())
    return sorted(path for path in named if not (bundle / path).is_file())


def shown_versions(bundle: Path) -> list[str]:
    """The version the UI shows, from the main script that index.html loads. More
    or less than one means that the bundle is not built as the tools expect."""
    index = (bundle / "index.html").read_text(encoding="utf-8")
    return [
        version
        for name in MAIN_SCRIPT.findall(index)
        for version in SHOWN_VERSION.findall(
            (bundle / "static" / "js" / name).read_text(encoding="utf-8")
        )
    ]


def visualiser_matches(bundle: Path, info: BuildInfo) -> bool:
    visualiser = bundle / "modules" / VISUALISER
    if not visualiser.is_file():
        return False
    return (
        hashlib.sha256(visualiser.read_bytes()).hexdigest() == info["visualiser_sha256"]
    )


def vendor(bundle: Path, repo_root: Path) -> BuildInfo:
    """Replace ledfx_frontend/ with bundle and move the submodule to its commit."""
    info = read_build_info(bundle / BUILD_INFO)
    # The bundle comes from a build that ran the frontend's dependencies: take
    # only plain files and directories, never a link to something outside it.
    for path in sorted(bundle.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            relative = path.relative_to(bundle).as_posix()
            raise SystemExit(f"{relative} is not a regular file; not vendoring")
    for required in ("index.html", "asset-manifest.json"):
        if not (bundle / required).is_file():
            raise SystemExit(f"{bundle} has no {required}")
    missing = missing_assets(bundle)
    if missing:
        raise SystemExit(f"{bundle} is missing {', '.join(missing)}; not vendoring")
    if not visualiser_matches(bundle, info):
        raise SystemExit(
            f"modules/{VISUALISER} does not match {BUILD_INFO}'s sha256; not vendoring"
        )
    target = repo_root / VENDORED
    source, destination = bundle.resolve(), target.resolve()
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise SystemExit(f"{bundle} and {target} overlap; vendor a separate build")
    if (repo_root / SUBMODULE / ".git").exists():
        raise SystemExit(
            f"the {SUBMODULE} submodule is checked out, and moving only its "
            "gitlink would leave the checkout at the old commit; vendor in a "
            f"worktree without it (git submodule deinit {SUBMODULE})"
        )

    for entry in target.iterdir():
        if entry.name in LEDFX_OWNED:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    shutil.copytree(
        bundle,
        target,
        ignore=shutil.ignore_patterns(*LEDFX_OWNED, *NOT_SHIPPED),
        dirs_exist_ok=True,
    )

    url = clone_url(info["repository"])
    run(
        ["git", "config", "-f", ".gitmodules", f"submodule.{SUBMODULE}.url", url],
        repo_root,
    )
    run(
        ["git", "update-index", "--cacheinfo", f"160000,{info['sha']},{SUBMODULE}"],
        repo_root,
    )
    run(["git", "add", "--all", "--", VENDORED, ".gitmodules"], repo_root)
    print(f"Vendored {info['repository']}@{info['sha']} and moved {SUBMODULE} to it")
    return info


def check(repo_root: Path) -> list[str]:
    """Where the vendored UI, BUILD_INFO.json and the submodule disagree."""
    vendored = repo_root / VENDORED
    if not (vendored / BUILD_INFO).is_file():
        absent = f"{VENDORED}/{BUILD_INFO} is missing"
        return [f"{absent}: vendor the UI with tools/update_frontend.py"]
    info = read_build_info(vendored / BUILD_INFO)
    problems: list[str] = []

    # A submodule's index entry reads "160000 <commit> 0\tfrontend".
    entry = run(["git", "ls-files", "--stage", "--", SUBMODULE], repo_root).split()
    if not entry or entry[0] != "160000":
        problems.append(f"the {SUBMODULE} submodule is not in the index")
    elif entry[1] != info["sha"]:
        problems.append(
            f"the {SUBMODULE} submodule is at {entry[1]}, "
            f"{BUILD_INFO} says {info['sha']}"
        )
    url = run(
        ["git", "config", "-f", ".gitmodules", f"submodule.{SUBMODULE}.url"], repo_root
    ).strip()
    if url != clone_url(info["repository"]):
        problems.append(
            f"the {SUBMODULE} submodule points at {url}, "
            f"{BUILD_INFO} says {info['repository']}"
        )

    missing = missing_assets(vendored)
    problems.extend(f"missing {path}" for path in missing)
    if not missing and shown_versions(vendored) != [info["label"]]:
        shown = " and ".join(shown_versions(vendored))
        problems.append(
            f"the UI shows {shown or 'no version that the tools find'}, "
            f"{BUILD_INFO} says {info['label']}"
        )
    if not visualiser_matches(vendored, info):
        problems.append(f"modules/{VISUALISER} does not match {BUILD_INFO}'s sha256")
    return problems


def main(argv: Sequence[str]) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="build the UI at one commit")
    build_command.add_argument("--repository", required=True)
    build_command.add_argument("--ref", required=True)
    build_command.add_argument("--out", required=True, type=Path)
    build_command.add_argument("--label", help="the version the UI shows, X.Y.Z")
    build_command.add_argument(
        "--work", type=Path, default=Path(tempfile.gettempdir()), help="checkout parent"
    )
    vendor_command = commands.add_parser("vendor", help="vendor a build into LedFx")
    vendor_command.add_argument("bundle", type=Path)
    commands.add_parser("check", help="the bundle and the submodule agree")
    args = parser.parse_args(argv)

    if args.command == "build":
        build(args.repository, args.ref, args.out, args.label, args.work)
    elif args.command == "vendor":
        vendor(args.bundle, ROOT)
    else:
        problems = check(ROOT)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
