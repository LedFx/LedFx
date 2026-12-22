"""tools/update_frontend.py builds the UI from an exact commit and vendors it."""

import hashlib
import importlib
import json
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "YeonV/LedFx-Frontend-v2"
FORK = "shauneccles/LedFx-Frontend-v2"
SHA = "3d5c4b24b" + "0" * 31
OLD_SHA = "431f1d866bf3c928391f9206ccfc0d9db73584e6"
VISUALISER = b"visualiser module"


class Tool(NamedTuple):
    module: ModuleType
    commands: list[list[str]]
    real_run: Callable[[Sequence[str], Path], str]


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> Tool:
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    module = importlib.import_module("update_frontend")
    commands: list[list[str]] = []
    real_run = module.run

    def refuse(command: Sequence[str], cwd: Path) -> str:
        commands.append(list(command))
        raise AssertionError(f"unexpected command {command}")

    monkeypatch.setattr(module, "run", refuse)
    monkeypatch.setattr(
        module, "VISUALISER_SHA256", hashlib.sha256(VISUALISER).hexdigest()
    )

    def fetch(url: str) -> bytes:
        return VISUALISER

    monkeypatch.setattr(module, "fetch", fetch)
    return Tool(module, commands, real_run)


def fake_ls_remote(tool: Tool, monkeypatch: pytest.MonkeyPatch, output: str) -> None:
    def ls_remote(command: Sequence[str], cwd: Path) -> str:
        tool.commands.append(list(command))
        assert command[:2] == ["git", "ls-remote"]
        return output

    monkeypatch.setattr(tool.module, "run", ls_remote)


# Which repositories may be built


@pytest.mark.parametrize("repository", [UPSTREAM, FORK])
def test_the_upstream_and_the_owners_fork_are_allowed(
    tool: Tool, repository: str
) -> None:
    tool.module.require_allowed(repository)


@pytest.mark.parametrize(
    "repository",
    ["LedFx/LedFx-Frontend-v2", "someone/LedFx-Frontend-v2", "yeonv/ledfx-frontend-v2"],
)
def test_any_other_repository_is_refused_before_anything_runs(
    tool: Tool, tmp_path: Path, repository: str
) -> None:
    with pytest.raises(SystemExit, match="not an allowed frontend repository"):
        tool.module.build(repository, "main", tmp_path / "out", None, tmp_path)
    assert tool.commands == []


# Resolving a ref to a commit


def test_a_full_sha_is_used_as_given_without_asking_the_remote(tool: Tool) -> None:
    assert tool.module.resolve_ref(UPSTREAM, SHA.upper()) == SHA
    assert tool.commands == []


def test_an_annotated_tag_resolves_to_the_commit_it_points_at(
    tool: Tool, monkeypatch: pytest.MonkeyPatch
) -> None:
    tag_object = "a" * 40
    fake_ls_remote(
        tool,
        monkeypatch,
        f"{tag_object}\trefs/tags/2.2.0-b16\n{SHA}\trefs/tags/2.2.0-b16^{{}}\n",
    )
    assert tool.module.resolve_ref(UPSTREAM, "2.2.0-b16") == SHA


