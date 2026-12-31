"""Release credentials, ordering, and retry boundaries in the workflow graph."""

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import tomllib
import zipfile
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
import yaml
from packaging.version import Version

from ledfx.signed_update import check_update
from ledfx.update_list import UpdateRefused, package_in

ROOT = Path(__file__).parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
ATTEST = "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6"


SHARED = "LedFx/release-ci/actions/release@"
NIGHTLY = "37 16 * * 1-6"
WEEKLY = "37 16 * * 0"


def mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    assert all(isinstance(key, str) for key in value)
    return cast(dict[str, object], value)


def path(value: object, *keys: str) -> object:
    for key in keys:
        value = mapping(value)[key]
    return value


def text(value: object) -> str:
    assert isinstance(value, str)
    return value


def steps_for(job: object) -> list[dict[str, object]]:
    value = path(job, "steps")
    assert isinstance(value, list)
    return [mapping(step) for step in value]


def workflow(name: str) -> dict[str, object]:
    # BaseLoader keeps the Actions `on` key and all permission values as strings.
    return mapping(yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader))


def test_release_has_one_distribution_publisher_and_no_softprops() -> None:
    config = workflow("ci.yml")
    job = mapping(path(config, "jobs", "publish-release"))
    assert (
        "softprops/action-gh-release"
        not in (ROOT / ".github/workflows/ci.yml").read_text()
    )
    assert not {"github-release", "pypi", "docker-latest"}.intersection(
        mapping(config["jobs"])
    )
    assert job["environment"] == "production"
    assert job["needs"] == ["plan", "ci-passed"]
    assert "needs.plan.outputs.release == 'true'" in text(job["if"])
    assert "github.repository == 'LedFx/LedFx'" in text(job["if"])
    assert job["concurrency"] == {
        "group": "release-publication",
        "cancel-in-progress": "false",
        "queue": "max",
    }
    assert path(job, "permissions", "id-token") == "write"
    assert path(job, "permissions", "packages") == "write"


def test_publication_generates_provenance_and_publishes_github_last() -> None:
    steps = steps_for(path(workflow("ci.yml"), "jobs", "publish-release"))
    token = next(step for step in steps if step.get("id") == "release-token")
    assert path(token, "with", "permission-contents") == "write"
    assert path(token, "with", "permission-attestations") == "write"
    assert not {"permission-issues", "permission-pull-requests"}.intersection(
        mapping(token["with"])
    )
    attestations = [step for step in steps if step.get("uses") == ATTEST]
    assert len(attestations) == 3
    file_attestation = next(
        step for step in attestations if "subject-path" in mapping(step["with"])
    )
    assert "release-assets/*" in text(path(file_attestation, "with", "subject-path"))
    assert "dist/*" in text(path(file_attestation, "with", "subject-path"))
    for step in attestations:
        assert "already_published != 'true'" in text(step["if"])
        assert (
            path(step, "with", "github-token")
            == "${{ steps.release-token.outputs.token }}"
        )
        if "subject-digest" in mapping(step["with"]):
            assert path(step, "with", "push-to-registry") == "true"
            assert path(step, "with", "create-storage-record") == "false"
    pypi = next(
        step
        for step in steps
        if text(step.get("uses", "")).startswith("pypa/gh-action-pypi-publish@")
    )
    assert path(pypi, "with", "skip-existing") == "true"
    prepare = next(step for step in steps if step.get("id") == "prepare")
    promote = next(step for step in steps if step.get("id") == "promote")
    finalize = next(
        step
        for step in steps
        if text(step.get("uses", "")).startswith(SHARED)
        and path(step, "with", "phase") == "finalize"
    )
    assert steps.index(prepare) < steps.index(file_attestation) < steps.index(pypi)
    assert steps.index(pypi) < steps.index(promote) < steps.index(finalize)
    assert all(steps.index(step) < steps.index(finalize) for step in attestations)
    assert "DISCORD_" not in str(steps)
    assert "OPENROUTER" not in str(steps)


def test_a_tag_is_checked_before_anything_is_built() -> None:
    plan = path(workflow("ci.yml"), "jobs", "plan")
    checkout, check = steps_for(plan)[-2:]
    for step in (checkout, check):
        assert step["if"] == "steps.plan.outputs.release == 'true'"
    # The whole history, or the commit's place in main can't be seen
    assert path(checkout, "with", "fetch-depth") == "0"
    assert path(checkout, "with", "path") == check["working-directory"]
    assert "release_commit.py" in text(check["run"])


def test_only_the_signing_step_gets_the_key_and_before_anybody_elses_action() -> None:
    config = workflow("ci.yml")
    steps = steps_for(path(config, "jobs", "publish-release"))
    sign = next(step for step in steps if "sign_update.py" in str(step.get("run")))
    assert (
        path(sign, "env", "UPDATE_SIGNING_KEY") == "${{ secrets.UPDATE_SIGNING_KEY }}"
    )
    raw = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert raw.count("secrets.UPDATE_SIGNING_KEY") == 1
    before = steps[: steps.index(sign)]
    assert before
    assert all(text(step["uses"]).startswith("actions/") for step in before)
    assert "if" not in sign
    assert "continue-on-error" not in sign
    # The checksums name the signed list too.
    checksums = next(step for step in steps if "SHA256SUMS" in str(step.get("env")))
    assert steps.index(sign) < steps.index(checksums)


def test_the_check_of_the_real_key_signs_as_the_release_does() -> None:
    raw = (ROOT / ".github" / "workflows" / "check-signing-key.yml").read_text()
    assert raw.count("secrets.") == 1
    config = workflow("check-signing-key.yml")
    assert path(config, "on") == {"workflow_dispatch": ""}
    job = mapping(path(config, "jobs", "check"))
    release = mapping(path(workflow("ci.yml"), "jobs", "publish-release"))
    for same in ("environment", "runs-on"):
        assert job[same] == release[same]

    def signing(steps: list[dict[str, object]]) -> dict[str, object]:
        return next(step for step in steps if "sign_update.py" in str(step.get("run")))

    steps = steps_for(job)
    sign = signing(steps)
    assert sign["run"] == signing(steps_for(release))["run"]
    assert "UPDATE_SIGNING_KEY" in mapping(sign["env"])
    before = [step for step in steps[: steps.index(sign)] if "uses" in step]
    assert all(text(step["uses"]).startswith("actions/") for step in before)
    # A list signed with the real key stays on that machine.
    assert "upload-artifact" not in raw


def test_no_ledfx_takes_the_made_up_update(tmp_path: Path) -> None:
    """The real key signs it, so it must be of no use to anybody."""
    script = ROOT / ".github" / "scripts" / "make_up_update.py"
    folder = tmp_path / "windows-update"
    subprocess.run([sys.executable, script, folder], check=True)
    feed = (folder / "releases.win.json").read_bytes()
    job = path(workflow("check-signing-key.yml"), "jobs", "check")
    version = text(path(job, "env", "VERSION"))
    assert package_in(feed, version).file_name in os.listdir(folder)
    # Nothing in it could be installed.
    with zipfile.ZipFile(folder / package_in(feed, version).file_name) as files:
        assert files.namelist() == ["LedFx.nuspec"]
    # The first LedFx that can update itself is 3.0.0rc1.
    assert Version(version) < Version("3.0.0rc1")
    # It is refused for its version, before anything reads the list.
    with (
        patch("ledfx.signed_update.read_list") as read_list,
        pytest.raises(UpdateRefused),
    ):
        check_update(b"", {}, wanted=version, running="3.0.0rc1")
    read_list.assert_not_called()


def test_the_trial_signs_as_the_release_does() -> None:
    """Only the key is another one."""
    jobs = path(workflow("ci.yml"), "jobs")
    trial, release = path(jobs, "try-signing"), path(jobs, "publish-release")
    assert path(trial, "runs-on") == path(release, "runs-on") == "ubuntu-26.04"

    def signing(job: object) -> list[object]:
        """The steps that the signing needs, without the key."""
        steps = [{**step, "env": None} for step in steps_for(job)]
        update = [step for step in steps if "windows-update" in str(step.get("with"))]
        tools = [step for step in steps if "update_list.py" in str(step.get("with"))]
        sign = [step for step in steps if "sign_update.py" in str(step.get("run"))]
        assert (len(update), len(tools), len(sign)) == (1, 1, 1)
        return [*update, *tools, *sign]

    assert signing(trial) == signing(release)
    assert "secrets." not in str(trial)


