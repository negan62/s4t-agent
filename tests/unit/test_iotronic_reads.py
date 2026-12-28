"""Reads, the login, and retries."""

import asyncio

import httpx
import pytest
from fake_api import BOARD_IDS, Answer, FakeApi, load, recorded, settings

from s4t_agent.iotronic.auth import Keystone
from s4t_agent.iotronic.errors import (
    BoardOffline,
    InvalidRequest,
    IotronicError,
    NotAllowed,
    NotFound,
    ServiceUnavailable,
)
from s4t_agent.iotronic.models import PluginState


async def test_lists() -> None:
    api = FakeApi(
        recorded("list_boards_one_offline"),
        recorded("list_fleets"),
        recorded("list_plugins"),
        recorded("board_plugins"),
        recorded("board_plugins_empty"),
    )
    async with api.client() as client:
        boards = await client.list_boards()
        assert {b.name: b.online for b in boards}["board-a2"] is False
        assert [f.name for f in await client.list_fleets()] == ["fleet-a", "fleet-b"]
        plugins = {p.name: p.callable for p in await client.list_plugins()}
        assert plugins == {"echo": True, "slow-echo": True, "heartbeat": False}
        assert len(await client.list_board_plugins("board-a1")) == 3
        assert await client.list_board_plugins("board-a1") == []
    assert api.logins == 1


@pytest.mark.parametrize("by", ["name", "uuid"])
async def test_fleet_boards_are_read_by_id(by: str) -> None:
    fleet = load("list_fleets")["response"]["body"]["fleets"][0]
    api = FakeApi(recorded("list_fleets"), recorded("list_fleet_boards_by_id"))
    async with api.client() as client:
        boards = await client.list_fleet_boards(fleet[by])
    assert [b.name for b in boards] == ["board-a1", "board-a2"]
    assert api.requests[-1].url.path == f"/v1/fleets/{fleet['uuid']}/boards"


async def test_unknown_or_ambiguous_fleet() -> None:
    twins = [{"uuid": "1", "name": "twin"}, {"uuid": "2", "name": "twin"}]
    api = FakeApi(recorded("list_fleets"), httpx.Response(200, json={"fleets": twins}))
    async with api.client() as client:
        with pytest.raises(NotFound):
            await client.list_fleet_boards("fleet-z")
        with pytest.raises(InvalidRequest):
            await client.list_fleet_boards("twin")


async def test_the_next_page_stays_in_the_same_fleet() -> None:
    last = load("list_fleet_boards_by_id")["response"]["body"]["boards"][1]
    api = FakeApi(
        recorded("list_fleets"),
        recorded("list_fleet_boards_first_page"),
        httpx.Response(200, json={"boards": [last]}),
    )
    async with api.client() as client:
        boards = await client.list_fleet_boards("fleet-a")
    assert [b.name for b in boards] == ["board-a1", "board-a2"]
    first, second = api.requests[1:]
    assert second.url.path == first.url.path
    assert second.url.params["marker"] == BOARD_IDS["board-a1"]


async def test_call_history() -> None:
    entry = load("client_timeout")["history_later"][0]
    api = FakeApi(
        httpx.Response(200, json={"requests": [entry["request"]]}),
        httpx.Response(200, json=entry["request"]),
        httpx.Response(200, json={"results": entry["results"]}),
    )
    async with api.client() as client:
        [listed] = await client.list_calls()
        call = await client.get_call(listed.uuid)
        [result] = await client.get_call_results(listed.uuid)
    assert (call.action, call.status) == ("PluginCall", "COMPLETED")
    assert call.created_at is not None
    assert (result.result, result.message) == ("SUCCESS", "ECHO: late")


async def test_plugin_status() -> None:
    names = ("status_running", "status_stopped", "status_never_started")
    api = FakeApi(*(recorded(name) for name in names))
    async with api.client() as client:
        states = [await client.plugin_status("board-a1", "heartbeat") for _ in names]
    assert states == [PluginState.ALIVE, PluginState.DEAD, PluginState.DEAD]


async def test_plugin_status_asks_a_board_only_once() -> None:
    api = FakeApi(recorded("board_frozen"))
    async with api.client() as client:
        with pytest.raises(ServiceUnavailable):
            await client.plugin_status("board-a1", "heartbeat")
    assert len(api.requests) == 1


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("unknown_board", NotFound),
        ("board_offline", BoardOffline),
        ("create_board_denied", NotAllowed),
        ("unknown_action", InvalidRequest),
    ],
)
async def test_refused_reads_are_not_repeated(name: str, error: type[IotronicError]) -> None:
    api = FakeApi(recorded(name))
    async with api.client() as client:
        with pytest.raises(error):
            await client.list_boards()
    assert len(api.requests) == 1


@pytest.mark.parametrize("problem", [httpx.ReadTimeout, httpx.ConnectError, httpx.Response(503)])
async def test_reads_are_repeated_with_growing_waits(problem: Answer) -> None:
    api = FakeApi(problem, problem, recorded("list_boards"))
    async with api.client() as client:
        assert len(await client.list_boards()) == 4
    assert api.waits == [0.5, 1.0]


async def test_reads_give_up() -> None:
    api = FakeApi(*[httpx.ReadTimeout] * 3)
    async with api.client() as client:
        with pytest.raises(ServiceUnavailable, match="ReadTimeout"):
            await client.list_boards()
    assert len(api.requests) == 3


@pytest.mark.parametrize("body", [None, [], {}, {"boards": [{"name": "no ID"}]}])
async def test_an_answer_with_another_shape(body: object) -> None:
    api = FakeApi(httpx.Response(200, json=body))
    async with api.client() as client:
        with pytest.raises(ServiceUnavailable):
            await client.list_boards()


async def test_a_refused_token_gives_one_new_login() -> None:
    api = FakeApi(recorded("bad_token"), recorded("list_boards"))
    async with api.client() as client:
        await client.list_boards()
    assert [r.headers["X-Auth-Token"] for r in api.requests] == ["token-1", "token-2"]

    api = FakeApi(recorded("bad_token"), recorded("bad_token"))
    async with api.client() as client:
        with pytest.raises(NotAllowed):
            await client.list_boards()
    assert api.logins == 2


async def test_many_calls_at_once_cause_one_login() -> None:
    api = FakeApi(*(recorded("list_boards") for _ in range(10)))
    async with api.client() as client:
        await asyncio.gather(*(client.list_boards() for _ in range(10)))
    assert api.logins == 1


async def test_the_token_is_refreshed_before_it_expires() -> None:
    api, now = FakeApi(), 0.0
    async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as http:
        keystone = Keystone(http, settings(), clock=lambda: now)
        await keystone.session()
        now = 3600 - 61
        assert (await keystone.session()).token == "token-1"  # noqa: S105
        now = 3600 - 59
        assert (await keystone.session()).token == "token-2"  # noqa: S105


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), NotAllowed),
        (httpx.Response(503), ServiceUnavailable),
        (httpx.Response(201, json={}), ServiceUnavailable),
        (httpx.ConnectError, ServiceUnavailable),
    ],
    ids=str,
)
async def test_failed_login(answer: Answer, error: type[IotronicError]) -> None:
    api = FakeApi()
    api.login_answer = lambda _: answer
    async with api.client() as client:
        with pytest.raises(error) as caught:
            await client.list_boards()
    assert "secret-password" not in str(caught.value)


async def test_secrets_are_not_printed() -> None:
    api = FakeApi()
    async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as http:
        session = await Keystone(http, settings()).session()
    assert "token-1" not in repr(session)
    assert "secret-password" not in repr(settings())
