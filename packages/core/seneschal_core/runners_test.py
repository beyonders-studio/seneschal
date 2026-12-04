"""Each started runner reports how long since it came round, and keeps
reporting once its task has ended."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from seneschal_core import runners
from seneschal_core.runners import Runner

LOOP = Runner("loop", stale_after=90.0)


@pytest.fixture(autouse=True)
def forgotten() -> Iterator[None]:
    yield
    runners.forget(LOOP)


def _since(runner: Runner) -> float | None:
    return next((seconds for each, seconds in runners.seconds_since_pass() if each == runner), None)


async def test_a_runner_the_app_did_not_start_records_nothing():
    LOOP.tick()

    assert _since(LOOP) is None


async def test_a_started_runner_counts_from_its_start_and_from_each_tick(
    monkeypatch: pytest.MonkeyPatch,
):
    clock = iter([100.0, 130.0, 160.0, 175.0])
    monkeypatch.setattr(runners, "monotonic", lambda: next(clock))
    stop = asyncio.Event()

    async def loop() -> None:
        await stop.wait()

    task = runners.start(LOOP, loop())
    assert _since(LOOP) == 30.0

    LOOP.tick()
    assert _since(LOOP) == 15.0
    stop.set()
    await task
    assert task.get_name() == "loop"


async def test_a_runner_whose_task_ended_keeps_growing_until_forgotten(
    monkeypatch: pytest.MonkeyPatch,
):
    async def died() -> None:
        raise RuntimeError("wedged")

    task = runners.start(LOOP, died())
    with pytest.raises(RuntimeError):
        await task
    first = _since(LOOP)
    assert first is not None

    later = runners.monotonic() + 600
    monkeypatch.setattr(runners, "monotonic", lambda: later)
    second = _since(LOOP)
    assert second is not None and second > first + 599

    runners.forget(LOOP)
    assert _since(LOOP) is None