def test_notifications_run_separately_on_publication_or_default_branch_retry() -> None:
    config = workflow("release-notifications.yml")
    assert path(config, "on", "release", "types") == ["published"]
    assert (
        path(config, "on", "workflow_dispatch", "inputs", "tag", "required") == "true"
    )
    assert "github.event.release.tag_name || inputs.tag" in text(
        path(config, "concurrency", "group")
    )
    assert path(config, "concurrency", "cancel-in-progress") == "false"
    assert path(config, "concurrency", "queue") == "max"
    job = mapping(path(config, "jobs", "notify"))
    assert "production" != job.get("environment")
    assert "github.repository == 'LedFx/LedFx'" in text(job["if"])
    assert "github.event.repository.default_branch" in text(job["if"])
    checkout = next(
        step
        for step in steps_for(job)
        if text(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert (
        path(checkout, "with", "ref") == "${{ github.event.repository.default_branch }}"
    )
    assert path(checkout, "with", "persist-credentials") == "false"
    token = next(step for step in steps_for(job) if step.get("id") == "state-token")
    assert path(token, "with", "permission-contents") == "write"
    assert "permission-attestations" not in mapping(token["with"])
    send = next(
        step
        for step in steps_for(job)
        if "announce_release.py" in text(step.get("run", ""))
    )
    # Which files a release has is up to the version that is released.
    assert any(
        "contents/pyproject.toml?ref=refs/tags/$TAG" in text(step.get("run", ""))
        for step in steps_for(job)
    )
    assert "GH_TOKEN" not in mapping(send.get("env", {}))
    assert "RELEASE_STATE_TOKEN" in mapping(send["env"])
    assert all(
        secret in mapping(send["env"])
        for secret in (
            "DISCORD_ANNOUNCEMENTS_WEBHOOK",
            "DISCORD_RELEASETHREAD_WEBHOOK",
            "SHAUNS_OPENROUTER_KEY",
        )
    )


def test_only_a_final_version_starts_the_release_of_the_home_assistant_app() -> None:
    config = workflow("home-assistant-app.yml")
    assert config["on"] == {"release": {"types": ["published"]}}
    assert config["permissions"] == {}
    tell = path(config, "jobs", "tell")
    assert "!github.event.release.prerelease" in text(path(tell, "if"))
    mint, say = steps_for(tell)
    given = mapping(mint["with"])
    assert given["repositories"] == "home-assistant-app"
    assert [key for key in given if key.startswith("permission-")] == [
        "permission-contents"
    ]
    assert "repos/LedFx/home-assistant-app/dispatches" in text(say["run"])


def test_docker_rc_moves_only_after_a_release_is_out() -> None:
    config = workflow("docker-rc.yml")
    assert config["on"] == {
        "release": {"types": ["published"]},
        "workflow_dispatch": "",
    }
    assert config["permissions"] == {}
    [job] = mapping(config["jobs"]).values()
    assert path(job, "permissions") == {"contents": "read", "packages": "write"}
    # It would wait for a second approval.
    assert "environment" not in mapping(job)
    assert path(config, "concurrency", "cancel-in-progress") == "false"
    # The images that a release has
    pyproject = mapping(tomllib.loads((ROOT / "pyproject.toml").read_text()))
    images = path(pyproject, "tool", "release-ci", "oci")
    assert isinstance(images, list)
    assert text(path(steps_for(job)[-1], "env", "IMAGES")).split() == [
        path(image, "image") for image in images
    ]


def test_title_checks_of_one_pr_all_finish_and_read_the_newest_title() -> None:
    """GitHub can hold a PR back for a cancelled run although another is green."""
    config = workflow("pr-title.yml")
    assert path(config, "concurrency", "cancel-in-progress") == "false"
    assert path(config, "concurrency", "queue") == "max"
    steps = steps_for(path(config, "jobs", "check"))
    check = next(step for step in steps if step.get("id") == "check")
    assert path(check, "env", "TITLE") == "${{ steps.now.outputs.title }}"
    assert "github.event.pull_request.title" not in json.dumps(steps)


def test_a_candidate_is_told_in_the_thread_of_the_repository_variable() -> None:
    notify = path(workflow("release-notifications.yml"), "jobs", "notify")
    env = mapping(steps_for(notify)[-1]["env"])
    assert env["DISCORD_CANDIDATES_THREAD"] == "${{ vars.DISCORD_CANDIDATES_THREAD }}"


def test_what_waits_for_ci_passed_runs_though_jobs_before_it_were_skipped() -> None:
    """A tag skips the job "docker". Without a status check of its own, a job is
    skipped when any job before it was, also one that it doesn't name."""
    jobs = mapping(workflow("ci.yml")["jobs"])
    waiting = [
        name
        for name, job in jobs.items()
        if "ci-passed" in str(mapping(job).get("needs"))
    ]
    assert waiting == ["docker-edge", "publish-release", "sentry"]
    for name in waiting:
        condition = text(path(jobs, name, "if"))
        assert "!cancelled()" in condition, name
        assert "needs.ci-passed.result == 'success'" in condition, name


def test_shared_policy_and_same_run_inputs_are_explicit() -> None:
    job = path(workflow("ci.yml"), "jobs", "publish-release")
    condition = text(path(job, "if"))
    assert "!cancelled()" in condition
    assert "needs.plan.result == 'success'" in condition
    assert "needs.ci-passed.result == 'success'" in condition
    assert "github.event_name == 'push'" in condition
    assert "startsWith(github.ref, 'refs/tags/v')" in condition
    steps = steps_for(job)
    shared = [step for step in steps if text(step.get("uses", "")).startswith(SHARED)]
    raw = (ROOT / ".github/workflows/ci.yml").read_text()
    pins = re.findall(
        r"uses: LedFx/release-ci/actions/release@([0-9a-f]{40})(?:[ \t]+#.*)?[ \t]*$",
        raw,
        re.MULTILINE,
    )
    assert len(pins) == 4 and len(set(pins)) == 1
    assert raw.count("uses: " + SHARED) == 4
    assert [path(step, "with", "phase") for step in shared] == [
        "prepare",
        "check-upload",
        "promote",
        "finalize",
    ]
    for step in shared:
        assert mapping(step["with"]) == {
            "phase": path(step, "with", "phase"),
            "project": "release-tools",
            "assets": "release-assets",
            "dist": "dist",
            "docker-digests": "docker-digests",
            "snapshot": "${{ runner.temp }}/release-snapshot.json",
        }
        assert (
            path(step, "env", "GH_TOKEN") == "${{ steps.release-token.outputs.token }}"
        )
    pypi = next(
        step for step in steps if text(step.get("uses", "")).startswith("pypa/")
    )
    assert steps.index(shared[1]) < steps.index(pypi)
    assert pypi["if"] == "steps.upload.outputs.pypi_upload == 'true'"
    downloads = [
        mapping(step["with"])
        for step in steps
        if text(step.get("uses", "")).startswith("actions/download-artifact@")
    ]
    assert downloads == [
        {"pattern": "release-*", "merge-multiple": "true", "path": "release-assets/"},
        {"name": "python-dist", "path": "dist/"},
        {"pattern": "docker-*", "merge-multiple": "true", "path": "docker-digests/"},
        {"name": "windows-update", "path": "windows-update/"},
    ]
    config = mapping(tomllib.loads((ROOT / "pyproject.toml").read_text()))
    assert path(config, "project", "name") == "LedFx"
    settings = mapping(path(config, "tool", "release-ci"))
    assert set(settings) == {"github-distributions", "assets", "oci"}
    assert settings["github-distributions"] is False
    assert settings["assets"] == [
        "LedFx-{tag_version}-win-x64.zip",
        "LedFx-{tag_version}-win-x64-setup.zip",
        "LedFx-{tag_version}-osx-arm64.tar.gz",
        "LedFx-{tag_version}-osx-intel.tar.gz",
        "LedFx-{tag_version}-full.nupkg",
        "LedFx-{tag_version}-update.json",
        "LedFx-{tag_version}-SHA256SUMS.txt",
    ]
    images = settings["oci"]
    assert isinstance(images, list)
    assert images == [
        {
            "image": image,
            "platforms": ["linux/amd64", "linux/arm64"],
            "promote-latest": True,
        }
        for image in ("ghcr.io/ledfx/ledfx", "docker.io/ledfxorg/ledfx")
    ]
    assert not (ROOT / ".github/release-policy.json").exists()
    assert "sparse-checkout-cone-mode: false" in raw
    assert "actions/plan@" not in raw
    assert "policy:" not in raw
    for step in steps:
        if step.get("uses") == ATTEST and "subject-digest" in mapping(step["with"]):
            subject = text(path(step, "with", "subject-digest"))
            assert "fromJSON(steps.promote.outputs.image_digests)" in subject
            assert any(text(mapping(image)["image"]) in subject for image in images)
    retained = next(
        step
        for step in steps
        if text(step.get("uses", "")).startswith("actions/upload-artifact@")
    )
    assert retained["if"] == "always() && steps.prepare.outcome == 'success'"
    assert "${{ runner.temp }}/release-snapshot.json" in text(
        path(retained, "with", "path")
    )
    assert text(path(retained, "with", "path")).count("outputs.bundle-path") == 3


def test_nothing_is_packed_without_the_web_page() -> None:
    """LedFx starts without it too, and only says how to build it."""
    jobs = mapping(workflow("ci.yml")["jobs"])
    packs = {
        "package": "uv build",
        "frozen-windows": "pyinstaller",
        "frozen-macos": "pyinstaller",
        "docker": "docker/build-push-action@",
        "docker-publish": "docker/build-push-action@",
    }
    for name, build in packs.items():
        job = mapping(jobs[name])
        needs = job["needs"]
        assert isinstance(needs, list)
        assert "web-page" in needs
        does = [
            f"{step.get('uses', '')} {step.get('run', '')}" for step in steps_for(job)
        ]
        checks = next(
            at for at, step in enumerate(does) if "test -s ledfx/web/index.html" in step
        )
        assert checks < next(at for at, step in enumerate(does) if build in step), name
    assert "web-page" in text(str(path(jobs, "ci-passed", "needs")))


def test_the_web_page_is_built_for_whoever_needs_it() -> None:
    """After the merge queue only the Docker images are left to do. A job whose
    condition has no status check of its own is skipped when lint is."""
    jobs = mapping(workflow("ci.yml")["jobs"])
    for name in ("web-page", "docker-publish"):
        condition = text(path(jobs, name, "if"))
        assert "!cancelled()" in condition, name
        assert "needs.lint.result != 'failure'" in condition, name
        assert "needs.plan.outputs.docker == 'true'" in condition, name
    # The tests on a Mac start LedFx with the page, also when nothing is built.
    on_a_mac = text(path(jobs, "test-macos", "if"))
    assert on_a_mac in text(path(jobs, "web-page", "if"))
    # !cancelled() alone would also publish an image without the page.
    publishes = text(path(jobs, "docker-publish", "if"))
    assert "needs.web-page.result == 'success'" in publishes


on_linux = pytest.mark.skipif(sys.platform != "linux", reason="runs on Linux in CI")
# In CI on Linux they fail without jq: skipped, nobody would notice.
needs_jq = pytest.mark.skipif(
    shutil.which("jq") is None
    and not (sys.platform == "linux" and os.environ.get("CI") == "true"),
    reason="needs jq",
)


def github_answers(
    tmp_path: Path,
    answer: dict[str, object] | list[dict[str, str]] | list[dict[str, object]],
) -> dict[str, str]:
    """The environment of a step whose `gh api ... --jq <filter>` gets answer.
    Other gh commands are written to gh.log. base-ci.yml, if there is one, is the
    base branch's workflow."""
    (tmp_path / "answer.json").write_text(json.dumps(answer))
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" != api ]; then echo "$@" >> {tmp_path / "gh.log"}; exit; fi\n'
        "for filter; do :; done\n"
        'case "$filter" in\n'
        f"  */ci.yml[?]ref=*) exec cat {tmp_path / 'base-ci.yml'} ;;\n"
        "esac\n"
        f'exec jq -r "$filter" {tmp_path / "answer.json"}\n'
    )
    gh.chmod(0o755)
    return os.environ | {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}


def planned(
    tmp_path: Path,
    event: str,
    ref: str = "refs/heads/main",
    head_ref: str = "",
    complete_runs: tuple[str, ...] = (),
    schedule: str = "",
    failed_since: bool = False,
    queue: str = "",
    files: tuple[str, ...] = (),
    head_repo: str = "a-fork/LedFx",
    base: str = "main",
) -> dict[str, str]:
    """What Plan answers. complete_runs: the events of the runs that passed on
    the same commit. schedule: the line of cron that started it. failed_since:
    whether the nightly run failed there after those. queue: how "CI passed"
    ended in the merge queue there. files: what a PR changes. A PR from LedFx/LedFx has another one on top here:
    the stand-in for gh answers each question with these files."""
    plan = steps_for(path(workflow("ci.yml"), "jobs", "plan"))
    script = text(next(step for step in plan if step.get("id") == "plan")["run"])
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "3.0.0"\n')
    (tmp_path / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    shutil.copy(WORKFLOWS / "ci.yml", tmp_path / ".github" / "workflows")
    output = tmp_path / "output"
    output.unlink(missing_ok=True)
    # GitHub names the newest first.
    runs: list[dict[str, object]] = [
        {"id": 1, "event": complete, "conclusion": "success"}
        for complete in complete_runs
    ]
    if failed_since:
        runs.insert(0, {"id": 1, "event": "schedule", "conclusion": "failure"})
    jobs = [{"id": 2, "name": "Lint (prek)", "conclusion": "success"}]
    if queue:
        runs.append({"id": 1, "event": "merge_group"})
        jobs.append({"id": 3, "name": "CI passed", "conclusion": queue})
    subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=tmp_path,
        env=github_answers(
            tmp_path,
            [{"filename": name} for name in files]
            if files
            else {"workflow_runs": runs, "jobs": jobs},
        )
        | {
            "REF": ref,
            "EVENT": event,
            "SCHEDULE": schedule,
            "PR": "1" if head_ref else "",
            "HEAD_REF": head_ref,
            "HEAD_REPO": head_repo,
            "BASE_REF": base,
            "REPO": "LedFx/LedFx",
            "GITHUB_SHA": "abc",
            "GITHUB_OUTPUT": str(output),
        },
        check=True,
    )
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


KINDS = (
    "code",
    "tests",
    "platform",
    "build",
    "windows_build",
    "windows_update",
    "docker",
    "macos",
)


@on_linux
@pytest.mark.parametrize(
    ("event", "ref", "head_ref"),
    [
        pytest.param("push", "refs/tags/v3.0.0", "", id="tag"),
        pytest.param("workflow_dispatch", "refs/heads/main", "", id="manual run"),
        pytest.param(
            "pull_request",
            "refs/pull/1/merge",
            "release-please--branches--main--components--ledfx",
            id="release PR",
        ),
    ],
)
def test_a_release_runs_everything(
    tmp_path: Path, event: str, ref: str, head_ref: str
) -> None:
    plan = planned(tmp_path, event, ref, head_ref)
    assert {kind: plan[kind] for kind in KINDS} == dict.fromkeys(KINDS, "true")
    assert json.loads(plan["pythons"]) == ["3.11.1", "3.12", "3.13", "3.14", "3.15"]
    assert json.loads(plan["windows_pythons"]) == ["3.11", "3.14", "3.15"]


def kinds_for(tmp_path: Path, *files: str, head_repo: str = "a-fork/LedFx") -> set[str]:
    """What runs for a PR to main that changes these files."""
    plan = planned(
        tmp_path,
        "pull_request",
        "refs/pull/1/merge",
        "fix/x",
        files=files,
        head_repo=head_repo,
    )
    return {kind for kind in KINDS if plan[kind] == "true"}


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("file", "on_a_mac"),
    [
        ("ledfx/core.py", "false"),
        ("ledfx/mac_tray.py", "true"),
        ("installer/ledfx.nsi", "false"),
        ("docs/x.md", "false"),
        ("uv.lock", "true"),
    ],
)
def test_a_release_branch_tests_a_pull_request_as_main_does(
    tmp_path: Path, file: str, on_a_mac: str
) -> None:
    """But for the Macs: it was in main first. The tag's run has the rest."""
    main, release = (
        planned(
            tmp_path,
            "pull_request",
            "refs/pull/1/merge",
            "copy/release/3.0/1",
            files=(file,),
            base=base,
        )
        for base in ("main", "release/3.0")
    )
    assert release == main | {"macos": "false"}
    assert main["macos"] == on_a_mac


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("job", "macs"),
    [
        ("plan", False),
        ("sentry", False),
        ("smoke-windows", False),
        ("test-macos", True),
        ("frozen-macos", True),
        ("smoke-macos", True),
    ],
)
def test_a_change_to_ci_runs_the_macs_only_when_it_is_about_them(
    tmp_path: Path, job: str, macs: bool
) -> None:
    before, changes = re.subn(
        rf"(\n  {job}:\n.*?\n    timeout-minutes: )[0-9]+",
        r"\g<1>1",
        (WORKFLOWS / "ci.yml").read_text(),
        count=1,
        flags=re.DOTALL,
    )
    assert changes == 1
    (tmp_path / "base-ci.yml").write_text(before)
    kinds = kinds_for(tmp_path, ".github/workflows/ci.yml")
    assert kinds == set(KINDS) - {"windows_update"} - (set() if macs else {"macos"})


