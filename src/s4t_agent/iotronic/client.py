"""Client for the IoTronic API. See docs/api-notes.md for the behaviour behind each rule.

Reads may be repeated. Writes are sent at most once.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from types import TracebackType
from typing import Any, NoReturn, Self
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from s4t_agent.config import Settings
from s4t_agent.iotronic.auth import Keystone
from s4t_agent.iotronic.errors import (
    BoardExecutionError,
    BoardOffline,
    InvalidRequest,
    NotAllowed,
    NotFound,
    OutcomeUnknown,
    ServiceUnavailable,
)
from s4t_agent.iotronic.models import (
    Action,
    Board,
    CallRecord,
    CallResult,
    Fleet,
    InstalledPlugin,
    Plugin,
    PluginResult,
    PluginState,
    SendMark,
)

NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
CONFIRMED_BY_BOARD = "Error in the execution of"

type Sleep = Callable[[float], Awaitable[None]]


class IotronicClient:
    """Use it as `async with IotronicClient(Settings()) as client`."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._base = str(settings.api_url).rstrip("/") + "/v1/"
        self._attempts = settings.read_attempts
        self._sleep = sleep
        self._read_timeout = httpx.Timeout(settings.read_timeout, connect=settings.connect_timeout)
        self._board_timeout = httpx.Timeout(
            settings.board_timeout, connect=settings.connect_timeout
        )
        self._http = httpx.AsyncClient(timeout=self._read_timeout, transport=transport)
        self._keystone = Keystone(self._http, settings)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    # Reads

    async def list_boards(self) -> list[Board]:
        return await self._list("boards", "boards", Board)

    async def get_board(self, board: str) -> Board:
        """Get one board by name or ID, with its owner."""
        return _parse(Board, await self._read(f"boards/{_segment(board)}"))

    async def list_fleets(self) -> list[Fleet]:
        return await self._list("fleets", "fleets", Fleet)

    async def list_fleet_boards(self, fleet: str) -> list[Board]:
        """List a fleet's boards by fleet name or ID."""
        # With a name, IoTronic answers 200 and an empty list. So find the ID first.
        found = [one for one in await self.list_fleets() if fleet in (one.uuid, one.name)]
        if not found:
            raise NotFound(f"Fleet {fleet} could not be found.")
        if len(found) > 1:
            raise InvalidRequest(f"There are {len(found)} fleets called {fleet}. Use the ID.")
        return await self._list(f"fleets/{_segment(found[0].uuid)}/boards", "boards", Board)

    async def list_plugins(self) -> list[Plugin]:
        return await self._list("plugins", "plugins", Plugin)

    async def list_board_plugins(self, board: str) -> list[InstalledPlugin]:
        path = f"boards/{_segment(board)}/plugins"
        return await self._list(path, "injections", InstalledPlugin)

    async def list_calls(self, after: str | None = None) -> list[CallRecord]:
        """List the call history, oldest first, without times. Use get_call for the times.

        With `after`, list only the calls that IoTronic recorded after that one.
        """
        params = {"marker": after} if after else None
        return await self._list("requests", "requests", CallRecord, params)

    async def newest_call(self) -> CallRecord | None:
        params = {"sort_dir": "desc", "limit": "1"}
        reply = await self._read("requests", params=params)
        page = reply.get("requests") if isinstance(reply, dict) else None
        if not isinstance(page, list):
            raise ServiceUnavailable("IoTronic's answer has no call history")
        return _parse(CallRecord, page[0]) if page else None

    async def get_call(self, call_id: str) -> CallRecord:
        return _parse(CallRecord, await self._read(f"requests/{_segment(call_id)}"))

    async def get_call_results(self, call_id: str) -> list[CallResult]:
        return await self._list(f"requests/{_segment(call_id)}/results", "results", CallResult)

    async def plugin_status(self, board: str, plugin: str) -> PluginState:
        """Ask the board whether a plugin runs. This changes nothing on the board."""
        found = await self._own_board(board)
        path = f"boards/{found.uuid}/plugins/{_segment(plugin)}"
        body = {"action": "PluginStatus", "parameters": {}}
        reply = await self._read(path, method="POST", body=body, ask_board=True)
        try:
            return PluginState(reply)
        except ValueError as error:
            raise ServiceUnavailable(f"Unexpected plugin status: {reply}") from error

    # Writes

    async def inject_plugin(self, board: str, plugin: str) -> PluginResult:
        return await self.execute(Action.INJECT, board, plugin)

    async def remove_plugin(self, board: str, plugin: str) -> PluginResult:
        return await self.execute(Action.REMOVE, board, plugin)

    async def call_plugin(
        self, board: str, plugin: str, parameters: Mapping[str, Any] | None = None
    ) -> PluginResult:
        """Run a plugin that returns a result, and wait for it."""
        return await self.execute(Action.CALL, board, plugin, parameters)

    async def start_plugin(
        self, board: str, plugin: str, parameters: Mapping[str, Any] | None = None
    ) -> PluginResult:
        return await self.execute(Action.START, board, plugin, parameters)

    async def stop_plugin(self, board: str, plugin: str) -> PluginResult:
        return await self.execute(Action.STOP, board, plugin)

    async def restart_plugin(
        self, board: str, plugin: str, parameters: Mapping[str, Any] | None = None
    ) -> PluginResult:
        """Restart a long-running plugin. It also starts a stopped one."""
        return await self.execute(Action.RESTART, board, plugin, parameters)

    async def execute(
        self,
        action: Action,
        board: str,
        plugin: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        mark: SendMark | None = None,
    ) -> PluginResult:
        """Do any of the writes above. Pass a mark if you may cancel it."""
        mark = mark or SendMark()
        path = f"/{_segment(plugin)}"
        match action:
            case Action.INJECT:
                body = {"plugin": plugin, "onboot": False}
                return await self._write(action, board, plugin, "PUT", "", body, mark)
            case Action.REMOVE:
                return await self._write(action, board, plugin, "DELETE", path, None, mark)
            case _:
                body = {"action": action.value, "parameters": dict(parameters or {})}
                return await self._write(action, board, plugin, "POST", path, body, mark)

    # How it works

    async def _own_board(self, board: str) -> Board:
        """IoTronic answers an unclear 500 for a board of someone else, so check it before."""
        found = await self.get_board(board)
        if found.owner != (await self._keystone.session()).user_id:
            raise NotAllowed(f"Board {found.name} belongs to another user. Nothing was sent to it.")
        return found

    async def _write(
        self,
        action: Action,
        board: str,
        plugin: str,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        mark: SendMark,
    ) -> PluginResult:
        """Send a write once. There is no loop here on purpose."""
        found = await self._own_board(board)
        session = await self._keystone.session()
        what = f"{action} of {plugin} on {found.name}"
        mark.sent = True  # set early: better to doubt too often than too rarely
        try:
            response = await self._http.request(
                method,
                f"{self._base}boards/{found.uuid}/plugins{path}",
                json=body,
                headers={"X-Auth-Token": session.token},
                timeout=self._board_timeout,
            )
        except NEVER_SENT as error:
            mark.sent = False
            raise ServiceUnavailable(
                f"{what} was not sent: {type(error).__name__}. No connection to IoTronic."
            ) from error
        except httpx.RequestError as error:
            raise OutcomeUnknown(
                f"{what} was sent, but there was no answer: {type(error).__name__}"
            ) from error
        if response.status_code == 401:
            self._keystone.forget(session)
        if response.status_code not in (200, 204):
            _raise_for_write(response, what)
        text = "" if response.status_code == 204 else _json(response)
        if not isinstance(text, str):
            raise OutcomeUnknown(f"{what} got an answer that is not from a board")
        return PluginResult(
            board_id=found.uuid,
            plugin=plugin,
            action=action,
            text=text,
            # Only this start is the board's own warning. A plugin may print the word itself.
            warning=text.startswith(f"{action} - WARNING"),
        )

    async def _read(
        self,
        path: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        ask_board: bool = False,
    ) -> Any:
        # Asking a board can take two minutes, so do that only once.
        attempts = 1 if ask_board else self._attempts
        problem = "no attempt"
        refreshed = False
        attempt = 0
        while attempt < attempts:
            if attempt:
                await self._sleep(0.5 * 2 ** (attempt - 1))
            session = await self._keystone.session()
            try:
                response = await self._http.request(
                    method,
                    self._base + path,
                    json=body,
                    params=params,
                    headers={"X-Auth-Token": session.token},
                    timeout=self._board_timeout if ask_board else self._read_timeout,
                )
            except httpx.RequestError as error:
                problem = type(error).__name__
                attempt += 1
                continue
            if response.status_code == 401 and not refreshed:
                refreshed = True  # the token can be withdrawn early, so try one new login
                self._keystone.forget(session)
                continue
            if response.status_code < 500:
                return _read_answer(response)
            problem = f"{response.status_code} {_message(response)}"
            if CONFIRMED_BY_BOARD in problem:
                raise BoardExecutionError(_message(response))
            attempt += 1
        raise ServiceUnavailable(f"IoTronic did not answer {method} {path}: {problem}")

    async def _list[T: BaseModel](
        self, path: str, key: str, model: type[T], params: dict[str, str] | None = None
    ) -> list[T]:
        """Read all pages."""
        items: list[T] = []
        while True:
            reply = await self._read(path, params=params)
            page = reply.get(key) if isinstance(reply, dict) else None
            if not isinstance(page, list):
                raise ServiceUnavailable(f"IoTronic's answer to {path} has no list of {key}")
            items += [_parse(model, item) for item in page]
            if not page or not reply.get("next"):
                return items
            # Don't follow the "next" link: for a fleet's boards it points to all boards.
            marker = page[-1].get("uuid")
            if not marker or params == {"marker": marker}:
                raise ServiceUnavailable(f"IoTronic's list of {key} has no next page")
            params = {"marker": marker}


