"""Every board gets one honest result, whatever happens."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from s4t_agent.fleet import FleetResult, FleetStatus, Limits, Outcome, run_on_boards
from s4t_agent.iotronic.errors import (
    BoardExecutionError,
    BoardOffline,
    InvalidRequest,
    NotAllowed,
    NotFound,
    OutcomeUnknown,
    ServiceUnavailable,
)
from s4t_agent.iotronic.models import Action, Board, PluginResult, SendMark


def board(name: str) -> Board:
    return Board(uuid=f"id-{name}", name=name, status="online")


def answer(target: Board, warning: bool = False) -> PluginResult:
    return PluginResult(
        board_id=target.uuid, plugin="echo", action=Action.CALL, text="hi", warning=warning
    )


async def good(target: Board, mark: SendMark) -> PluginResult:
    mark.sent = True
    await asyncio.sleep(0)
    return answer(target)


async def stuck_after_sending(target: Board, mark: SendMark) -> PluginResult:
    mark.sent = True
    await asyncio.Event().wait()
    raise AssertionError


async def stuck_before_sending(target: Board, mark: SendMark) -> PluginResult:
    await asyncio.Event().wait()
    raise AssertionError


async def bug_after_sending(target: Board, mark: SendMark) -> PluginResult:
    mark.sent = True
    raise KeyError("bug")


async def bug_before_sending(target: Board, mark: SendMark) -> PluginResult:
    raise KeyError("bug")


def failing(error: Exception) -> Callable[[Board, SendMark], Awaitable[PluginResult]]:
    async def operation(target: Board, mark: SendMark) -> PluginResult:
        raise error

    return operation


CASES = {
    "good": (good, Outcome.SUCCEEDED),
    "offline": (failing(BoardOffline("off")), Outcome.OFFLINE),
    "board error": (failing(BoardExecutionError("no")), Outcome.FAILED),
    "not allowed": (failing(NotAllowed("no")), Outcome.FAILED),
    "not found": (failing(NotFound("no")), Outcome.FAILED),
    "invalid": (failing(InvalidRequest("no")), Outcome.FAILED),
    "doubt": (failing(OutcomeUnknown("?")), Outcome.UNKNOWN),
    "no connection": (failing(ServiceUnavailable("no")), Outcome.NOT_ATTEMPTED),
    "stuck after": (stuck_after_sending, Outcome.UNKNOWN),
    "stuck before": (stuck_before_sending, Outcome.NOT_ATTEMPTED),
    "bug after": (bug_after_sending, Outcome.UNKNOWN),
    "bug before": (bug_before_sending, Outcome.NOT_ATTEMPTED),
}


async def run_cases(names: list[str], limits: Limits) -> FleetResult:
    boards = [board(f"{number}:{name}") for number, name in enumerate(names)]

    async def operation(target: Board, mark: SendMark) -> PluginResult:
        return await CASES[target.name.split(":")[1]][0](target, mark)

    return await run_on_boards("test", boards, operation, limits)


async def test_every_case_side_by_side() -> None:
    result = await run_cases(list(CASES), Limits(board_seconds=0.05))
    assert [r.outcome for r in result.results] == [outcome for _, outcome in CASES.values()]
    assert result.status is FleetStatus.PARTIAL


@settings(deadline=None, max_examples=60)
@given(
    names=st.lists(st.sampled_from(sorted(CASES)), max_size=12),
    concurrency=st.integers(1, 4),
    board_ms=st.integers(1, 8),
    total_ms=st.integers(1, 12),
)
def test_results_always_cover_exactly_the_requested_boards(
    names: list[str], concurrency: int, board_ms: int, total_ms: int
) -> None:
    result = asyncio.run(run_cases(names, Limits(concurrency, board_ms / 1000, total_ms / 1000)))
    assert [r.board for r in result.results] == [f"{n}:{name}" for n, name in enumerate(names)]
    assert sum(result.counts.values()) == len(names)
    for name, one in zip(names, result.results, strict=True):
        # Time can run out first, but never turns into another claim.
        assert one.outcome in {CASES[name][1], Outcome.UNKNOWN, Outcome.NOT_ATTEMPTED}
        if one.outcome is Outcome.SUCCEEDED:
            assert name == "good"


async def test_deadline_separates_sent_from_not_sent() -> None:
    limits = Limits(concurrency=2, board_seconds=60, total_seconds=0.05)
    result = await run_cases(["stuck after"] * 5, limits)
    expected = [Outcome.UNKNOWN] * 2 + [Outcome.NOT_ATTEMPTED] * 3
    assert [r.outcome for r in result.results] == expected


async def test_concurrency_limit() -> None:
    running = most = 0

    async def operation(target: Board, mark: SendMark) -> PluginResult:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.001)
        running -= 1
        return answer(target)

    boards = [board(str(n)) for n in range(20)]
    result = await run_on_boards("test", boards, operation, Limits(concurrency=3))
    assert most == 3
    assert result.status is FleetStatus.COMPLETE


async def test_a_board_named_twice_gets_one_write() -> None:
    calls: list[str] = []

    async def operation(target: Board, mark: SendMark) -> PluginResult:
        calls.append(target.uuid)
        return answer(target)

    result = await run_on_boards("test", [board("a"), board("a")], operation)
    assert calls == ["id-a"]
    assert len(result.results) == 1


async def test_empty_fleet() -> None:
    result = await run_cases([], Limits())
    assert result.status is FleetStatus.NONE
    assert result.summary() == "test: there are no boards."


async def test_all_offline() -> None:
    result = await run_cases(["offline", "offline"], Limits())
    assert result.status is FleetStatus.NONE
    assert "0 of 2 boards succeeded" in result.summary()
    assert "Offline, nothing sent: 0:offline, 1:offline." in result.summary()


async def test_summary_names_every_board_that_did_not_succeed() -> None:
    result = await run_cases(list(CASES), Limits(board_seconds=0.05))
    summary = result.summary()
    for one in result.results:
        assert (one.board in summary) is (one.outcome is not Outcome.SUCCEEDED)


async def test_a_warning_is_shown() -> None:
    async def operation(target: Board, mark: SendMark) -> PluginResult:
        return answer(target, warning=True)

    result = await run_on_boards("test", [board("a")], operation)
    assert "Succeeded with a warning: a." in result.summary()


def test_limits_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        Limits(concurrency=0)