@needs_jq
@on_linux
def test_the_macs_run_when_the_base_of_a_change_to_ci_is_unreadable(
    tmp_path: Path,
) -> None:
    assert "macos" in kinds_for(tmp_path, ".github/workflows/ci.yml")


@needs_jq
@on_linux
def test_a_check_of_the_windows_app_is_tried_on_the_windows_app(
    tmp_path: Path,
) -> None:
    """Without the Mac and Docker jobs."""
    smoke = json.dumps(path(workflow("ci.yml"), "jobs", "smoke-windows"))
    for name in ("check_setup.ps1", "check_move.ps1", "check_loopback.py"):
        assert f".github/scripts/{name}" in smoke
        script = f".github/scripts/{name}"
        assert kinds_for(tmp_path, script) == {"code", "windows_build"}
        assert kinds_for(tmp_path, script, head_repo="LedFx/LedFx") == {"code"}
    assert kinds_for(tmp_path, ".github/scripts/pr_title.py") == {"code"}
    installer = kinds_for(tmp_path, "installer/ledfx.nsi")
    assert installer == set(KINDS) - {"macos", "windows_update"}


@on_linux
def test_a_check_of_the_install_script_is_tried(tmp_path: Path) -> None:
    script = ".github/scripts/check_install.sh"
    job = path(workflow("ci.yml"), "jobs", "smoke-install-script")
    assert script in json.dumps(job)
    assert mapping(job)["needs"] == ["plan", "lint", "package"]
    assert "build" in kinds_for(tmp_path, script)
    assert "build" in kinds_for(tmp_path, "installer/install.sh")


