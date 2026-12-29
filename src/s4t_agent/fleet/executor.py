"""Run one operation on many boards, and account for every board."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from s4t_agent.fleet.results import BoardResult, FleetResult, Outcome
from s4t_agent.iotronic.errors import (
    BoardOffline,
    IotronicError,
    OutcomeUnknown,
    ServiceUnavailable,
)
from s4t_agent.iotronic.models import Board, PluginResult, SendMark

type Operation = Callable[[Board, SendMark], Awaitable[PluginResult]]


@dataclass(frozen=True)
class Limits:
    concurrency: int = 10
    # IoTronic waits up to 120 seconds for a board, so a shorter limit gives more unknown results.
    board_seconds: float = 130
    total_seconds: float = 300

    def __post_init__(self) -> None:
        if self.concurrency < 1 or self.board_seconds <= 0 or self.total_seconds <= 0:
            raise ValueError("Limits must be positive")


async def run_on_boards(
    what: str, boards: Sequence[Board], operation: Operation, limits: Limits | None = None
) -> FleetResult:
    """Return exactly one result per board, whatever happens to the others."""
    limits = limits or Limits()
    wanted = list({board.uuid: board for board in boards}.values())  # never write twice to one
    slots = asyncio.Semaphore(limits.concurrency)
    deadline = asyncio.get_running_loop().time() + limits.total_seconds
    results = await asyncio.gather(
        *(_run_on_board(board, operation, limits, slots, deadline) for board in wanted)
    )
    return FleetResult(what=what, results=tuple(results))


async def _run_on_board(
    board: Board,
    operation: Operation,
    limits: Limits,
    slots: asyncio.Semaphore,
    deadline: float,
) -> BoardResult:
    clock = asyncio.get_running_loop().time
    too_late = BoardResult(
        board_id=board.uuid,
        board=board.name,
        outcome=Outcome.NOT_ATTEMPTED,
        reason="The time for the whole fleet was over before its turn",
    )
    try:
        async with asyncio.timeout_at(deadline):
            await slots.acquire()
    except TimeoutError:
        return too_late
    try:
        if clock() >= deadline:
            return too_late
        started = time.monotonic()
        limit = min(deadline, clock() + limits.board_seconds)
        result = await _attempt(board, operation, limit)
        return result.model_copy(update={"seconds": round(time.monotonic() - started, 1)})
    finally:
        slots.release()


async def _attempt(board: Board, operation: Operation, limit: float) -> BoardResult:
    mark = SendMark()

    def result(outcome: Outcome, reason: str) -> BoardResult:
        return BoardResult(board_id=board.uuid, board=board.name, outcome=outcome, reason=reason)

    try:
        async with asyncio.timeout_at(limit):
            answer = await operation(board, mark)
    except TimeoutError:
        if mark.sent:
            return result(Outcome.UNKNOWN, "Sent, but no answer in time")
        return result(Outcome.NOT_ATTEMPTED, "Not sent in time")
    except BoardOffline as error:
        return result(Outcome.OFFLINE, str(error))
    except OutcomeUnknown as error:
        return result(Outcome.UNKNOWN, str(error))
    except ServiceUnavailable as error:
        return result(Outcome.NOT_ATTEMPTED, str(error))
    except IotronicError as error:
        return result(Outcome.FAILED, str(error))
    except Exception as error:  # a bug must not hide the other boards
        reason = f"Unexpected {type(error).__name__}"
        return result(Outcome.UNKNOWN if mark.sent else Outcome.NOT_ATTEMPTED, reason)
    return BoardResult(
        board_id=board.uuid,
        board=board.name,
        outcome=Outcome.SUCCEEDED,
        output=answer.text,
        warning=answer.warning,
    )
