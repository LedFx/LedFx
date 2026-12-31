"""tools/security_fixes.py raises packages with a published fix, and nothing else."""

import importlib
import json
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import Message
from io import BytesIO
from pathlib import Path
from types import ModuleType
from urllib.error import HTTPError
from urllib.request import Request

import pytest
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.github.com"
NOW = datetime.now(UTC)
YOUNG = NOW - timedelta(days=5)


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """The script, on a small project with urllib3 2.8.0 and requests 2.34.2."""
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    module = importlib.import_module("security_fixes")
    module.registry.cache_clear()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    for folder in ("ui", "testbed"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "package-lock.json").write_text('{"packages": {}}')
    (tmp_path / "pyproject.toml").write_text(
        "[tool.uv]\n# About the entries.\n"
        'exclude-newer-package = { ours = false, old = "2026-01-01T00:00:00Z" }\n'
        'link-mode = "copy"\n'
    )
    write_lock(tmp_path, urllib3="2.8.0", requests="2.34.2", empty="0.0.0")
    return module


def write_lock(root: Path, **packages: str) -> None:
    (root / "uv.lock").write_text(
        "".join(
            f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
            for name, version in packages.items()
        )
    )


def answers(
    reviewed: bool = False, database: bool = False, name: str = "Urllib3"
) -> Callable[[str], bytes]:
    """The network: urllib3 2.8.1 is out, and its project published an advisory."""
    advisory = {
        "ghsa_id": "GHSA-1",
        "html_url": "https://github.com/urllib3/urllib3/security/advisories/GHSA-1",
        "severity": "high",
        "withdrawn_at": None,
        "vulnerabilities": [
            {
                "package": {"ecosystem": "pip", "name": name},
                "vulnerable_version_range": "< 2.8.1",
                "patched_versions": "2.8.1",
            }
        ],
    }

    def fetch(url: str) -> bytes:
        if url.startswith("https://pypi.org/pypi/"):
            uploaded = {"upload_time_iso_8601": YOUNG.isoformat(), "yanked": False}
            project = {"Source": f"https://github.com/{url.split('/')[4]}/urllib3"}
            releases = {"2.8.0": [uploaded], "2.8.1": [uploaded], "2.9.0b1": [uploaded]}
            info = {"project_urls": project, "home_page": None}
            return json.dumps({"info": info, "releases": releases}).encode()
        if url == f"{API}/advisories?ghsa_id=GHSA-1":
            return json.dumps([advisory] if reviewed else []).encode()
        assert "/advisories/" not in url  # the workflow's token may not read these
        own = "/repos/urllib3/urllib3/security-advisories" in url
        in_database = database and url.startswith(f"{API}/advisories?")
        if in_database:
            advisory["html_url"] = "https://github.com/advisories/GHSA-1"
        return json.dumps([advisory] if own or in_database else []).encode()

    return fetch


@pytest.mark.parametrize(
    ("affected", "patched", "version", "fix"),
    [
        pytest.param("< 2.8.1", "2.8.1", "2.8.0", "2.8.1", id="affected"),
        pytest.param("< 2.8.1", "2.8.1", "2.8.1", None, id="has the fix"),
        pytest.param(">= 2.5", "41.0.4", "48.0.1", None, id="range without an end"),
        pytest.param(">= 4.5.0, <= 4.16.0", "", "4.16.0", None, id="no fix yet"),
        pytest.param(">= 4.2.1, < 4.4.2", "4.4.2", "4.1.0", None, id="too old for it"),
        pytest.param(
            "<5.1.8 || >=6 <6.2.1", "5.1.8, 6.2.1", "6.0.0", "6.2.1", id="branch"
        ),
        pytest.param(
            "<5.1.8 || >=6 <6.2.1", "5.1.8, 6.2.1", "5.1.9", None, id="between"
        ),
        pytest.param("all before the fix", "v1.2.0", "1.1.0", "1.2.0", id="only words"),
        pytest.param("= 1.1.0", "1.2.0", "1.1.0", "1.2.0", id="one version"),
    ],
)
def test_fixed_in(
    tool: ModuleType, affected: str, patched: str, version: str, fix: str | None
) -> None:
    found = tool.fixed_in(affected, patched, Version(version))

    assert found == (Version(fix) if fix else None)


@pytest.mark.parametrize(
    ("reviewed", "database", "found"),
    [
        pytest.param(False, False, ["urllib3"], id="only the project has it"),
        pytest.param(True, True, ["urllib3"], id="GitHub's database has it"),
        pytest.param(True, False, [], id="GitHub says this version is fine"),
    ],
)
def test_advisories_of_the_project_and_the_database(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    reviewed: bool,
    database: bool,
    found: list[str],
) -> None:
    monkeypatch.setattr(tool, "fetch", answers(reviewed, database))

    fixes = tool.find_fixes(tool.locked())

    assert [package.name for package in fixes] == found
    assert [release.version for release, _ in fixes.values()] == [
        Version("2.8.1") for _ in found
    ]


