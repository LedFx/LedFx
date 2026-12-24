"""Raise locked packages to releases with a published security fix.

For security-fixes.yml. Renovate can't do it for uv.lock: exclude-newer holds a fix
back for 14 days there too, and GitHub's database often has an advisory only weeks
after the project published it, so this asks the projects as well.
"""

import json
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import cache
from operator import eq, ge, gt, le, lt
from pathlib import Path
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[1]
WAIT = timedelta(days=14)  # exclude-newer in pyproject.toml
FILES = ("uv.lock", "pyproject.toml", "package-lock.json", "package.json")
NPM_FLAGS = ("--package-lock-only", "--ignore-scripts", "--no-audit")
API = "https://api.github.com"
API_HEADERS: dict[str, str] = {}
REFUSED: list[str] = []
COMPARE = {"<": lt, "<=": le, ">": gt, ">=": ge, "=": eq}


class Package(NamedTuple):
    lock: str
    ecosystem: str  # "pip" or "npm", as in GitHub's advisories
    name: str
    version: Version


class Release(NamedTuple):
    version: Version
    uploaded: datetime


def versions(texts: Iterable[str]) -> Iterator[Version]:
    for text in texts:
        try:
            yield Version(text.rstrip(".-"))
        except InvalidVersion:
            continue


def locked() -> set[Package]:
    pins = [
        ("uv.lock", "pip", package["name"], package["version"])
        for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]
        if "registry" in package["source"]
    ]
    for lock in ("ui/package-lock.json", "testbed/package-lock.json"):
        for path, package in json.loads((ROOT / lock).read_text())["packages"].items():
            if "node_modules/" in path and "version" in package:
                name = path.rpartition("node_modules/")[2]
                pins.append((lock, "npm", name, package["version"]))
    return {Package(*rest, v) for *rest, pin in pins for v in versions([pin])}


def fetch(url: str) -> bytes:
    headers = API_HEADERS if url.startswith(API) else {}
    try:
        with urlopen(Request(url, headers=headers), timeout=60) as response:
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            return b"{}"
        answer = f"{url}: {error.code} {error.read().decode()}"
        # A project may refuse, as one that lets in only its own addresses does. What is
        # about our token or its limit would hit every project, and ends the run.
        ours = "rate limit" in answer or "by integration" in answer
        if error.code == 403 and "/repos/" in url and not ours:
            print(answer, file=sys.stderr)
            REFUSED.append(url)
            return b"{}"
        raise RuntimeError(answer) from error


@cache
def registry(ecosystem: str, name: str) -> tuple[str | None, list[Release]]:
    """The GitHub repository that a package names most, and its releases by version."""
    if ecosystem == "pip":
        page = json.loads(fetch(f"https://pypi.org/pypi/{name}/json"))
        links = page["info"]["project_urls"]
        files = {
            p: f[0] for p, f in page["releases"].items() if f and not f[0]["yanked"]
        }
        times = {pin: file["upload_time_iso_8601"] for pin, file in files.items()}
    else:
        page = json.loads(fetch(f"https://registry.npmjs.org/{quote(name, safe='@')}"))
        links = [page.get("repository")]
        times = {pin: page["time"][pin] for pin in page["versions"]}
    pattern = r"github\.com[/:](?!sponsors/|orgs/)([\w.-]+/[\w.-]+?)(?:\.git)?[\"/#?]"
    repositories = Counter(re.findall(pattern, json.dumps(links))).most_common(1)
    releases = [
        Release(version, datetime.fromisoformat(time))
        for pin, time in times.items()
        for version in versions([pin])
        if not version.is_prerelease
    ]
    return (repositories[0][0] if repositories else None), sorted(releases)


def fixed_in(affected: str, patched: str, version: Version) -> Version | None:
    """The next version with the fix. None: there is none, or this one isn't affected."""
    fixed = set(versions(re.findall(r"\d[\w.-]*", patched)))
    later = [fix for fix in fixed if fix > version]
    in_range = any(
        # Projects write these by hand. What can't be read is no limit.
        all(
            COMPARE[sign](version, limit)
            for sign, pin in re.findall(r"([<>]=?|=)\s*v?([\w.+-]+)", part)
            for limit in versions([pin])
        )
        for part in affected.split("||")
    )
    return min(later) if later and in_range and version not in fixed else None


