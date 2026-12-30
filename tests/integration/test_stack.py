"""Against the running lab. Start it with deploy/stack.py up, and copy .env.example to .env."""

import asyncio
from pathlib import Path

import pytest

from s4t_agent.config import Settings
from s4t_agent.fleet import FleetStatus, Limits, Outcome, run_plugin_action
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import (
    BoardExecutionError,
    InvalidRequest,
    NotAllowed,
    NotFound,
    OutcomeUnknown,
)
from s4t_agent.iotronic.models import Action, PluginState
from s4t_agent.policy import AuditLog, Gate, OperationStore, Policy
from s4t_agent.policy.approval import ApprovalDesk
from s4t_agent.tools import Toolbox

pytestmark = pytest.mark.integration
BOARD = "board-a1"


async def test_reads() -> None:
    async with IotronicClient(Settings()) as client:
        assert len(await client.list_boards()) == 4
        boards = await client.list_fleet_boards("fleet-b")
        assert {board.name for board in boards} == {"board-b1", "board-b2"}
        with pytest.raises(NotFound):
            await client.get_board("nowhere")


async def test_the_life_of_a_plugin() -> None:
    async with IotronicClient(Settings()) as client:
        await client.inject_plugin(BOARD, "heartbeat")
        await client.stop_plugin(BOARD, "heartbeat")
        assert (await client.start_plugin(BOARD, "heartbeat")).text == "STARTED"
        assert await client.plugin_status(BOARD, "heartbeat") is PluginState.ALIVE
        with pytest.raises(BoardExecutionError):
            await client.start_plugin(BOARD, "heartbeat")
        assert (await client.restart_plugin(BOARD, "heartbeat")).text == "REBOOTED"
        assert not (await client.stop_plugin(BOARD, "heartbeat")).warning
        assert (await client.stop_plugin(BOARD, "heartbeat")).warning
        assert await client.plugin_status(BOARD, "heartbeat") is PluginState.DEAD
        await client.remove_plugin(BOARD, "heartbeat")
        with pytest.raises(NotFound):
            await client.remove_plugin(BOARD, "heartbeat")


async def test_calls() -> None:
    async with IotronicClient(Settings()) as client:
        await client.inject_plugin(BOARD, "echo")
        result = await client.call_plugin(BOARD, "echo", {"message": "ciao"})
        assert result.text == "ECHO: ciao"
        with pytest.raises(InvalidRequest):
            await client.call_plugin(BOARD, "echo")


async def test_a_board_of_someone_else() -> None:
    async with IotronicClient(Settings()) as client:
        try:
            await client.get_board("board-foreign")
        except NotFound:
            pytest.skip("Run deploy/record_api.py once. It creates this board.")
        with pytest.raises(NotAllowed):
            await client.call_plugin("board-foreign", "echo", {"message": "ciao"})


async def test_a_call_that_we_gave_up_on_still_runs() -> None:
    impatient = Settings().model_copy(update={"board_timeout": 2.0})
    async with IotronicClient(impatient) as client:
        await client.inject_plugin(BOARD, "slow-echo")
        before = {call.uuid for call in await client.list_calls()}
        with pytest.raises(OutcomeUnknown):
            await client.call_plugin(BOARD, "slow-echo", {"message": "late", "seconds": 4})
        [call] = [call for call in await client.list_calls() if call.uuid not in before]
        assert call.status == "PENDING"
        await asyncio.sleep(4)
        assert (await client.get_call(call.uuid)).status == "COMPLETED"
        [result] = await client.get_call_results(call.uuid)
        assert result.message == "ECHO: late"


async def test_a_fleet_call_and_its_follow_up() -> None:
    async with IotronicClient(Settings()) as client:
        boards = await client.list_fleet_boards("fleet-b")
        injected = await run_plugin_action(client, boards, Action.INJECT, "slow-echo")
        assert injected.status is FleetStatus.COMPLETE
        call = {"message": "late", "seconds": 4}
        limits = Limits(board_seconds=2)
        for wait, outcome in ((0, Outcome.UNKNOWN), (10, Outcome.SUCCEEDED)):
            result = await run_plugin_action(
                client, boards, Action.CALL, "slow-echo", call, limits, follow_up_seconds=wait
            )
            assert [one.outcome for one in result.results] == [outcome, outcome]
            await asyncio.sleep(3)


async def test_a_tool_call_needs_a_human(tmp_path: Path) -> None:
    store, audit = OperationStore(tmp_path), AuditLog(tmp_path)
    async with IotronicClient(Settings()) as client:
        gate = Gate(client, Policy.load(Path("policy.toml")), store, audit, requested_by="test")
        tools, desk = Toolbox(client, gate), ApprovalDesk(store, audit, human="tester")

        async def do(name: str, **wanted: object) -> str:
            proposed = await tools.run(name, {"fleet": "fleet-a", **wanted})
            asked = {"operation_id": proposed.data["operation_id"]}
            assert (await tools.run("run_approved_operation", asked)).error == "Refused"
            desk.approve(desk.plan_to_decide(asked["operation_id"]))
            done = await tools.run("run_approved_operation", asked)
            assert (await tools.run("run_approved_operation", asked)).error == "Refused"
            return str(done.data["status"])

        assert await do("inject_plugin", plugin="heartbeat") == "complete"
        assert await do("restart_plugin", plugin="heartbeat") == "complete"
        asked = {"board": BOARD, "plugin": "heartbeat"}
        assert (await tools.run("get_plugin_status", asked)).data == {"state": "ALIVE"}
        assert await do("remove_plugin", plugin="heartbeat") == "complete"