@on_linux
def test_the_package_records_what_a_windows_plays(tmp_path: Path) -> None:
    """With the PortAudio in loopback/."""
    job = path(workflow("ci.yml"), "jobs", "smoke-package")
    assert ".github/scripts/check_loopback.py" in json.dumps(job)
    library = "loopback/portaudio-binaries/libportaudio64bit.dll"
    assert "build" in kinds_for(tmp_path, library)


def test_the_package_for_updates_is_kept_apart_from_the_release() -> None:
    """publish-release takes every release-*, and release-ci refuses a file that
    pyproject.toml doesn't name."""
    uploads = {
        path(step, "with", "name"): text(path(step, "with", "path"))
        for step in steps_for(path(workflow("ci.yml"), "jobs", "frozen-windows"))
        if text(step.get("uses", "")).startswith("actions/upload-artifact@")
    }
    assert uploads == {
        "release-win-x64": "LedFx-${{ env.VERSION }}-win-x64*.zip",
        "windows-update": "windows-update/",
        "older-windows-setup": "installer/ledfx-setup-win-0.0.1.exe",
    }


@on_linux
@pytest.mark.parametrize(
    ("file", "runs"),
    [
        ("ledfx/virtuals.py", True),
        ("ledfx/api/v2/models/virtuals.py", True),
        ("ledfx/api/origin_policy.py", True),
        ("ledfx/http_manager.py", True),
        ("ledfx/effect_transition.py", True),
        ("ledfx/effects/rainbow.py", True),
        ("openapi/ledfx-v2.json", True),
        ("uv.lock", True),
        (".github/workflows/ci.yml", True),
        ("ledfx/devices/wled.py", False),
        ("ledfx/api/info.py", False),
        ("tests/test_ids.py", False),
        ("ui/src/app.css", False),
        ("docs/index.md", False),
    ],
)
def test_home_assistant_is_tried_when_it_could_notice(
    tmp_path: Path, file: str, runs: bool
) -> None:
    plan = planned(tmp_path, "pull_request", "refs/pull/1/merge", "x", files=(file,))
    assert (file, plan["home_assistant"]) == (file, str(runs).lower())


@needs_jq
@on_linux
def test_home_assistant_is_tried_before_each_merge(tmp_path: Path) -> None:
    queue = planned(tmp_path, "merge_group", "refs/heads/gh-readonly-queue/main/pr-1")
    assert queue["home_assistant"] == "true"
    # Not once more when nothing is new.
    assert planned(tmp_path, "push", queue="success")["home_assistant"] == "false"
    assert planned(tmp_path, "schedule")["home_assistant"] == "false"


@needs_jq
@on_linux
def test_an_update_is_tried_only_before_a_release(tmp_path: Path) -> None:
    """And in its pull request and manual runs: see test_a_release_runs_everything."""
    queue = planned(tmp_path, "merge_group", "refs/heads/gh-readonly-queue/main/pr-1")
    for plan in (queue, planned(tmp_path, "push"), planned(tmp_path, "schedule")):
        assert plan["windows_update"] == "false"
    # Nor in another pull request, whatever it changes.
    assert "windows_update" not in kinds_for(tmp_path, ".github/workflows/ci.yml")


def test_a_change_in_the_integration_fails_nothing_here() -> None:
    steps = steps_for(path(workflow("ci.yml"), "jobs", "home-assistant"))
    others = [mapping(s["with"]) for s in steps if "repository" in str(s.get("with"))]
    [ref] = [text(other["ref"]) for other in others]
    assert re.fullmatch("[0-9a-f]{40}", ref)


@on_linux
def test_only_the_windows_build_follows_its_own_answer() -> None:
    jobs = mapping(workflow("ci.yml")["jobs"])
    follow = {
        name
        for name, job in jobs.items()
        if "windows_build" in str(mapping(job).get("if"))
    }
    # It packs the web page.
    assert follow == {"web-page", "frozen-windows"}
    assert mapping(jobs["smoke-windows"])["needs"] == ["plan", "lint", "frozen-windows"]


@on_linux
def test_the_nightly_run_has_what_a_merge_to_main_leaves_out(tmp_path: Path) -> None:
    merge = planned(tmp_path, "push")
    nightly = planned(tmp_path, "schedule", complete_runs=("push",))
    everything = planned(tmp_path, "workflow_dispatch")

    assert (merge["docker"], merge["build"], merge["macos"]) == ("true",) + (
        "false",
    ) * 2
    assert (nightly["docker"], nightly["build"], nightly["macos"]) == (
        "false",
        "true",
        "true",
    )
    assert nightly["ui"] == merge["ui"] == "true"
    for tests in ("pythons", "windows_pythons", "browsers"):
        both = json.loads(merge[tests]) + json.loads(nightly[tests])
        assert sorted(both) == json.loads(everything[tests])


@needs_jq
@on_linux
def test_main_does_not_test_again_what_the_merge_queue_tested(tmp_path: Path) -> None:
    queue = planned(tmp_path, "merge_group", "refs/heads/gh-readonly-queue/main/pr-1")
    past_the_queue = planned(tmp_path, "push")
    failed_there = planned(tmp_path, "push", queue="failure")
    after_the_queue = planned(tmp_path, "push", queue="success")

    assert (queue["tests"], queue["platform"], queue["docker"]) == ("true",) * 3
    assert (queue["build"], queue["macos"]) == ("false",) * 2
    assert past_the_queue == failed_there == queue
    kinds = {kind for kind in KINDS if after_the_queue[kind] == "true"}
    assert kinds == {"docker"}


def docker_step(
    tmp_path: Path, job: str, name: str, failures: int = 0, edge_stays: str = ""
) -> tuple[bool, list[str]]:
    """Whether the step passes, and the docker commands it ran. Each push fails so
    many times before it works."""
    steps = steps_for(path(workflow("ci.yml"), "jobs", job))
    step = next(step for step in steps if step.get("name") == name)
    log = tmp_path / "docker.log"
    log.unlink(missing_ok=True)
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {log}\n'
        '[ "$1" = push ] || exit 0\n'
        f'if [ "$(grep -cxF "$*" {log})" -le {failures} ]; then echo "unknown blob"; exit 1; fi\n'
        'echo "x: digest: sha256:abc size: 1"\n'
    )
    sleep = tmp_path / "sleep"
    sleep.write_text("#!/bin/sh\n")
    for program in (docker, sleep):
        program.chmod(0o755)
    result = subprocess.run(
        ["bash", "-e", "-c", text(step["run"])],
        cwd=tmp_path,
        env=os.environ
        | {
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "GHCR_IMAGE": "ghcr.io/ledfx/ledfx",
            "DOCKERHUB_IMAGE": "ledfxorg/ledfx",
            "ARCH": "arm64",
            "EDGE_STAYS": edge_stays,
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": "abc",
        },
        capture_output=True,
        check=False,
    )
    return result.returncode == 0, log.read_text().splitlines()