def find_fixes(packages: set[Package]) -> dict[Package, tuple[Release, list[str]]]:
    """For each affected package the first release with all the fixes that are out."""
    pins = sorted({f"{p.name}@{p.version}" for p in packages})
    some = [quote(",".join(pins[at : at + 50])) for at in range(0, len(pins), 50)]
    urls = [f"{API}/advisories?per_page=100&affects={part}" for part in some]
    with ThreadPoolExecutor(16) as pool:
        repositories = {r for r, _ in pool.map(lambda p: registry(*p[1:3]), packages)}
        for name in repositories - {None}:
            urls.append(f"{API}/repos/{name}/security-advisories?per_page=100")
        entries = [
            entry for page in pool.map(fetch, urls) for entry in json.loads(page)
        ]

    known: defaultdict[tuple[str, str], list[tuple[str, ...]]] = defaultdict(list)
    for entry in entries:
        link = f"[{entry['ghsa_id']}]({entry['html_url']}) ({entry['severity']})"
        for each in entry["vulnerabilities"] or []:
            if (package := each["package"]) and not entry["withdrawn_at"]:
                ecosystem, name = package["ecosystem"], package["name"] or ""
                if ecosystem == "pip":
                    name = re.sub(r"[-_.]+", "-", name).lower()
                fixed = each.get("patched_versions") or each.get(
                    "first_patched_version"
                )
                texts = each["vulnerable_version_range"] or "", fixed or ""
                known[ecosystem, name].append((entry["ghsa_id"], link, *texts))
    fixes: dict[Package, tuple[Release, list[str]]] = {}
    for package in sorted(packages):
        found: dict[str, Release] = {}
        for ghsa, link, affected, patched in known[package[1:3]]:
            fix = fixed_in(affected, patched, package.version)
            out = [r for r in registry(*package[1:3])[1] if fix and r.version >= fix]
            # Once GitHub has reviewed an advisory, its versions count, not the project's.
            if out and "/security/advisories/" in link:
                # By list: the workflow's token may not ask for a single one.
                reviewed = json.loads(fetch(f"{API}/advisories?ghsa_id={ghsa}"))
                out = [] if reviewed else out
            if out:
                found[link] = out[0]
        if found:
            fixes[package] = (max(found.values()), sorted(found))
    return fixes


def set_entries(added: dict[str, str]) -> None:
    """Put dated entries in exclude-newer-package, and take out those that aged."""
    path = ROOT / "pyproject.toml"
    text = path.read_text()
    entries = tomllib.loads(text)["tool"]["uv"]["exclude-newer-package"]
    entries |= {n: date for n, date in added.items() if entries.get(n) is not False}
    oldest = datetime.now(UTC) - WAIT
    kept = ", ".join(
        f"{name} = {json.dumps(date)}"
        for name, date in entries.items()
        if date is False or datetime.fromisoformat(date) > oldest
    )
    line = f"exclude-newer-package = {{ {kept} }}"
    path.write_text(re.sub(r"(?m)^exclude-newer-package = .*$", line, text))


def run(command: list[str], folder: Path) -> None:
    subprocess.run(command, cwd=folder, check=True, stdout=sys.stderr)


def update_lock(package: Package, release: Release, folder: Path) -> None:
    """Nothing this young may run code here: uv builds none of it, npm runs no scripts."""
    until = (release.uploaded + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:00Z")
    name = package.name
    if package.ecosystem == "pip":
        set_entries({name: until})
        flags = [f"--upgrade-package={name}", f"--no-build-package={name}"]
        run(["uv", "lock", *flags], folder)
    else:
        direct = f'"{name}":' in (folder / "package.json").read_text()
        what = ["install", f"{name}@{release.version}"] if direct else ["update", name]
        run(["npm", *what, f"--before={until}", *NPM_FLAGS], folder)


def raise_package(package: Package, release: Release) -> None:
    """Lock the fix, or leave all as it was if that lowers or drops another package."""
    folder = (ROOT / package.lock).parent
    saved = {p: p.read_bytes() for name in FILES if (p := folder / name).exists()}
    old = locked()
    try:
        update_lock(package, release, folder)
        new = locked()
        highest = {p[:3]: p.version for p in sorted(new)}
        kept = all(highest.get(p[:3], Version("0.dev0")) >= p.version for p in old)
        moved = [p.version for p in new - old if p[:3] == package[:3]]
        if kept and package not in new and all(v >= release.version for v in moved):
            return
    except subprocess.CalledProcessError as error:
        print(error, file=sys.stderr)
    for path, content in saved.items():
        path.write_bytes(content)


def main() -> None:
    API_HEADERS["Authorization"] = f"Bearer {os.environ.pop('GH_TOKEN')}"
    set_entries({})
    run(["uv", "lock"], ROOT)
    fixes = find_fixes(locked())
    for package, (release, _) in fixes.items():
        raise_package(package, release)
    after = locked()
    for title, left in (("Raised", False), ("Not raised: these need a person", True)):
        print(f"**{title}**\n")
        for package, (release, links) in fixes.items():
            if (package in after) is left:
                what = f"`{package.name}` {package.version} in `{package.lock}`"
                print(f"- {what}, fixed in {release.version}: {', '.join(links)}")
        print()
    for url in REFUSED:
        print(f"Refused to show its own advisories: {url}\n")


if __name__ == "__main__":
    main()
