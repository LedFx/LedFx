"""A job: work that goes on after the request that started it."""

from dataclasses import dataclass
from typing import Literal

from ledfx.api.v2.core.problem import Problem
from ledfx.configuration.fields import JobId
from ledfx.mdns_manager import FoundWLED

JobKind = Literal["discover-wled"]
JobStatus = Literal["running", "succeeded", "failed", "cancelled"]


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
    result: list[FoundWLED] | None
    problem: Problem | None