def test_a_lightweight_tag_or_a_branch_resolves_to_its_commit(
    tool: Tool, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ls_remote(tool, monkeypatch, f"{SHA}\trefs/heads/feat/opaque-ids\n")
    assert tool.module.resolve_ref(FORK, "feat/opaque-ids") == SHA
    assert tool.commands[0][2] == f"https://github.com/{FORK}.git"


def test_a_ref_that_is_both_a_tag_and_a_branch_is_refused(
    tool: Tool, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ls_remote(
        tool, monkeypatch, f"{SHA}\trefs/heads/2.2.0\n{'b' * 40}\trefs/tags/2.2.0\n"
    )
    with pytest.raises(SystemExit, match="both a tag and a branch"):
        tool.module.resolve_ref(UPSTREAM, "2.2.0")


def test_a_ref_only_matching_as_a_suffix_is_not_found(
    tool: Tool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ls-remote patterns match the end of a ref name.
    fake_ls_remote(tool, monkeypatch, f"{SHA}\trefs/heads/feature/main\n")
    with pytest.raises(SystemExit, match="no tag or branch 'main'"):
        tool.module.resolve_ref(UPSTREAM, "main")


def test_an_unknown_ref_or_short_sha_names_what_is_accepted(
    tool: Tool, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ls_remote(tool, monkeypatch, "")
    with pytest.raises(SystemExit, match="a full 40-character commit SHA"):
        tool.module.resolve_ref(UPSTREAM, "3d5c4b2")


# The version the UI shows


@pytest.mark.parametrize(
    ("version", "shown"),
    [("2.2.0-b16", "2.2.0"), ("2.2.0", "2.2.0"), ("2.2.0-rc1", "2.2.0-rc1")],
)
def test_buildledfx_shows_the_version_without_its_beta_suffix(
    tool: Tool, version: str, shown: str
) -> None:
    assert tool.module.shown_version(version) == shown


def test_a_label_replaces_only_the_package_version(tool: Tool, tmp_path: Path) -> None:
    package_json = tmp_path / "package.json"
    package_json.write_text(
        json.dumps(
            {"name": "ledfx", "version": "2.2.0-b16", "private": True}, indent=2
        ),
        encoding="utf-8",
    )
    tool.module.set_label(package_json, "3.0.0")
    assert json.loads(package_json.read_text(encoding="utf-8")) == {
        "name": "ledfx",
        "version": "3.0.0",
        "private": True,
    }


@pytest.mark.parametrize("label", ["3.0", "3.0.0-b1", "v3.0.0", "3.0.0 "])
def test_a_label_must_be_a_plain_release_version(
    tool: Tool, tmp_path: Path, label: str
) -> None:
    with pytest.raises(SystemExit, match="X.Y.Z"):
        tool.module.build(UPSTREAM, SHA, tmp_path / "out", label, tmp_path)
    assert tool.commands == []


# The pinned visualiser module


def test_the_visualiser_is_written_only_when_its_digest_matches(
    tool: Tool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    urls: list[str] = []

    def tampered(url: str) -> bytes:
        urls.append(url)
        return b"evil"

    monkeypatch.setattr(tool.module, "fetch", tampered)
    destination = tmp_path / "public" / "modules" / "yz-audio-visualiser.js"
    with pytest.raises(SystemExit, match="sha256"):
        tool.module.fetch_visualiser(destination)
    assert not destination.exists()
    assert urls == [
        (
            "https://github.com/YeonV/audio-visualiser/releases/download/"
            f"{tool.module.VISUALISER_TAG}/yz-audio-visualiser.js"
        )
    ]


# A whole build, with git, node and yarn faked


class FakeToolchain:
    """Answers the build's commands the way git, node and yarn would."""

    def __init__(self, tool: Tool, version: str = "2.2.0-b16") -> None:
        self.tool = tool
        self.version = version
        self.package_version_at_build: str | None = None

    def __call__(self, command: Sequence[str], cwd: Path) -> str:
        self.tool.commands.append(list(command))
        program, *args = command
        if program == "git" and args[0] == "ls-remote":
            tag = args[2]
            return f"{SHA}\t{tag}\n"
        if program == "git" and args[0] == "fetch":
            (cwd / "public" / "modules").mkdir(parents=True)
            (cwd / "package.json").write_text(
                json.dumps({"name": "ledfx", "version": self.version}), encoding="utf-8"
            )
        if program == "git" and args[0] == "rev-parse":
            return SHA + "\n"
        if program == "node":
            return "v24.12.0\n"
        if program == "yarn" and args == ["--version"]:
            return "1.22.22\n"
        if program == "yarn" and args == ["buildledfx"]:
            package = json.loads((cwd / "package.json").read_text(encoding="utf-8"))
            self.package_version_at_build = package["version"]
            write_build(cwd / "build")
            (cwd / "build" / "splash.html").write_text("electron", encoding="utf-8")
            visualiser = cwd / "public" / "modules" / "yz-audio-visualiser.js"
            modules = cwd / "build" / "modules"
            modules.mkdir()
            (modules / visualiser.name).write_bytes(visualiser.read_bytes())
        return ""


def write_build(directory: Path, main: str = "main.abc123.js") -> None:
    (directory / "static" / "js").mkdir(parents=True)
    (directory / "static" / "js" / main).write_text(
        'e.exports={rE:"2.2.0"}', encoding="utf-8"
    )
    (directory / "fonts.css").write_text("@font-face {}", encoding="utf-8")
    (directory / "index.html").write_text(
        '<link rel="stylesheet" href="/fonts.css">'
        f'<script defer="defer" src="/static/js/{main}"></script>',
        encoding="utf-8",
    )
    (directory / "asset-manifest.json").write_text(
        json.dumps({"files": {"main.js": f"/static/js/{main}"}}), encoding="utf-8"
    )
    (directory / "__init__.py").write_text('"""upstream copy"""\n', encoding="utf-8")
    (directory / "frontend_config.json").write_text(
        json.dumps(
            {"updateUrl": "https://api.github.com/repos/LedFx/LedFx/releases/latest"}
        ),
        encoding="utf-8",
    )


@pytest.fixture
def toolchain(tool: Tool, monkeypatch: pytest.MonkeyPatch) -> FakeToolchain:
    fake = FakeToolchain(tool)
    monkeypatch.setattr(tool.module, "run", fake)
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    return fake


def commands_starting(tool: Tool, *prefix: str) -> list[list[str]]:
    return [c for c in tool.commands if c[: len(prefix)] == list(prefix)]


def test_a_build_installs_the_locked_dependencies_without_their_scripts(
    tool: Tool, toolchain: FakeToolchain, tmp_path: Path
) -> None:
    tool.module.build(UPSTREAM, SHA, tmp_path / "out", None, tmp_path / "work")
    assert commands_starting(tool, "git", "fetch") == [
        [
            "git",
            "fetch",
            "--depth=1",
            "--no-tags",
            f"https://github.com/{UPSTREAM}.git",
            SHA,
        ]
    ]
    assert commands_starting(tool, "yarn", "install") == [
        ["yarn", "install", "--frozen-lockfile", "--ignore-scripts"]
    ]
    # Outside CI, patch-package exits 0 when a patch does not apply.
    assert commands_starting(tool, "yarn", "patch-package") == [
        ["yarn", "patch-package", "--error-on-fail"]
    ]
    programs = [" ".join(c[:2]) for c in tool.commands if c[0] == "yarn"]
    assert programs.index("yarn install") < programs.index("yarn patch-package")
    assert programs.index("yarn patch-package") < programs.index("yarn buildledfx")


def test_a_build_records_where_it_came_from(
    tool: Tool, toolchain: FakeToolchain, tmp_path: Path
) -> None:
    info = tool.module.build(UPSTREAM, "2.2.0-b16", tmp_path / "out", None, tmp_path)
    assert info == {
        "repository": UPSTREAM,
        "ref": "2.2.0-b16",
        "sha": SHA,
        "package_version": "2.2.0-b16",
        "label": "2.2.0",
        "node_version": "v24.12.0",
        "yarn_version": "1.22.22",
        "visualiser_tag": tool.module.VISUALISER_TAG,
        "visualiser_sha256": hashlib.sha256(VISUALISER).hexdigest(),
        "built_by": "local",
    }
    written = json.loads((tmp_path / "out" / "BUILD_INFO.json").read_text())
    assert written == info


def test_a_build_in_actions_names_its_run(
    tool: Tool,
    toolchain: FakeToolchain,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "LedFx/LedFx")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    info = tool.module.build(UPSTREAM, SHA, tmp_path / "out", None, tmp_path)
    assert info["built_by"] == "https://github.com/LedFx/LedFx/actions/runs/123"


def test_a_label_is_what_the_build_sees_and_records(
    tool: Tool, toolchain: FakeToolchain, tmp_path: Path
) -> None:
    info = tool.module.build(UPSTREAM, SHA, tmp_path / "out", "3.0.0", tmp_path)
    assert toolchain.package_version_at_build == "3.0.0"
    assert info["package_version"] == "2.2.0-b16"
    assert info["label"] == "3.0.0"


def test_a_build_ships_the_pinned_visualiser_and_no_electron_files(
    tool: Tool, toolchain: FakeToolchain, tmp_path: Path
) -> None:
    tool.module.build(UPSTREAM, SHA, tmp_path / "out", None, tmp_path)
    out = tmp_path / "out"
    assert (out / "modules" / "yz-audio-visualiser.js").read_bytes() == VISUALISER
    assert not (out / "splash.html").exists()
    assert (out / "static" / "js" / "main.abc123.js").exists()


def test_a_checkout_that_is_not_the_resolved_commit_is_refused(
    tool: Tool, toolchain: FakeToolchain, tmp_path: Path
) -> None:
    other = "c" * 40
    with pytest.raises(SystemExit, match=f"checked out {SHA}, expected {other}"):
        tool.module.build(UPSTREAM, other, tmp_path / "out", None, tmp_path)
    assert not (tmp_path / "out").exists()


# Vendoring a build into LedFx, and moving the submodule with it


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def ledfx(tmp_path: Path) -> Path:
    """A LedFx checkout in miniature: the vendored UI and the submodule."""
    repo = tmp_path / "ledfx"
    vendored = repo / "ledfx_frontend"
    write_build(vendored, main="main.old.js")
    (vendored / "__init__.py").write_text('"""ledfx_frontend"""\n', encoding="utf-8")
    (vendored / "service-worker.js").write_text("old", encoding="utf-8")
    (repo / "frontend").mkdir()  # an uninitialised submodule, as in a clone
    git(repo, "init", "--quiet")
    (repo / ".gitmodules").write_text(
        '[submodule "frontend"]\n\tpath = frontend\n'
        f"\turl = https://github.com/{UPSTREAM}.git\n",
        encoding="utf-8",
    )
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{OLD_SHA},frontend")
    git(repo, "add", "-A")
    return repo


def build_dir(
    tool: Tool, tmp_path: Path, repository: str = UPSTREAM, sha: str = SHA
) -> Path:
    directory = tmp_path / "build"
    write_build(directory)
    (directory / "modules").mkdir()
    (directory / "modules" / "yz-audio-visualiser.js").write_bytes(VISUALISER)
    info = {
        "repository": repository,
        "ref": "main",
        "sha": sha,
        "package_version": "2.2.0-b16",
        "label": "2.2.0",
        "node_version": "v24.12.0",
        "yarn_version": "1.22.22",
        "visualiser_tag": tool.module.VISUALISER_TAG,
        "visualiser_sha256": hashlib.sha256(VISUALISER).hexdigest(),
        "built_by": "local",
    }
    (directory / "BUILD_INFO.json").write_text(json.dumps(info), encoding="utf-8")
    return directory


@pytest.fixture
def real_git(tool: Tool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool.module, "run", tool.real_run)


def listing(directory: Path) -> set[str]:
    return {
        p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()
    }


def test_vendoring_replaces_the_bundle_but_keeps_ledfxs_package_file(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    vendored = ledfx / "ledfx_frontend"
    assert listing(vendored) == {
        "__init__.py",
        "asset-manifest.json",
        "BUILD_INFO.json",
        "fonts.css",
        "frontend_config.json",
        "index.html",
        "modules/yz-audio-visualiser.js",
        "static/js/main.abc123.js",
    }
    assert (vendored / "__init__.py").read_text() == '"""ledfx_frontend"""\n'


def test_vendoring_moves_the_submodule_to_the_built_commit(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path, repository=FORK), ledfx)
    assert git(ledfx, "ls-files", "--stage", "--", "frontend").split()[:2] == [
        "160000",
        SHA,
    ]
    url = git(ledfx, "config", "-f", ".gitmodules", "submodule.frontend.url").strip()
    assert url == f"https://github.com/{FORK}.git"
    assert tool.module.check(ledfx) == []


def test_vendoring_stages_the_whole_change(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path, repository=FORK), ledfx)
    status = git(ledfx, "status", "--porcelain", "--untracked-files=all").splitlines()
    assert status
    # Index column set, worktree column clean: nothing left unstaged or untracked.
    assert [line for line in status if line[1] != " "] == []


Change = Callable[[Path], None]


def missing_main(directory: Path) -> None:
    (directory / "static" / "js" / "main.abc123.js").unlink()


def off_list(directory: Path) -> None:
    info_path = directory / "BUILD_INFO.json"
    info = json.loads(info_path.read_text())
    info["repository"] = "someone/LedFx-Frontend-v2"
    info_path.write_text(json.dumps(info))


def short_sha(directory: Path) -> None:
    info_path = directory / "BUILD_INFO.json"
    info = json.loads(info_path.read_text())
    info["sha"] = "3d5c4b2"
    info_path.write_text(json.dumps(info))


def a_symlink(directory: Path) -> None:
    # A link out of the bundle would copy what it points at into the PR.
    (directory / "static" / "js" / "environ").symlink_to("/proc/self/environ")


def missing_stylesheet(directory: Path) -> None:
    (directory / "fonts.css").unlink()


def another_visualiser(directory: Path) -> None:
    (directory / "modules" / "yz-audio-visualiser.js").write_bytes(b"edited")


def newline_in_version(directory: Path) -> None:
    # A fork controls package.json; a newline would add a line to
    # GITHUB_OUTPUT when the workflow passes the version on.
    info_path = directory / "BUILD_INFO.json"
    info = json.loads(info_path.read_text())
    info["package_version"] = "2.2.0\nrepository=YeonV/LedFx-Frontend-v2"
    info_path.write_text(json.dumps(info))


def no_build_info(directory: Path) -> None:
    (directory / "BUILD_INFO.json").unlink()


@pytest.mark.parametrize(
    ("spoil", "message"),
    [
        (missing_main, "static/js/main.abc123.js"),
        (off_list, "not an allowed frontend repository"),
        (short_sha, "not a full commit SHA"),
        (no_build_info, "BUILD_INFO.json"),
        (a_symlink, "static/js/environ is not a regular file"),
        (missing_stylesheet, "fonts.css"),
        (newline_in_version, "'package_version' has a control character"),
        (another_visualiser, "modules/yz-audio-visualiser.js does not match"),
    ],
)
def test_a_bad_build_leaves_ledfx_untouched(
    tool: Tool,
    real_git: None,
    ledfx: Path,
    tmp_path: Path,
    spoil: Change,
    message: str,
) -> None:
    directory = build_dir(tool, tmp_path)
    spoil(directory)
    before = {
        p: (ledfx / "ledfx_frontend" / p).read_bytes()
        for p in listing(ledfx / "ledfx_frontend")
    }
    index_before = git(ledfx, "ls-files", "--stage")
    with pytest.raises(SystemExit, match=message):
        tool.module.vendor(directory, ledfx)
    after = {
        p: (ledfx / "ledfx_frontend" / p).read_bytes()
        for p in listing(ledfx / "ledfx_frontend")
    }
    assert after == before
    assert git(ledfx, "ls-files", "--stage") == index_before


def test_vendoring_the_vendored_directory_itself_is_refused(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    vendored = ledfx / "ledfx_frontend"
    before = listing(vendored)
    with pytest.raises(SystemExit, match="overlap"):
        tool.module.vendor(vendored, ledfx)
    assert listing(vendored) == before


def test_vendoring_refuses_a_checked_out_submodule(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    # Moving only the gitlink would leave the checkout at the old commit.
    git(ledfx / "frontend", "init", "--quiet")
    index_before = git(ledfx, "ls-files", "--stage")
    with pytest.raises(SystemExit, match="frontend submodule is checked out"):
        tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    assert git(ledfx, "ls-files", "--stage") == index_before
    assert (ledfx / "ledfx_frontend" / "static" / "js" / "main.old.js").exists()


# Checking that the bundle, BUILD_INFO.json and the submodule agree


def test_check_names_a_submodule_left_behind(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    git(ledfx, "update-index", "--cacheinfo", f"160000,{OLD_SHA},frontend")
    assert tool.module.check(ledfx) == [
        f"the frontend submodule is at {OLD_SHA}, BUILD_INFO.json says {SHA}"
    ]


def test_check_names_a_submodule_url_left_behind(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path, repository=FORK), ledfx)
    git(
        ledfx,
        "config",
        "-f",
        ".gitmodules",
        "submodule.frontend.url",
        f"https://github.com/{UPSTREAM}.git",
    )
    assert tool.module.check(ledfx) == [
        (
            f"the frontend submodule points at https://github.com/{UPSTREAM}.git, "
            f"BUILD_INFO.json says {FORK}"
        )
    ]


def test_check_names_a_changed_visualiser_and_a_missing_asset(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    vendored = ledfx / "ledfx_frontend"
    (vendored / "modules" / "yz-audio-visualiser.js").write_bytes(b"other")
    (vendored / "static" / "js" / "main.abc123.js").unlink()
    assert tool.module.check(ledfx) == [
        "missing static/js/main.abc123.js",
        "modules/yz-audio-visualiser.js does not match BUILD_INFO.json's sha256",
    ]


def test_check_names_a_label_that_the_ui_does_not_show(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    main = ledfx / "ledfx_frontend" / "static" / "js" / "main.abc123.js"
    main.write_text('e.exports={rE:"2.2.1"}', encoding="utf-8")
    assert tool.module.check(ledfx) == [
        "the UI shows 2.2.1, BUILD_INFO.json says 2.2.0"
    ]
    main.write_text('e.exports={xY:"2.2.0"}', encoding="utf-8")
    assert tool.module.check(ledfx) == [
        "the UI shows no version that the tools find, BUILD_INFO.json says 2.2.0"
    ]


def test_check_reads_the_version_of_the_script_that_the_browser_loads(
    tool: Tool, real_git: None, ledfx: Path, tmp_path: Path
) -> None:
    """Not that of another file which the manifest names."""
    tool.module.vendor(build_dir(tool, tmp_path), ledfx)
    vendored = ledfx / "ledfx_frontend"
    other = vendored / "static" / "js" / "main.def456.js"
    other.write_text('e.exports={rE:"2.2.0"}', encoding="utf-8")
    (vendored / "asset-manifest.json").write_text(
        json.dumps({"files": {"main.js": "/static/js/main.def456.js"}}),
        encoding="utf-8",
    )
    loaded = vendored / "static" / "js" / "main.abc123.js"
    loaded.write_text('e.exports={rE:"2.2.1"}', encoding="utf-8")
    assert tool.module.check(ledfx) == [
        "the UI shows 2.2.1, BUILD_INFO.json says 2.2.0"
    ]


def test_check_requires_build_info(tool: Tool, real_git: None, ledfx: Path) -> None:
    assert tool.module.check(ledfx) == [
        (
            "ledfx_frontend/BUILD_INFO.json is missing: vendor the UI with "
            "tools/update_frontend.py"
        )
    ]
