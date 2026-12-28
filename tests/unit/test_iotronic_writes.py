"""Writes: what we send, what we conclude, and that we never send twice."""

import json
from collections.abc import Awaitable, Callable

import httpx
import pytest
from fake_api import BOARD_IDS, Answer, FakeApi, load, recorded

from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import (
    BoardExecutionError,
    BoardOffline,
    InvalidRequest,
    IotronicError,
    NotAllowed,
    NotFound,
    OutcomeUnknown,
    ServiceUnavailable,
)
from s4t_agent.iotronic.models import PluginResult

Write = Callable[[IotronicClient], Awaitable[PluginResult]]
HELLO = {"message": "hello"}

WRITES: dict[str, Write] = {
    "inject": lambda c: c.inject_plugin("board-a1", "echo"),
    "remove": lambda c: c.remove_plugin("board-a1", "heartbeat"),
    "call": lambda c: c.call_plugin("board-a1", "echo", HELLO),
    "start": lambda c: c.start_plugin("board-a1", "heartbeat"),
    "stop": lambda c: c.stop_plugin("board-a1", "heartbeat"),
    "restart": lambda c: c.restart_plugin("board-a1", "heartbeat"),
}


def assert_sent_as_recorded(api: FakeApi, name: str) -> None:
    [sent] = api.requests
    expected = load(name)["request"]
    path = expected["path"]
    for board, board_id in BOARD_IDS.items():
        path = path.replace(f"/{board}/", f"/{board_id}/")
    assert (sent.method, sent.url.path) == (expected["method"], path)
    assert (json.loads(sent.content) if sent.content else None) == expected["body"]


@pytest.mark.parametrize(
    ("name", "write", "text", "warning"),
    [
        ("inject_echo", "inject", "PluginInject result: INJECTED", False),
        ("inject_again", "inject", "PluginInject result: UPDATED", False),
        ("remove_ok", "remove", "", False),
        ("call_ok", "call", "ECHO: hello", False),
        ("start_ok", "start", "STARTED", False),
        ("stop_ok", "stop", "STOPPED", False),
        ("stop_twice", "stop", "is not running!", True),
        ("restart_ok", "restart", "REBOOTED", False),
    ],
)
async def test_confirmed_write(name: str, write: str, text: str, warning: bool) -> None:
    api = FakeApi(recorded(name))
    async with api.client() as client:
        result = await WRITES[write](client)
    assert text in result.text
    assert result.warning is warning
    assert result.board_id == BOARD_IDS["board-a1"]
    assert_sent_as_recorded(api, name)


@pytest.mark.parametrize(
    ("name", "write", "error"),
    [
        ("missing_parameter", lambda c: c.call_plugin("board-a1", "echo"), InvalidRequest),
        ("board_offline", lambda c: c.call_plugin("board-a2", "echo", HELLO), BoardOffline),
        ("unknown_plugin", lambda c: c.call_plugin("board-a1", "nothing"), NotFound),
        ("remove_twice", WRITES["remove"], NotFound),
        ("call_not_injected", WRITES["call"], BoardExecutionError),
        ("start_twice", WRITES["start"], BoardExecutionError),
        (
            "restart_wrong_kind",
            lambda c: c.restart_plugin("board-a1", "echo", HELLO),
            OutcomeUnknown,
        ),
        (
            "board_stopped_mid_call",
            lambda c: c.call_plugin("board-a2", "slow-echo", {"message": "lost", "seconds": 60}),
            OutcomeUnknown,
        ),
        ("board_frozen", lambda c: c.call_plugin("board-b1", "echo", HELLO), OutcomeUnknown),
    ],
)
async def test_recorded_failure(name: str, write: Write, error: type[IotronicError]) -> None:
    api = FakeApi(recorded(name))
    async with api.client() as client:
        with pytest.raises(error):
            await write(client)
    assert_sent_as_recorded(api, name)


@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.ConnectError, ServiceUnavailable),
        (httpx.ConnectTimeout, ServiceUnavailable),
        (httpx.ReadTimeout, OutcomeUnknown),
        (httpx.WriteTimeout, OutcomeUnknown),
        (httpx.ReadError, OutcomeUnknown),
        (httpx.RemoteProtocolError, OutcomeUnknown),
        (httpx.Response(200, text="<html>a proxy</html>"), OutcomeUnknown),
        (httpx.Response(302), OutcomeUnknown),
        (httpx.Response(500, text="broken"), OutcomeUnknown),
        (httpx.Response(504), OutcomeUnknown),
        (recorded("bad_token"), NotAllowed),
        (recorded("create_board_denied"), NotAllowed),
    ],
    ids=str,
)
async def test_a_write_is_sent_only_once(
    write: Write, answer: Answer, error: type[IotronicError]
) -> None:
    api = FakeApi(answer)
    async with api.client() as client:
        with pytest.raises(error):
            await write(client)
    assert len(api.requests) == 1
    assert api.waits == []


async def test_after_a_refused_token_the_next_write_logs_in_again() -> None:
    api = FakeApi(recorded("bad_token"), recorded("call_ok"))
    async with api.client() as client:
        with pytest.raises(NotAllowed):
            await WRITES["call"](client)
        await WRITES["call"](client)
    assert [r.headers["X-Auth-Token"] for r in api.requests] == ["token-1", "token-2"]


async def test_nothing_is_sent_to_a_board_of_someone_else() -> None:
    api = FakeApi()
    async with api.client() as client:
        with pytest.raises(NotAllowed, match="another user"):
            await client.call_plugin("board-foreign", "echo", HELLO)
    assert api.requests == []


@pytest.mark.parametrize("name", ["", " ", ".", "..", "echo/../../boards", "a\\b"])
async def test_a_name_cannot_reach_another_part_of_the_api(name: str) -> None:
    api = FakeApi()
    async with api.client() as client:
        with pytest.raises(InvalidRequest):
            await client.remove_plugin("board-a1", name)
        with pytest.raises(InvalidRequest):
            await client.remove_plugin(name, "echo")
    assert api.requests == []


async def test_a_plugin_that_prints_warning_is_not_a_warning() -> None:
    api = FakeApi(httpx.Response(200, json="WARNING: 40 degrees"))
    async with api.client() as client:
        assert (await WRITES["call"](client)).warning is False
