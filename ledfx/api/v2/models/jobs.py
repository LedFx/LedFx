"""A job: work that goes on after the request that started it."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

from ledfx.api.v2.core.problem import Problem
from ledfx.configuration.fields import JobId
from ledfx.launchpad_discovery import FoundLaunchpad
from ledfx.lifx_discovery import FoundLIFX
from ledfx.mdns_manager import FoundWLED
from ledfx.openrgb_discovery import FoundOpenRGB

JobKind = Literal[
    "discover-wled", "discover-lifx", "discover-launchpad", "discover-openrgb"
]
JobStatus = Literal["running", "succeeded", "failed", "cancelled"]

FoundDevice = Annotated[
    FoundWLED | FoundLIFX | FoundLaunchpad | FoundOpenRGB,
    Field(discriminator="type"),
]


# A dataclass, not a model: a running job's result is the list its work appends
# to, and a model would copy it.
@dataclass
class Job:
    """Work that goes on after the request that started it. result holds what
    a search has found so far; it is null for a job that finds nothing by
    design. problem says why a failed job failed."""

    id: JobId
    kind: JobKind
    status: JobStatus
    result: Sequence[FoundDevice] | None
    problem: Problem | None