def refuse(tool: ModuleType, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    def urlopen(request: Request, timeout: float) -> None:
        answer = BytesIO(body.encode())
        raise HTTPError(request.full_url, 403, "Forbidden", Message(), answer)

    monkeypatch.setattr(tool, "urlopen", urlopen)
    monkeypatch.setattr(tool, "REFUSED", [])


def test_a_project_that_refuses_is_noted(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse(tool, monkeypatch, "the organization has an IP allow list enabled")
    url = f"{API}/repos/a/b/security-advisories?per_page=100"

    assert json.loads(tool.fetch(url)) == {}
    assert tool.REFUSED == [url]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        pytest.param(
            "repos/a/b/security-advisories", "API rate limit exceeded", id="limit"
        ),
        pytest.param(
            "repos/a/b/security-advisories",
            "Resource not accessible by integration",
            id="token",
        ),
        pytest.param(
            "advisories?affects=a@1", "Resource not accessible", id="database"
        ),
    ],
)
def test_another_refusal_ends_the_run_with_url_and_body(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, path: str, body: str
) -> None:
    refuse(tool, monkeypatch, body)

    with pytest.raises(RuntimeError) as error:
        tool.fetch(f"{API}/{path}")

    for part in (f"{API}/{path}", "403", body):
        assert part in str(error.value)


def test_a_python_name_is_found_however_it_is_written(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    write_lock(tmp_path, **{"python-dotenv": "2.8.0"})
    monkeypatch.setattr(tool, "fetch", answers(database=True, name="Python_DotEnv"))

    assert [package.name for package in tool.find_fixes(tool.locked())] == [
        "python-dotenv"
    ]


def test_a_withdrawn_release_is_no_fix(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {
        "2.8.1": [{"upload_time_iso_8601": YOUNG.isoformat(), "yanked": True}],
        "2.8.2": [{"upload_time_iso_8601": YOUNG.isoformat(), "yanked": False}],
    }
    page = json.dumps({"info": {"project_urls": None}, "releases": files}).encode()

    def fetch(url: str) -> bytes:
        return page

    monkeypatch.setattr(tool, "fetch", fetch)

    _, releases = tool.registry("pip", "urllib3")

    assert [release.version for release in releases] == [Version("2.8.2")]


def test_a_package_that_never_waits_gets_no_date(
    tool: ModuleType, tmp_path: Path
) -> None:
    tool.set_entries({"ours": YOUNG.isoformat()})

    assert "{ ours = false }" in (tmp_path / "pyproject.toml").read_text()


def printed_lists(capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    """What is raised and what isn't. Each list has a bold line above it."""
    _, raised, left = re.split(r"(?m)^\*\*.*$", capsys.readouterr().out)
    return raised, left


def test_a_young_fix_gets_a_dated_entry_and_old_entries_go(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def uv(command: list[str], folder: Path) -> None:
        if "--upgrade-package=urllib3" in command:
            write_lock(tmp_path, urllib3="2.8.1", requests="2.34.2", empty="0.0.0")

    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setattr(tool, "fetch", answers())
    monkeypatch.setattr(tool, "run", uv)

    tool.main()

    until = (YOUNG + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:00Z")
    assert (tmp_path / "pyproject.toml").read_text() == (
        "[tool.uv]\n# About the entries.\n"
        f'exclude-newer-package = {{ ours = false, urllib3 = "{until}" }}\n'
        'link-mode = "copy"\n'
    )
    raised, left = printed_lists(capsys)
    for part in ("urllib3", "2.8.0", "uv.lock", "2.8.1", "[GHSA-1]"):
        assert part in raised
    assert "urllib3" not in left


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(
            {"urllib3": "2.8.1", "requests": "2.31.0", "empty": "0.0.0"},
            id="lowers another",
        ),
        pytest.param(
            {"urllib3": "2.8.0.1", "requests": "2.34.2", "empty": "0.0.0"},
            id="stops short",
        ),
        pytest.param({"urllib3": "2.8.1", "empty": "0.0.0"}, id="drops another"),
        pytest.param({"urllib3": "2.8.1", "requests": "2.34.2"}, id="drops version 0"),
        pytest.param(
            {"urllib3": "2.8.0", "requests": "2.34.2", "empty": "0.0.0"},
            id="changes nothing",
        ),
        pytest.param(None, id="uv fails"),
    ],
)
def test_what_it_cannot_raise_it_leaves_and_lists(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    result: dict[str, str] | None,
) -> None:
    def uv(command: list[str], folder: Path) -> None:
        if "--upgrade-package=urllib3" in command:
            if result is None:
                raise subprocess.CalledProcessError(1, command)
            write_lock(tmp_path, **result)

    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setattr(tool, "fetch", answers())
    monkeypatch.setattr(tool, "run", uv)
    lock = (tmp_path / "uv.lock").read_bytes()

    tool.main()

    assert (tmp_path / "uv.lock").read_bytes() == lock
    assert "urllib3" not in (tmp_path / "pyproject.toml").read_text()
    raised, left = printed_lists(capsys)
    assert "urllib3" not in raised
    assert "urllib3" in left and "2.8.0" in left
