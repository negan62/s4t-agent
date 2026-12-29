"""Look for evidence about unknown results. This only reads, and never repeats a write."""

import asyncio
from collections.abc import Sequence

from s4t_agent.fleet.results import BoardResult, FleetResult, Outcome
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import IotronicError
from s4t_agent.iotronic.models import Action, CallRecord

LONG_RUNNING = (Action.START, Action.STOP, Action.RESTART)
STATUS_SECONDS = 5.0


async def follow_up(
    client: IotronicClient,
    result: FleetResult,
    action: Action,
    plugin: str,
    newest_before: CallRecord | None,
    *,
    wait_seconds: float = 10,
    pause: float = 1,
) -> FleetResult:
    """Turn unknown into succeeded or failed where IoTronic's call history proves it.

    It counts as proof only if, since `newest_before`, the history has exactly one call of this
    action on this board, and that call has a final result. The history doesn't name the plugin or
    the caller. If another program does the same action on the same board at the same time, there
    are normally two calls, and the result stays unknown.
    """
    after = newest_before.uuid if newest_before else None
    end = asyncio.get_running_loop().time() + wait_seconds
    found = {item.board_id: item for item in result.results}
    while True:
        unknown = [item for item in found.values() if item.outcome is Outcome.UNKNOWN]
        if not unknown:
            break
        try:
            calls = [call for call in await client.list_calls(after) if call.action == action]
            for item in unknown:
                found[item.board_id] = await _judge(client, item, calls)
        except IotronicError:
            pass  # no evidence this time
        # A slow plugin can still finish, so look again for a short while.
        if asyncio.get_running_loop().time() + pause > end:
            break
        await asyncio.sleep(pause)
    if action in LONG_RUNNING:
        states = await asyncio.gather(*(_add_state(client, i, plugin) for i in found.values()))
        found = {item.board_id: item for item in states}
    return result.model_copy(update={"results": tuple(found.values())})


async def _judge(
    client: IotronicClient, item: BoardResult, calls: Sequence[CallRecord]
) -> BoardResult:
    mine = [call for call in calls if call.destination_uuid == item.board_id]
    if len(mine) != 1 or mine[0].status != "COMPLETED":
        return item
    answers = [
        one
        for one in await client.get_call_results(mine[0].uuid)
        if one.board_uuid == item.board_id
    ]
    if len(answers) != 1:
        return item
    text = answers[0].message or ""
    match answers[0].result:
        case "SUCCESS" | "WARNING" as final:
            update = {
                "outcome": Outcome.SUCCEEDED,
                "reason": "Confirmed later by the call history",
                "output": text,
                "warning": final == "WARNING",
            }
        case "ERROR":
            update = {
                "outcome": Outcome.FAILED,
                "reason": f"Confirmed later by the call history: {text}",
            }
        case _:
            return item
    return item.model_copy(update=update)


async def _add_state(client: IotronicClient, item: BoardResult, plugin: str) -> BoardResult:
    """Say if the plugin runs now. It is a hint, because it may have run before too."""
    if item.outcome is not Outcome.UNKNOWN:
        return item
    try:
        async with asyncio.timeout(STATUS_SECONDS):
            state = await client.plugin_status(item.board_id, plugin)
    except (IotronicError, TimeoutError):
        return item
    return item.model_copy(update={"reason": f"{item.reason}. Plugin state now: {state}"})
