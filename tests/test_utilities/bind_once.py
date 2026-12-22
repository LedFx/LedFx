"""Read each v2 route's signature once in a test process.

mount_v2 reads those of all its routes, which takes CI's runners 60 ms, or 110
on Windows, and over a thousand tests mount it. LedFx mounts it once.
"""

import dataclasses

from ledfx.api.v2.core import app
from ledfx.api.v2.core.binding import BoundRoute, bind
from ledfx.api.v2.core.router import RouteSpec

# By the id of the route's spec, which the bound route keeps alive.
_bound: dict[int, BoundRoute] = {}


def bind_once(spec: RouteSpec) -> BoundRoute:
    if id(spec) not in _bound:
        _bound[id(spec)] = bind(spec)
    # A copy: link_locations changes it, by what else is mounted.
    return dataclasses.replace(_bound[id(spec)])


def install() -> None:
    """For every mount_v2 from now on. Tests of bind itself import it from
    binding, and get the real one."""
    app.bind = bind_once
