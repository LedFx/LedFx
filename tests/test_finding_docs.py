"""docs/devices/finding_devices.md says what the device classes say."""

from tests.test_utilities.finding_docs import PAGE, with_table


def test_the_table_is_up_to_date() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert with_table(page) == page, (
        "run `uv run python -m tests.test_utilities.finding_docs`"
    )
