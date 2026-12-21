"""Lets go of the aiohttp applications of finished tests."""

from aiohttp import web_app


def forget_finished_apps() -> None:
    """Empty aiohttp's cache of handlers wrapped in their middlewares.

    It holds the applications of its last 1024 entries, and through them each
    test's whole fake core. The suite's heap grew to millions of objects that
    way, and a full garbage collection stopped every thread for 2 to 4 seconds:
    longer than a test waits for an output to open or close."""
    web_app._cached_build_middleware.cache_clear()
