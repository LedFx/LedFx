"""FakeLoop stands in for the event loop in tests that run callbacks by
hand: it must keep the promises callers rely on."""

from tests.test_utilities.fake_loop import DroppedTask, FakeLoop


async def do_nothing() -> None:
    pass


def test_a_dropped_task_finishes_cancelled() -> None:
    # A caller that keeps a task until it finishes (an output supervisor's
    # runner) must hear that it did, or it waits for it for ever.
    loop = FakeLoop()
    finished: list[DroppedTask] = []
    task = loop.create_task(do_nothing())
    task.add_done_callback(finished.append)
    loop.run_ready()
    assert finished == [task]
    assert task.done() and task.cancelled()
