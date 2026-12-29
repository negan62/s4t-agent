"""Unknown results change only when the call history proves something."""

import asyncio
from typing import Any

import httpx
import pytest
from fake_api import BOARD_IDS, FakeApi, load, recorded

from s4t_agent.fleet import BoardResult, FleetResult, Limits, Outcome, run_plugin_action
from s4t_agent.fleet.follow_up import follow_up
from s4t_agent.iotronic.models import Action, Board, SendMark

BOARD = Board(uuid=BOARD_IDS["board-a1"], name="board-a1", status="online")
LATE = load("client_timeout")
DONE = LATE["history_later"][0]


def history(*calls: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"requests": list(calls)})


def results(result: str, message: str = "") -> httpx.Response:
    return httpx.Response(
        200,
        json={"results": [DONE["results"][0] | {"result": result, "message": message}]},
    )


def unknown() -> FleetResult:
    item = BoardResult(
        board_id=BOARD.uuid, board=BOARD.name, outcome=Outcome.UNKNOWN, reason="no answer"
    )
    return FleetResult(what="test", results=(item,))


async def judge(api: FakeApi, action: Action = Action.CALL) -> BoardResult:
    async with api.client() as client:
        result = await follow_up(client, unknown(), action, "echo", None, wait_seconds=0)
    return result.results[0]


@pytest.mark.parametrize(
    ("final", "outcome", "warning"),
    [
        ("SUCCESS", Outcome.SUCCEEDED, False),
        ("WARNING", Outcome.SUCCEEDED, True),
        ("ERROR", Outcome.FAILED, False),
        ("SOMETHING NEW", Outcome.UNKNOWN, False),
    ],
)
async def test_one_finished_call_is_proof(final: str, outcome: Outcome, warning: bool) -> None:
    found = await judge(FakeApi(history(DONE["request"]), results(final, "text")))
    assert (found.outcome, found.warning) == (outcome, warning)


@pytest.mark.parametrize(
    "calls",
    [
        [],
        [LATE["history"][0]["request"]],  # still PENDING
        [DONE["request"], DONE["request"] | {"uuid": "another"}],
        [DONE["request"] | {"action": "PluginStart"}],
        [DONE["request"] | {"destination_uuid": BOARD_IDS["board-b1"]}],
    ],
    ids=["nothing", "pending", "two calls", "another action", "another board"],
)
async def test_anything_else_stays_unknown(calls: list[dict[str, Any]]) -> None:
    found = await judge(FakeApi(history(*calls)))
    assert found.outcome is Outcome.UNKNOWN


async def test_a_broken_history_stays_unknown() -> None:
    found = await judge(FakeApi(httpx.Response(403)))
    assert found.outcome is Outcome.UNKNOWN


async def test_plugin_state_is_only_a_hint() -> None:
    found = await judge(FakeApi(history(), recorded("status_running")), Action.START)
    assert found.outcome is Outcome.UNKNOWN
    assert found.reason.endswith("Plugin state now: ALIVE")


async def test_confirmed_results_cause_no_requests() -> None:
    sure = unknown().results[0].model_copy(update={"outcome": Outcome.SUCCEEDED})
    api = FakeApi()
    async with api.client() as client:
        before = FleetResult(what="test", results=(sure,))
        assert await follow_up(client, before, Action.CALL, "echo", None) == before


async def test_the_whole_way_from_timeout_to_proof() -> None:
    api = FakeApi(
        history(DONE["request"] | {"uuid": "older"}),  # the newest call before we start
        httpx.ReadTimeout,
        history(LATE["history"][0]["request"]),
        history(DONE["request"]),
        results("SUCCESS", "ECHO: late"),
    )
    async with api.client() as client:
        result = await run_plugin_action(client, [BOARD], Action.CALL, "echo", {"message": "late"})
    [found] = result.results
    assert (found.outcome, found.output) == (Outcome.SUCCEEDED, "ECHO: late")
    assert api.requests[2].url.params["marker"] == "older"
    assert [r.method for r in api.requests].count("POST") == 1


async def test_a_write_cancelled_in_flight_is_marked_as_sent() -> None:
    class Slow(FakeApi):
        async def handle(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and "plugins" in request.url.path:
                await asyncio.Event().wait()
            return self(request)

    api = Slow(history(), history())
    mark = SendMark()
    async with api.client(api.handle) as client:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await client.execute(Action.CALL, "board-a1", "echo", mark=mark)
        assert mark.sent
        limits = Limits(board_seconds=0.05)
        result = await run_plugin_action(
            client, [BOARD], Action.CALL, "echo", limits=limits, follow_up_seconds=0
        )
    assert result.results[0].outcome is Outcome.UNKNOWN


async def test_a_write_without_connection_is_not_marked_as_sent() -> None:
    api, mark = FakeApi(httpx.ConnectError), SendMark()
    async with api.client() as client:
        with pytest.raises(Exception, match="was not sent"):
            await client.execute(Action.CALL, "board-a1", "echo", mark=mark)
    assert not mark.sent