@on_linux
@pytest.mark.parametrize(("failures", "passes"), [(0, True), (2, True), (3, False)])
def test_a_push_that_the_registry_fails_is_tried_again(
    tmp_path: Path, failures: int, passes: bool
) -> None:
    passed, commands = docker_step(
        tmp_path, "docker-publish", "Push the tested image", failures
    )
    assert passed is passes
    if passes:
        pushes = [command for command in commands if command.startswith("push ")]
        assert len(pushes) == 4 * (failures + 1)
        assert (tmp_path / "docker-arm64.txt").read_text().splitlines() == [
            "ghcr.io/ledfx/ledfx@sha256:abc",
            "ledfxorg/ledfx@sha256:abc",
        ]


def test_a_step_that_waits_for_ubuntus_mirror_has_a_limit() -> None:
    """It held a runner for 24 minutes."""
    installs = ("apt-get", "sound-ci-helpers@", "--with-deps")
    limited = False
    for job in mapping(workflow("ci.yml")["jobs"]).values():
        for step in steps_for(job):
            does = f"{step.get('uses', '')} {step.get('run', '')}"
            if any(install in does for install in installs):
                assert step.get("timeout-minutes"), step
                limited = True
    assert limited  # the search still finds such steps


@on_linux
@pytest.mark.parametrize(
    ("too_slow", "passes"), [((), True), (("120",), True), (("120", "300"), False)]
)
def test_packages_come_from_another_server_when_the_first_is_slow(
    tmp_path: Path, too_slow: tuple[str, ...], passes: bool
) -> None:
    log = tmp_path / "commands"
    programs = {
        "sudo": 'exec "$@"',
        "find": "",
        "sed": f'echo "sed $*" >> {log}',
        "apt-get": f'echo "apt-get $*" >> {log}',
        # timeout -k 10 SECONDS COMMAND...
        "timeout": f'case " {" ".join(too_slow)} " in *" $3 "*) exit 124;; esac\n'
        'shift 3; exec "$@"',
    }
    for name, script in programs.items():
        program = tmp_path / name
        program.write_text(f"#!/bin/sh\n{script}\n")
        program.chmod(0o755)
    [step] = [
        step
        for step in steps_for(path(workflow("ci.yml"), "jobs", "test-linux"))
        if step.get("name") == "Install system dependencies"
    ]
    result = subprocess.run(
        ["bash", "-e", "-c", text(step["run"])],
        env=os.environ
        | {
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "PACKAGES": "gcc portaudio19-dev",
            "FETCH": "pulseaudio",
        },
        check=False,
    )
    assert (result.returncode == 0) is passes
    commands = log.read_text().splitlines()
    fetched = [
        "apt-get update",
        "apt-get install -y --download-only gcc portaudio19-dev pulseaudio",
        "apt-get install -y gcc portaudio19-dev",
    ]
    other_server = ["sed -i /azure/d /etc/apt/apt-mirrors.txt"]
    assert commands == (other_server if too_slow else []) + (fetched if passes else [])


@on_linux
@pytest.mark.parametrize("edge_stays", ["", "true"])
def test_edge_moves_unless_it_stays(tmp_path: Path, edge_stays: str) -> None:
    images = ("ghcr.io/ledfx/ledfx", "ledfxorg/ledfx")
    passed, commands = docker_step(
        tmp_path, "docker-publish", "Push the tested image", edge_stays=edge_stays
    )
    assert passed
    pushed = {
        command.removeprefix("push ") for command in commands if "push" in command
    }
    passed, commands = docker_step(
        tmp_path, "docker-edge", "Create edge manifests", edge_stays=edge_stays
    )
    assert passed
    pushed |= {tag for command in commands for tag in re.findall(r"-t (\S+)", command)}
    of_the_commit = {f"{i}:edge{arch}-abc" for i in images for arch in ("", "-arm64")}
    moving = {f"{i}:edge{arch}" for i in images for arch in ("", "-arm64")}
    assert pushed == (of_the_commit if edge_stays else of_the_commit | moving)


@needs_jq
@on_linux
@pytest.mark.parametrize(("newest", "stays"), [("abc", False), ("def", True)])
def test_a_rerun_moves_edge_only_for_the_newest_commit(
    tmp_path: Path, newest: str, stays: bool
) -> None:
    for job in ("docker-publish", "docker-edge"):
        steps = steps_for(path(workflow("ci.yml"), "jobs", job))
        names = [step.get("id") for step in steps]
        step = steps[names.index("edge")]
        assert str(step["if"]).startswith("github.run_attempt != 1 && ")
        user = next(step for step in steps if "EDGE_STAYS" in str(step.get("env")))
        assert steps.index(user) > names.index("edge")
        assert mapping(user["env"])["EDGE_STAYS"] == "${{ steps.edge.outputs.stays }}"
        output = tmp_path / "output"
        output.write_text("")
        subprocess.run(
            ["bash", "-e", "-c", text(step["run"])],
            env=github_answers(tmp_path, {"sha": newest})
            | {
                "REPO": "LedFx/LedFx",
                "GITHUB_SHA": "abc",
                "GITHUB_OUTPUT": str(output),
            },
            check=True,
        )
        assert output.read_text() == ("stays=true\n" if stays else "")


def newest_version(tmp_path: Path, releases: dict[str, bool]) -> str:
    """What docker-rc.yml finds among these tags. True: still a draft."""
    find = steps_for(path(workflow("docker-rc.yml"), "jobs", "move"))[0]
    answer: list[dict[str, object]] = [
        {"tag_name": tag, "draft": draft} for tag, draft in releases.items()
    ]
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", text(find["run"])],
        env=github_answers(tmp_path, answer)
        | {"REPO": "LedFx/LedFx", "GITHUB_OUTPUT": str(output)},
        check=True,
    )
    return output.read_text().removeprefix("version=").strip()


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("releases", "newest"),
    [
        pytest.param(["v3.0.0rc2", "v3.0.0rc1", "v2.2.1"], "3.0.0rc2", id="candidate"),
        pytest.param(["v3.0.0rc9", "v3.0.0rc10"], "3.0.0rc10", id="tenth candidate"),
        pytest.param(["v3.0.0rc3", "v3.0.0", "v3.0.0rc1"], "3.0.0", id="final"),
        pytest.param(["v2.2.2", "v3.0.0rc2", "v2.2.1"], "3.0.0rc2", id="old patch"),
        pytest.param(["v3.0.1", "v3.0.0"], "3.0.1", id="patch"),
        pytest.param(["v3.0.2", "v3.1.0rc1"], "3.1.0rc1", id="next candidate"),
        pytest.param(["v2.0.111", "v2.1.0", "v2.0.99"], "2.1.0", id="as numbers"),
        pytest.param(["nightly", "v2.2.1", "v9"], "2.2.1", id="other tags"),
    ],
)
def test_docker_rc_is_the_newest_version(
    tmp_path: Path, releases: list[str], newest: str
) -> None:
    assert newest_version(tmp_path, dict.fromkeys(releases, False)) == newest


@needs_jq
@on_linux
def test_docker_rc_is_never_a_draft(tmp_path: Path) -> None:
    releases = {"v3.0.0": True, "v3.0.0rc2": False}
    assert newest_version(tmp_path, releases) == "3.0.0rc2"