def _segment(name: str) -> str:
    """Make a name safe for a URL, so that it can't point to another part of the API."""
    if not name.strip() or name in (".", "..") or "/" in name or "\\" in name:
        raise InvalidRequest(f"Not a valid name or ID: {name!r}")
    return quote(name, safe="")


def _parse[T: BaseModel](model: type[T], item: Any) -> T:
    try:
        return model.model_validate(item)
    except ValidationError as error:
        raise ServiceUnavailable(f"IoTronic sent an unexpected {model.__name__}") from error


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _message(response: httpx.Response) -> str:
    """Get the text of an error. IoTronic puts JSON inside a JSON string."""
    body = _json(response)
    if isinstance(body, dict):
        inner = body.get("error_message")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                return inner
        if isinstance(inner, dict) and isinstance(inner.get("faultstring"), str):
            return str(inner["faultstring"])
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return str(error["message"])
    return "without an explanation"


def _read_answer(response: httpx.Response) -> Any:
    if response.status_code == 200:
        return _json(response)
    _raise_for_refusal(response)
    raise ServiceUnavailable(f"IoTronic answered {response.status_code}: {_message(response)}")


def _raise_for_refusal(response: httpx.Response) -> None:
    """Raise for the answers that IoTronic gives before it contacts the board."""
    message = _message(response)
    match response.status_code:
        case 400 if "is not connected" in message:
            raise BoardOffline(message)
        case 400:
            raise InvalidRequest(message)
        case 401 | 403:
            raise NotAllowed(message)
        case 404:
            raise NotFound(message)


def _raise_for_write(response: httpx.Response, what: str) -> NoReturn:
    _raise_for_refusal(response)
    message = _message(response)
    if response.status_code == 500 and message.startswith(CONFIRMED_BY_BOARD):
        raise BoardExecutionError(message)
    raise OutcomeUnknown(
        f"{what} got no clear result. IoTronic answered {response.status_code}: {message}"
    )
