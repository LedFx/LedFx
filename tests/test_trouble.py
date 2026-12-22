"""When a device or an integration stopped working, and why."""

from datetime import UTC, datetime, timedelta

from ledfx.trouble import Trouble, TroubleCode, trouble_after_failure


def test_a_first_failure_starts_now() -> None:
    before = datetime.now(UTC)
    trouble = trouble_after_failure(None, "No answer from 192.0.2.1")
    assert trouble.reason == "No answer from 192.0.2.1"
    assert before <= trouble.since <= datetime.now(UTC)
    assert trouble.since.utcoffset() == timedelta(0)


def test_a_repeated_failure_keeps_its_start_and_takes_the_latest_reason() -> None:
    since = datetime(2026, 12, 21, 3, 2, 11, tzinfo=UTC)
    first = Trouble("No answer from 192.0.2.1", since, TroubleCode.NO_ANSWER)
    lost = "The connection to 192.0.2.1 was lost"
    again = trouble_after_failure(first, lost, TroubleCode.LOST)
    assert again == Trouble(lost, since, TroubleCode.LOST)
    assert trouble_after_failure(first, lost) == Trouble(lost, since, None)
    assert first.reason == "No answer from 192.0.2.1"