@on_linux
@pytest.mark.parametrize(("moved_to", "passes"), [("sha256:abc", True), ("x", False)])
def test_docker_rc_gets_the_digest_of_the_version(
    tmp_path: Path, moved_to: str, passes: bool
) -> None:
    move = steps_for(path(workflow("docker-rc.yml"), "jobs", "move"))[-1]
    log = tmp_path / "docker.log"
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'case "$3 $4" in\n'
        '  "inspect "*:3.0.0rc2) echo sha256:abc ;;\n'
        f'  "inspect "*:rc) echo {moved_to} ;;\n'
        f'  *) echo "$@" >> {log} ;;\n'
        "esac\n"
    )
    docker.chmod(0o755)
    result = subprocess.run(
        ["bash", "-e", "-c", text(move["run"])],
        env=os.environ
        | {
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "IMAGES": text(path(move, "env", "IMAGES")),
            "VERSION": "3.0.0rc2",
        },
        check=False,
    )
    assert (result.returncode == 0) is passes
    if passes:
        assert log.read_text().splitlines() == [
            f"buildx imagetools create --tag {image}:rc {image}@sha256:abc"
            for image in ("ghcr.io/ledfx/ledfx", "docker.io/ledfxorg/ledfx")
        ]


@on_linux
def test_the_merge_queue_gets_no_secret_and_no_write_right() -> None:
    """Its branches hold contributors' code."""
    jobs = mapping(workflow("ci.yml")["jobs"])
    pushes_only = ("docker-publish", "docker-edge", "publish-release", "sentry")
    for name in pushes_only:
        condition = text(path(jobs, name, "if"))
        assert "github.event_name == 'push'" in condition or (
            "needs.plan.outputs.release == 'true'" in condition
        )
    for name, job in jobs.items():
        if name not in pushes_only:
            assert "secrets." not in json.dumps(job), name
            rights = mapping(mapping(job).get("permissions", {}))
            assert set(rights.values()) <= {"read"}, name


@needs_jq
@on_linux
@pytest.mark.parametrize("complete", ["schedule", "workflow_dispatch"])
def test_the_nightly_run_does_nothing_when_main_has_not_changed(
    tmp_path: Path, complete: str
) -> None:
    plan = planned(
        tmp_path, "schedule", complete_runs=("push", complete), schedule=NIGHTLY
    )
    kinds = [kind for kind in KINDS if kind != "macos"]  # alone it starts nothing
    assert {kind: plan[kind] for kind in kinds} == dict.fromkeys(kinds, "false")


@needs_jq
@on_linux
def test_the_nightly_run_checks_an_unchanged_main_once_a_week(tmp_path: Path) -> None:
    """A fault in an action can become known without a commit here. A night on which
    nothing ran counts as a complete run too, so only the day can decide."""
    crons = path(workflow("ci.yml"), "on", "schedule")
    assert crons == [{"cron": NIGHTLY}, {"cron": WEEKLY}]
    idle = ("schedule",) * 7
    plan = planned(tmp_path, "schedule", complete_runs=idle, schedule=WEEKLY)
    assert plan["code"] == plan["tests"] == "true"


@needs_jq
@on_linux
def test_the_nightly_run_runs_again_after_it_failed(tmp_path: Path) -> None:
    """Or a night on which nothing ran would close the issue about the failure."""
    plan = planned(
        tmp_path,
        "schedule",
        complete_runs=("schedule",),
        failed_since=True,
        schedule=NIGHTLY,
    )
    assert plan["code"] == plan["tests"] == "true"


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("gate", "other_job", "runs_again"),
    [
        pytest.param("failure", "success", True, id="the gate wants the lost job"),
        pytest.param("success", "success", False, id="a PR may do without it"),
        pytest.param("failure", "failure", False, id="another job really failed"),
    ],
)
def test_a_lost_job_is_run_again_only_when_ci_passed_wants_it(
    tmp_path: Path, gate: str, other_job: str, runs_again: bool
) -> None:
    steps = steps_for(path(workflow("runner-retry.yml"), "jobs", "retry"))
    script = text(next(step for step in steps if step.get("id") == "rerun")["run"])
    # One answer for every question: the run, its jobs, and a job's annotations.
    script = script.replace("'.[].message'", "'.annotations[].message'")
    answer: dict[str, object] = {
        "run_attempt": 1,
        "head_branch": "fix/x",
        "event": "pull_request",
        "workflow_id": 5,
        "workflow_runs": [{"id": 1, "conclusion": "failure"}],
        "jobs": [
            {"id": 2, "name": "Test (Ubuntu, py3.14)", "conclusion": other_job},
            {"id": 3, "name": "Frozen build (macOS)", "conclusion": "cancelled"},
            {"id": 4, "name": "CI passed", "conclusion": gate},
        ],
        "annotations": [
            {"message": "The job was not acquired by Runner of type hosted"}
        ],
    }
    output = tmp_path / "output"

    subprocess.run(
        ["bash", "-e", "-c", script],
        env=github_answers(tmp_path, answer)
        | {"REPO": "LedFx/LedFx", "RUN_ID": "1", "GITHUB_OUTPUT": str(output)},
        check=True,
    )

    log = tmp_path / "gh.log"
    command = log.read_text() if log.exists() else ""
    again = "run rerun 1 --failed --repo LedFx/LedFx\n"
    assert command == (again if runs_again else "")
    assert output.exists() is runs_again


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("conclusion", "open_issues", "runner", "nights_before", "command"),
    [
        ("failure", [], "GitHub Actions 1", ["success"], "issue create"),
        ("failure", [7], "GitHub Actions 1", ["success"], "issue edit 7"),
        ("success", [7], "", ["failure"], "issue close 7"),
        ("success", [], "", ["success"], None),
        # The job got no machine: an issue on the third night in a row.
        ("failure", [], "", [], None),
        ("failure", [], "", ["failure", "success", "failure"], None),
        ("failure", [], "", ["failure", "failure"], "issue create"),
        ("failure", [7], "", ["failure"], "issue edit 7"),
    ],
)
def test_a_nightly_run_that_fails_has_one_issue(
    tmp_path: Path,
    conclusion: str,
    open_issues: list[int],
    runner: str,
    nights_before: list[str],
    command: str | None,
) -> None:
    steps = steps_for(path(workflow("runner-retry.yml"), "jobs", "nightly-issue"))
    script = text(next(step for step in steps if step.get("id") == "issue")["run"])
    # One answer for every question: the open issues, the run's jobs, and the
    # nightly runs, newest first.
    script = script.replace(
        ".[] | select(.pull_request", ".issues[] | select(.pull_request"
    )
    [title] = re.findall(r'^title="(.+)"$', script, re.MULTILINE)
    issues = [{"title": "Another one", "number": 3}]
    issues += [{"title": title, "number": number} for number in open_issues]
    jobs = [
        {
            "name": "Smoke test (macOS arm64, py3.14)",
            "conclusion": "cancelled",
            "runner_name": runner,
        },
        {"name": "Lint (prek)", "conclusion": "success", "runner_name": "A"},
        {"name": "CI passed", "conclusion": "failure", "runner_name": "A"},
    ]
    runs = [
        {"id": 9 - night, "conclusion": ended}
        for night, ended in enumerate([conclusion, *nights_before])
    ]
    summary = tmp_path / "summary"

    subprocess.run(
        ["bash", "-e", "-c", script],
        env=github_answers(
            tmp_path, {"issues": issues, "jobs": jobs, "workflow_runs": runs}
        )
        | {
            "REPO": "LedFx/LedFx",
            "RUN_ID": "9",
            "GITHUB_STEP_SUMMARY": str(summary),
            "RUN_URL": "https://example.com/run/1",
            "SHA": "abc",
            "CONCLUSION": conclusion,
        },
        check=True,
    )

    log = tmp_path / "gh.log"
    if command is None:
        assert not log.exists()
        assert summary.exists() is (conclusion == "failure")
        if conclusion == "failure":
            assert "Smoke test (macOS arm64, py3.14)" in summary.read_text()
        return
    said = log.read_text()
    assert said.startswith(command)
    if conclusion == "failure":
        assert "Smoke test (macOS arm64, py3.14)" in said
        assert "Lint" not in said and "CI passed" not in said


HELPERS_WORKFLOWS = ["take-an-issue.yml", "unanswered-questions.yml"]


@pytest.mark.parametrize("name", HELPERS_WORKFLOWS)
def test_the_helpers_key_makes_a_token_just_before_it_is_used(name: str) -> None:
    makers = 0
    for job in mapping(workflow(name)["jobs"]).values():
        steps = steps_for(job)
        assert "write" not in mapping(mapping(job)["permissions"]).values()
        for step, following in pairwise(steps):
            if "secrets." not in json.dumps(step):
                continue
            makers += 1
            assert text(step["uses"]).startswith("actions/create-github-app-token@")
            assert "env" not in step
            given = mapping(step["with"])
            assert given.pop("client-id") == "${{ secrets.HELPER_APP_CLIENT_ID }}"
            assert given.pop("private-key") == "${{ secrets.HELPER_APP_PRIVATE_KEY }}"
            assert given.pop("permission-issues") == "write"
            assert given in ({}, {"permission-pull-requests": "read"})
            assert f"steps.{step['id']}.outputs.token" in json.dumps(following)
            assert following.get("if") == step.get("if")
        assert "secrets." not in json.dumps(steps[-1])
    source = (WORKFLOWS / name).read_text("utf-8")
    assert source.count("secrets.") == 2 * makers > 0
    assert "HELPER_APP" in (WORKFLOWS.parent / "zizmor.yml").read_text("utf-8")


