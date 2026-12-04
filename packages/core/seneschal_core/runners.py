"""When each of an app's background runners last came round, for the metrics
scrape (``seneschal_core.metrics``).

A runner is a loop an app's lifespan starts as an asyncio task, such as the
job worker (:mod:`seneschal_core.jobs`). Nothing outside the process notices
when one stops: the API keeps answering while its work stops being done. So
each runner records each time it comes round (:meth:`Runner.tick`): at the
start of every pass, and of every organization's turn within one, so that a
pass over many organizations never looks like a wedged one. The scrape reports,
for each runner the app started (:func:`start`), the seconds since then and
the bound past which that counts as wedged (:attr:`Runner.stale_after`), and
an alert compares the two. A runner whose task ended is still reported, its
seconds growing.

Readiness does not read this: a pod whose runner is behind still serves its
requests, and taking it out of rotation would not bring the runner back.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass
from time import monotonic
from typing import Any


@dataclass(frozen=True)
class Runner:
    """A background loop, as the metrics name it: a short, stable name, and
    how long it may go without coming round before it counts as wedged, in
    seconds: its longest idle wait and its longest turn, with room to spare."""

    name: str
    stale_after: float

    def tick(self) -> None:
        """Record that the runner came round. Nothing is recorded for a runner
        the app did not start, such as one a test drives directly."""
        if self.name in _last_pass:
            _last_pass[self.name] = (self, monotonic())


#: Each started runner, by name, and the monotonic reading at its last pass.
_last_pass: dict[str, tuple[Runner, float]] = {}


def start(runner: Runner, loop: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
    """Run ``loop`` as a task, reported as ``runner``. Its first pass counts
    from now."""
    _last_pass[runner.name] = (runner, monotonic())
    return asyncio.create_task(loop, name=runner.name)


def forget(*runners: Runner) -> None:
    """Stop reporting ``runners``, once the app has stopped them."""
    for runner in runners:
        _last_pass.pop(runner.name, None)


def seconds_since_pass() -> list[tuple[Runner, float]]:
    """Each started runner and the seconds since it last came round."""
    now = monotonic()
    return [(runner, now - beat) for runner, beat in _last_pass.values()]
