"""A release tag was merged, or it is a candidate that changes the version alone."""

import subprocess
import sys
from pathlib import Path

import pytest

from ledfx.consts import PROJECT_VERSION

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "release_commit.py"
FILES = {
    "ledfx/consts.py": 'import x\n\nPROJECT_VERSION = "{}"  # x-release-please-version\n',
    "pyproject.toml": '[project]\nname = "LedFx"\nversion = "{}"\n[tool.uv]\nx = 1\n',
    "uv.lock": '[[package]]\nname = "other"\nversion = "2.2.0"\n\n'
    '[[package]]\nname = "ledfx"\nversion = "{}"\nsource = 1\n',
}


class Repository:
    """A clone as the job has it: what isn't pushed isn't there."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()
        self.git("init", "-q", "-b", "main")
        self.version("2.2.0")
        self.commit("start")
        self.push("main")

    def git(self, *arguments: str) -> None:
        who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        # Not the hooks of whoever runs the tests
        subprocess.run(
            ["git", *who, "-c", "core.hooksPath=/dev/null", *arguments],
            cwd=self.folder,
            check=True,
            capture_output=True,
        )

    def write(self, path: str, content: str) -> None:
        (self.folder / path).parent.mkdir(exist_ok=True)
        (self.folder / path).write_text(content, encoding="utf-8", newline="\n")

    def version(self, version: str) -> None:
        for path, content in FILES.items():
            self.write(path, content.replace("{}", version))

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def push(self, branch: str) -> None:
        self.git("update-ref", f"refs/remotes/origin/{branch}", "HEAD")

    def check(self, tag: str) -> str:
        """What the script has against the tag here, or nothing."""
        self.git("tag", tag)
        done = subprocess.run(
            [sys.executable, SCRIPT, tag],
            cwd=self.folder,
            capture_output=True,
            text=True,
            check=False,
        )
        assert (done.returncode != 0) is bool(done.stderr)
        assert "Traceback" not in done.stderr
        return done.stderr


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "clone")


@pytest.fixture
def candidate(repository: Repository) -> Repository:
    """Beside main, which has moved on since."""
    repository.write("later", "")
    repository.commit("later")
    repository.push("main")
    repository.git("switch", "-q", "-c", "candidate", "HEAD~1")
    repository.version("3.0.0rc1")
    return repository


@pytest.mark.parametrize("branch", ["main", "release/2.2"])
def test_a_merged_commit_is_released(repository: Repository, branch: str) -> None:
    repository.version("2.2.1")
    repository.commit("release")
    repository.push(branch)
    repository.write("later", "")
    repository.commit("later")
    repository.push(branch)
    repository.git("switch", "-q", "--detach", "HEAD~1")
    assert repository.check("v2.2.1") == ""


def test_a_candidate_changes_the_version_alone(candidate: Repository) -> None:
    candidate.commit("candidate")
    assert candidate.check("v3.0.0rc1") == ""


def test_the_branch_may_have_the_version_that_comes_next(
    repository: Repository,
) -> None:
    repository.version("3.0.0-dev0")
    repository.write("uv.lock", FILES["uv.lock"].replace("{}", "3.0.0.dev0"))
    repository.commit("go on")
    repository.push("release/3.0")
    repository.version("3.0.0rc2")
    repository.commit("candidate")
    assert repository.check("v3.0.0rc2") == ""


@pytest.mark.parametrize("tag", ["v3.0.0", "v3.0.0-rc.1", "v3.0.0b1", "v3.0.0rc1x"])
def test_no_other_tag_may_be_beside_main(candidate: Repository, tag: str) -> None:
    candidate.version(tag[1:])
    candidate.commit("release")
    assert "neither on main nor on a maintenance branch" in candidate.check(tag)


def test_a_candidate_with_another_file_is_refused(candidate: Repository) -> None:
    candidate.write(".github/x.yml", "")
    candidate.commit("candidate")
    assert "may change only" in candidate.check("v3.0.0rc1")


@pytest.mark.parametrize("path", FILES)
def test_a_candidate_with_another_change_is_refused(
    candidate: Repository, path: str
) -> None:
    before = (candidate.folder / path).read_text()
    candidate.write(path, before + "more = 1\n")
    candidate.commit("candidate")
    assert f"changes more in {path}" in candidate.check("v3.0.0rc1")


def test_a_candidate_with_another_file_mode_is_refused(candidate: Repository) -> None:
    candidate.git("add", "-A")
    # Not with chmod, which Windows doesn't have
    candidate.git("update-index", "--chmod=+x", "pyproject.toml")
    candidate.git("commit", "-q", "-m", "candidate")
    assert "mode change 100644 => 100755" in candidate.check("v3.0.0rc1")


@pytest.mark.parametrize("path", FILES)
def test_a_candidate_has_its_version_everywhere(
    candidate: Repository, path: str
) -> None:
    candidate.write(path, FILES[path].replace("{}", "3.0.0rc2"))
    candidate.commit("candidate")
    assert f"changes more in {path}" in candidate.check("v3.0.0rc1")
    candidate.write(path, FILES[path].replace("{}", "2.2.0"))
    candidate.commit("not there")
    assert "may change only" in candidate.check("v3.0.0rc2")


def test_the_real_files_have_the_version_where_the_check_looks(
    repository: Repository,
) -> None:
    for path in FILES:
        repository.write(path, (ROOT / path).read_text(encoding="utf-8"))
    repository.commit("the real files")
    repository.push("main")
    in_lock = PROJECT_VERSION.replace("-dev", ".dev")  # as uv writes it
    for path, before, version in (
        ("ledfx/consts.py", "PROJECT_VERSION = ", PROJECT_VERSION),
        ("pyproject.toml", "\nversion = ", PROJECT_VERSION),
        ("uv.lock", '\nname = "ledfx"\nversion = ', in_lock),
    ):
        content = (ROOT / path).read_text(encoding="utf-8")
        old, new = f'{before}"{version}"', f'{before}"99.0.0rc1"'
        assert content.count(old) == 1
        repository.write(path, content.replace(old, new))
    repository.commit("candidate")
    assert repository.check("v99.0.0rc1") == ""


@pytest.mark.parametrize(
    ("version", "in_lock"), [("99.0.0rc1", "99.0.0rc1"), ("99.0.0-dev0", "99.0.0.dev0")]
)
def test_it_writes_a_version_into_the_real_files(
    repository: Repository, version: str, in_lock: str
) -> None:
    for path in FILES:
        repository.write(path, (ROOT / path).read_text(encoding="utf-8"))
    repository.commit("the real files")
    subprocess.run(
        [sys.executable, SCRIPT, "--write", version], cwd=repository.folder, check=True
    )
    for path, line in {
        "ledfx/consts.py": f'\nPROJECT_VERSION = "{version}"  # x-release-please-version\n',
        "pyproject.toml": f'\nversion = "{version}"\n',
        "uv.lock": f'\nname = "ledfx"\nversion = "{in_lock}"\n',
    }.items():
        assert line in (repository.folder / path).read_text(encoding="utf-8")
    changed = subprocess.run(
        ["git", "diff", "--shortstat"],
        cwd=repository.folder,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "3 files changed, 3 insertions(+), 3 deletions(-)" in changed


@pytest.fixture
def second_candidate(repository: Repository) -> Repository:
    """Beside a release branch with a fix of its own. Main has moved on too."""
    repository.git("switch", "-q", "-c", "release/3.0")
    repository.write("fix", "")
    repository.commit("fix")
    repository.push("release/3.0")
    repository.git("switch", "-q", "main")
    repository.write("later", "")
    repository.commit("later")
    repository.push("main")
    repository.git("switch", "-q", "-c", "candidate", "release/3.0")
    repository.version("3.0.0rc2")
    return repository


def test_a_candidate_may_be_beside_a_release_branch(
    second_candidate: Repository,
) -> None:
    second_candidate.commit("candidate")
    assert second_candidate.check("v3.0.0rc2") == ""


def test_a_fix_that_is_only_in_the_candidate_is_refused(
    second_candidate: Repository,
) -> None:
    second_candidate.write("fix", "another")
    second_candidate.commit("candidate")
    assert "may change only" in second_candidate.check("v3.0.0rc2")


def test_a_change_that_was_undone_again_is_no_change(candidate: Repository) -> None:
    """What gets built is the tag's commit. How it came about doesn't matter."""
    candidate.write("more", "")
    candidate.commit("more")
    (candidate.folder / "more").unlink()
    candidate.commit("candidate")
    assert candidate.check("v3.0.0rc1") == ""