def test_only_a_report_of_the_helper_is_moved_out_of_sight() -> None:
    """The issue can't come back, and the token could change LedFx's code."""
    config = workflow("take-down-report.yml")
    assert config["on"] == {"issues": {"types": ["labeled"]}}
    job = mapping(path(config, "jobs", "take-down"))
    assert text(job["if"]).split(" && ") == [
        "github.event.label.name == 'take down'",
        "github.event.issue.user.login == 'ledfx-helper[bot]'",
    ]
    mint, move = steps_for(job)
    assert "secrets." not in json.dumps(move)
    assert (
        path(mint, "with", "repositories")
        == "${{ github.event.repository.name }},taken-down"
    )
    assert text(move["run"]) == 'gh issue transfer "$ISSUE" "$TO" --repo "$REPO"'
    # The title and the text are a stranger's.
    whole = json.dumps(config)
    assert "issue.title" not in whole and "issue.body" not in whole


def test_a_comment_of_a_bot_takes_no_runner() -> None:
    """What an app writes starts workflows, unlike what github.token writes. So two
    of them could go on answering each other."""
    listeners = 0
    for file in WORKFLOWS.glob("*.yml"):
        config = workflow(file.name)
        if "issue_comment" not in mapping(config["on"]):
            continue
        listeners += 1
        for job in mapping(config["jobs"]).values():
            condition = text(mapping(job)["if"])
            assert (
                "github.event.comment.user.type != 'Bot'" in condition
                or condition == "github.event_name != 'issue_comment'"
            ), file.name
    assert listeners >= 2


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("days", "labels", "found"),
    [
        (22, ["info-required"], False),
        (24, ["info-required"], True),
        (1, ["info-required", "stale"], True),
    ],
)
def test_no_token_until_a_question_has_waited(
    tmp_path: Path, days: int, labels: list[str], found: bool
) -> None:
    job = path(workflow("unanswered-questions.yml"), "jobs", "unanswered")
    look, mint, stale = steps_for(job)
    updated = datetime.now(UTC) - timedelta(days=days)
    issue: dict[str, object] = {
        "number": 7,
        "updated_at": updated.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "labels": [{"name": label} for label in labels],
    }
    old = {"updated_at": "2026-01-01T00:00:00Z", "pull_request": {"url": "https://…"}}
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", text(look["run"])],
        env=github_answers(tmp_path, [issue, issue | old])
        | {key: text(value) for key, value in mapping(path(job, "env")).items()}
        | {"REPO": "LedFx/LedFx", "GITHUB_OUTPUT": str(output)},
        check=True,
    )
    assert output.exists() is found
    if found:
        assert output.read_text() == "found=true\n"
    condition = f"steps.{look['id']}.outputs.found == 'true'"
    assert mint["if"] == stale["if"] == condition
    given = mapping(stale["with"])
    assert given["repo-token"] == f"${{{{ steps.{mint['id']}.outputs.token }}}}"
    # Both count the same days.
    assert given["days-before-issue-stale"] == "${{ env.DAYS_UNTIL_REMINDER }}"


@on_linux
@pytest.mark.parametrize(
    ("tag", "version", "passes"),
    [
        ("v3.0.0", "3.0.0", True),
        ("v3.0.0rc1", "3.0.0rc1", True),
        ("v3.0.0", "3.0.0rc1", False),
        ("v3.0.0rc1", "3.0.0", False),
    ],
)
def test_a_release_build_needs_the_version_that_its_tag_names(
    tmp_path: Path, tag: str, version: str, passes: bool
) -> None:
    """A final release can't be built from a pre-release's version."""
    plan = steps_for(path(workflow("ci.yml"), "jobs", "plan"))
    script = text(next(step for step in plan if step.get("id") == "plan")["run"])
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    output = tmp_path / "output"
    env = os.environ | {
        "REF": f"refs/tags/{tag}",
        "EVENT": "push",
        "PR": "",
        "GITHUB_OUTPUT": str(output),
    }

    result = subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode == 0) is passes, result.stdout + result.stderr
    assert ("release=true" in output.read_text().splitlines()) is passes


def results_of(plan: dict[str, str], event: str) -> dict[str, str]:
    """How the jobs of "CI passed" end when each one that starts succeeds, by
    their own conditions."""
    jobs = mapping(workflow("ci.yml")["jobs"])
    needed = path(jobs, "ci-passed", "needs")
    assert isinstance(needed, list)
    results = {"plan": "success"}
    for name in map(text, needed[1:]):
        condition = text(mapping(jobs[name]).get("if", "true"))
        needs = path(jobs, name, "needs")
        # Without a status check of its own, a job needs every job before it.
        starts = "cancelled()" in condition or all(
            results[text(need)] == "success"
            for need in (needs if isinstance(needs, list) else [needs])
        )
        values = {"!cancelled()": "true"}
        values |= {f"needs.{job}.result": f"'{end}'" for job, end in results.items()}
        values |= {f"needs.plan.outputs.{k}": f"'{v}'" for k, v in plan.items()}
        values |= {
            "github.event_name": f"'{event}'",
            "github.repository": "'LedFx/LedFx'",
        }
        # Longest first: needs.plan.outputs.ui isn't the start of another name.
        for expression in sorted(values, key=len, reverse=True):
            condition = condition.replace(expression, values[expression])
        assert "github." not in condition and "needs." not in condition, condition
        # What is left are texts, ==, !=, &&, || and brackets, as in jq.
        as_jq = condition.replace("&&", " and ").replace("||", " or ").replace("'", '"')
        answer = subprocess.run(
            ["jq", "-n", as_jq], capture_output=True, text=True, check=True
        )
        starts = starts and answer.stdout.strip() == "true"
        results[name] = "success" if starts else "skipped"
    return results


