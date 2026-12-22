"""runs_in_container, for the details that a user copies into a report."""

from pathlib import Path

import pytest

from ledfx import utils

MARKERS = utils.CONTAINER_MARKERS


def test_docker_and_podman_each_have_a_file_of_their_own() -> None:
    assert MARKERS == ("/.dockerenv", "/run/.containerenv")


@pytest.fixture(autouse=True)
def outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No sign of a container, also when the tests run in one."""
    marker = tmp_path / ".dockerenv"
    monkeypatch.setattr(utils, "CONTAINER_MARKERS", (str(marker),))
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    return marker


def test_no_sign_of_a_container() -> None:
    assert utils.runs_in_container() is False


def test_a_file_that_a_container_has(outside: Path) -> None:
    outside.touch()
    assert utils.runs_in_container() is True


def test_kubernetes_sets_a_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.96.0.1")
    assert utils.runs_in_container() is True


def test_a_marker_that_cannot_be_looked_at_is_no_sign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looking at it is refused: the answer is "no container", not an error."""
    closed = tmp_path / "closed"
    closed.mkdir()
    monkeypatch.setattr(utils, "CONTAINER_MARKERS", (str(closed / ".dockerenv"),))
    closed.chmod(0)
    try:
        assert utils.runs_in_container() is False
    finally:
        closed.chmod(0o700)
