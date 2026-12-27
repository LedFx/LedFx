"""Keeps what every test shares away from the garbage collector."""

import gc


def freeze_modules_and_tests() -> None:
    """They are some two million objects, and stay until the run ends. Each full
    collection would look at all of them again."""
    gc.unfreeze()
    gc.collect()
    gc.freeze()
    # With little left to look at, Python makes full collections far more often. A
    # test makes tens of thousands of objects, most of them mocks.
    gc.set_threshold(5_000)
