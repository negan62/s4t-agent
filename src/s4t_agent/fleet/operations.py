"""Plugin operations on a whole fleet. IoTronic has no such call, so we call each board."""

from collections.abc import Mapping, Sequence
from typing import Any

from s4t_agent.fleet.executor import Limits, run_on_boards
from s4t_agent.fleet.follow_up import follow_up
from s4t_agent.fleet.results import FleetResult
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.models import Action, Board, PluginResult, SendMark


async def run_plugin_action(
    client: IotronicClient,
    boards: Sequence[Board],
    action: Action,
    plugin: str,
    parameters: Mapping[str, Any] | None = None,
    limits: Limits | None = None,
    *,
    follow_up_seconds: float = 10,
) -> FleetResult:
    """Do one action on every board, then look for proof about unknown results.

    An IotronicError from here means that nothing was sent to any board.
    """
    before = await client.newest_call()

    async def operation(board: Board, mark: SendMark) -> PluginResult:
        return await client.execute(action, board.uuid, plugin, parameters, mark=mark)

    result = await run_on_boards(f"{action} of {plugin}", boards, operation, limits)
    return await follow_up(client, result, action, plugin, before, wait_seconds=follow_up_seconds)