def ci_passed(
    plan: dict[str, str], event: str, results: dict[str, str], *, a_pr: bool
) -> tuple[bool, str]:
    """Whether the first step of "CI passed" lets these results through."""
    steps = steps_for(path(workflow("ci.yml"), "jobs", "ci-passed"))
    step = next(step for step in steps if step.get("id") == "as-planned")
    none: dict[str, str] = {}
    needs = {
        name: {"result": result, "outputs": plan if name == "plan" else none}
        for name, result in results.items()
    }
    done = subprocess.run(
        ["bash", "-e", "-c", text(step["run"])],
        env=os.environ
        | {
            "NEEDS": json.dumps(needs),
            "EVENT": event,
            "REPO": "LedFx/LedFx",
            "MACOS_MAY_BE_MISSING": str(a_pr).lower(),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize(
    ("release_pr", "draft", "runs"),
    [
        (True, True, False),
        (True, False, True),
        (False, True, True),
        (False, False, True),
    ],
)
def test_only_the_release_pr_waits_until_it_is_ready(
    release_pr: bool, draft: bool, runs: bool
) -> None:
    """Whatever the event is. GitHub looks for a required check only in the newest run
    on a commit, so marking another PR ready has to run "CI passed" again."""
    config = workflow("ci.yml")
    condition = text(path(config, "jobs", "plan", "if"))
    values = {
        "!startsWith(github.head_ref, 'release-please--')": not release_pr,
        "!github.event.pull_request.draft": not draft,
    }
    either = condition.split("||")
    assert {part.strip() for part in either} == set(values)
    assert any(values[part.strip()] for part in either) is runs
    assert "ready_for_review" in str(path(config, "on", "pull_request", "types"))
    assert "github.event.action" not in str(config)


MACOS_JOBS = {"test-macos", "frozen-macos", "smoke-macos"}


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("event", "files", "queue"),
    [
        pytest.param("workflow_dispatch", (), "", id="everything"),
        pytest.param("merge_group", (), "", id="merge queue"),
        pytest.param("push", (), "success", id="main after the queue"),
        pytest.param("push", (), "", id="main past the queue"),
        pytest.param("schedule", (), "", id="nightly"),
        pytest.param("pull_request", (".github/workflows/ci.yml",), "", id="PR: CI"),
        pytest.param("pull_request", ("ledfx/core.py",), "", id="PR: core"),
        pytest.param("pull_request", ("ledfx/mac_tray.py",), "", id="PR: macOS"),
        pytest.param("pull_request", ("ui/src/main.ts",), "", id="PR: web UI"),
        pytest.param(
            "pull_request",
            (".github/scripts/check_setup.ps1",),
            "",
            id="PR: a check of the Windows app",
        ),
        pytest.param("pull_request", ("docs/index.rst",), "", id="PR: docs"),
    ],
)
def test_ci_passed_needs_every_planned_job(
    tmp_path: Path, event: str, files: tuple[str, ...], queue: str
) -> None:
    a_pr = event == "pull_request"
    plan = planned(
        tmp_path, event, head_ref="fix/x" if a_pr else "", files=files, queue=queue
    )
    results = results_of(plan, event)
    passed, report = ci_passed(plan, event, results, a_pr=a_pr)
    assert passed, report

    other = {"success": "skipped", "skipped": "success"}
    wrong = [(name, "abandoned") for name in results]
    for name in MACOS_JOBS:
        wrong += [(name, end) for end in ("failure", "cancelled", other[results[name]])]
    # One at a time: the exit code doesn't say which job it was.
    let_through = {
        (name, end)
        for name, end in wrong
        if ci_passed(plan, event, results | {name: end}, a_pr=a_pr)[0]
    }
    no_mac = {(name, "abandoned") for name in MACOS_JOBS}
    assert let_through == (no_mac if a_pr else set())


@needs_jq
@on_linux
def test_only_a_pr_passes_without_a_mac(tmp_path: Path) -> None:
    plan = planned(tmp_path, "workflow_dispatch")
    results = results_of(plan, "workflow_dispatch")
    no_mac = {"frozen-macos": "abandoned", "smoke-macos": "skipped"}
    for a_pr in (True, False):
        event = "pull_request" if a_pr else "workflow_dispatch"
        passed, report = ci_passed(plan, event, results | no_mac, a_pr=a_pr)
        assert passed is a_pr, report
    # A failed plan has no outputs, so nothing looks planned.
    nothing = dict.fromkeys(results, "skipped") | {"plan": "failure"}
    passed, report = ci_passed({}, "pull_request", nothing, a_pr=True)
    assert not passed, report


@needs_jq
@on_linux
@pytest.mark.parametrize(
    ("conclusion", "runner", "passes"),
    [
        pytest.param("success", "GitHub Actions 1", True, id="passed"),
        pytest.param("cancelled", "", True, id="no runner either"),
        pytest.param("failure", "GitHub Actions 1", False, id="failed"),
        pytest.param("cancelled", "GitHub Actions 1", False, id="cancelled at work"),
    ],
)
def test_a_job_without_a_runner_does_not_hide_one_that_failed(
    tmp_path: Path, conclusion: str, runner: str, passes: bool
) -> None:
    steps = steps_for(path(workflow("ci.yml"), "jobs", "ci-passed"))
    step = next(step for step in steps if step.get("id") == "beside-no-runner")
    jobs = [
        {"name": "Frozen build (macOS arm64)", "conclusion": "cancelled"},
        {"name": "Frozen build (macOS Intel)", "conclusion": conclusion},
        {"name": "CI passed", "conclusion": None},
    ]
    jobs = [job | {"runner_name": ""} for job in jobs]
    jobs[1]["runner_name"] = runner

    result = subprocess.run(
        ["bash", "-e", "-c", text(step["run"])],
        env=github_answers(tmp_path, {"jobs": jobs})
        | {"REPO": "LedFx/LedFx", "RUN_ID": "1"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode == 0) is passes, result.stdout + result.stderr
    assert ("macOS Intel" in result.stdout) is not passes
    assert "macOS arm64" not in result.stdout


def test_the_mac_app_has_the_same_name_in_every_release() -> None:
    """A new one takes the old one's place, and login items go on finding it."""
    jobs = path(workflow("ci.yml"), "jobs")
    for job in ("frozen-macos", "smoke-macos"):
        commands = " ".join(str(step.get("run")) for step in steps_for(path(jobs, job)))
        assert set(re.findall(r"[^\s\"/]+\.app\b", commands)) == {"LedFx.app"}


@on_linux
def test_the_release_gets_checksums_of_every_archive_before_it_is_frozen(
    tmp_path: Path,
) -> None:
    steps = steps_for(path(workflow("ci.yml"), "jobs", "publish-release"))
    step = next(step for step in steps if "SHA256SUMS" in str(step.get("env")))
    prepare = next(step for step in steps if step.get("id") == "prepare")
    assert steps.index(step) < steps.index(prepare)
    config = mapping(tomllib.loads((ROOT / "pyproject.toml").read_text()))
    assets = path(config, "tool", "release-ci", "assets")
    assert isinstance(assets, list)
    names = [text(name).format(tag_version="3.0.0") for name in assets]
    checksums = text(path(step, "env", "CHECKSUMS")).replace(
        "${{ needs.plan.outputs.version }}", "3.0.0"
    )
    archives = [name for name in names if name != checksums]
    assert len(archives) == len(names) - 1
    release = tmp_path / text(step["working-directory"])
    release.mkdir()
    for name in archives:
        (release / name).write_text(name)

    subprocess.run(
        ["bash", "-e", "-c", text(step["run"])],
        cwd=release,
        env=os.environ | {"CHECKSUMS": checksums, "RUNNER_TEMP": str(tmp_path)},
        check=True,
    )

    listed = [
        line.split()[1] for line in (release / checksums).read_text().splitlines()
    ]
    assert sorted(listed) == sorted(archives)
    subprocess.run(["sha256sum", "--check", checksums], cwd=release, check=True)


def test_upload_sidecars_leave_frozen_inputs_unchanged(tmp_path: Path) -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    match = re.search(
        r"(?m)^      - name: Stage verified distributions for PyPI\n"
        r"(?:(?:^        .*\n)|(?:^\n))*?^        run: \|\n"
        r"((?:^          .*\n|^\n)+)",
        workflow,
    )
    assert match is not None, "The uploader needs a separate verified input copy"
    stage = workflow.split("      - name: Stage verified distributions for PyPI\n", 1)[
        1
    ].split("\n      - ", 1)[0]
    assert "if: steps.upload.outputs.pypi_upload == 'true'" in stage
    assert "working-directory: ${{ github.workspace }}" in stage
    assert workflow.index("phase: check-upload") < workflow.index(
        "Stage verified distributions for PyPI"
    )
    uploader = workflow.split("uses: pypa/gh-action-pypi-publish@", 1)[1].split(
        "\n      - ", 1
    )[0]
    assert "packages-dir: pypi-dist/" in uploader
    script = textwrap.dedent(match.group(1))
    bash = "bash"
    if sys.platform == "win32":
        # The Windows PATH may resolve bash to the WSL launcher instead.
        git = shutil.which("git")
        assert git is not None, "Git for Windows is required for workflow tests"
        git_bash = next(
            (
                parent / "bin" / "bash.exe"
                for parent in Path(git).resolve().parents
                if (parent / "bin" / "bash.exe").is_file()
            ),
            None,
        )
        assert git_bash is not None, "Git for Windows Bash was not found"
        bash = str(git_bash)
    original = tmp_path / "dist"
    original.mkdir()
    frozen = {
        "example-1.0-py3-none-any.whl": b"tested wheel",
        "example-1.0.tar.gz": b"tested sdist",
    }
    for name, data in frozen.items():
        (original / name).write_bytes(data)
    result = subprocess.run(
        [bash, "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_WORKSPACE": str(tmp_path)},
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    staging = tmp_path / "pypi-dist"
    assert {p.name: p.read_bytes() for p in staging.iterdir()} == frozen
    for name in frozen:
        (staging / (name + ".publish.attestation")).write_bytes(
            b"generated PyPI sidecar"
        )
    assert {p.name: p.read_bytes() for p in original.iterdir()} == frozen
    before_retry = {p.name: p.read_bytes() for p in staging.iterdir()}
    retry = subprocess.run(
        [bash, "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_WORKSPACE": str(tmp_path)},
        capture_output=True,
        check=False,
    )
    assert retry.returncode != 0
    assert {p.name: p.read_bytes() for p in staging.iterdir()} == before_retry
    assert {p.name: p.read_bytes() for p in original.iterdir()} == frozen
