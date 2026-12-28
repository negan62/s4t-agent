# ruff: noqa: S603, S607
"""Record how the real IoTronic API answers, as test data for the client.

Start the lab first (stack.py up). Then: uv run python deploy/record_api.py

It calls the API as s4t-agent, stops and freezes boards on purpose, and brings them back. Every
exchange becomes one JSON file in tests/fixtures/iotronic. The run takes about a minute.
"""

import json
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import stack

OUT = stack.HERE.parent / "tests" / "fixtures" / "iotronic"
UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\b[0-9a-f]{32}\b")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:\+00:00)?")
FOREIGN = "board-foreign"

Json = dict[str, Any]


def docker(*args: str) -> str:
    done = subprocess.run(  # boards log UTF-8, also on Windows
        ["docker", *args], check=True, capture_output=True, encoding="utf-8", errors="replace"
    )
    return done.stdout + done.stderr


class Recorder:
    def __init__(self) -> None:
        self.token = stack.login(*stack.AGENT)
        self.fixtures: dict[str, Json] = {}
        self.names: dict[str, str] = {}
        self.lock = threading.Lock()

    def get(self, path: str) -> Any:
        return stack.must("GET", f"{stack.IOTRONIC}/{path}", self.token)

    def requests_for(self, board: str) -> list[Json]:
        board_id = self.get(f"boards/{board}")["uuid"]
        return [r for r in self.get("requests")["requests"] if r["destination_uuid"] == board_id]

    def history(self, request_ids: list[str]) -> list[Json]:
        return [
            {
                "request": self.get(f"requests/{request_id}"),
                "results": self.get(f"requests/{request_id}/results")["results"],
            }
            for request_id in request_ids
        ]

    def call(
        self,
        name: str,
        about: str,
        method: str,
        path: str,
        body: Json | None = None,
        *,
        board: str = "",
        token: str | None = None,
        timeout: float = 130,
    ) -> list[str]:
        """Make one call and keep it. Returns the IDs that the call added to IoTronic's history."""
        before = {r["uuid"] for r in self.requests_for(board)} if board else set()
        started = time.monotonic()
        response: Json | None = None
        error = None
        try:
            sent_token = self.token if token is None else token
            status, reply, _ = stack.http(
                method, f"{stack.IOTRONIC}/{path}", sent_token, body, timeout
            )
            response = {"status": status, "body": reply}
        except OSError as problem:  # includes the client's own timeout
            error = type(problem).__name__
        seconds = round(time.monotonic() - started, 1)
        added = (
            [r["uuid"] for r in self.requests_for(board) if r["uuid"] not in before]
            if board
            else []
        )
        fixture: Json = {
            "about": about,
            "request": {"method": method, "path": f"/v1/{path}", "body": body},
            "response": response,
            "client_error": error,
            "seconds": seconds,
        }
        if board:
            fixture["history"] = self.history(added)
        with self.lock:
            self.fixtures[name] = fixture
        print(
            f"{name:34} {response['status'] if response else error} after {seconds} s", flush=True
        )
        return added

    def act(
        self, name: str, about: str, board: str, plugin: str, action: str, **more: Any
    ) -> list[str]:
        body = {"action": action, "parameters": more.pop("parameters", {})}
        path = f"boards/{board}/plugins/{plugin}"
        return self.call(name, about, "POST", path, body, board=board, **more)

    def later(self, name: str, request_ids: list[str], **facts: Any) -> None:
        """Add what the history says after the board is back."""
        self.fixtures[name]["history_later"] = self.history(request_ids)
        self.fixtures[name].update(facts)

    def learn_names(self) -> None:
        for kind in ("boards", "fleets", "plugins"):
            for item in self.get(kind)[kind]:
                self.names[item["uuid"]] = item["name"]

    def save(self) -> None:
        """Replace IDs, times and addresses, so that the files change only when the API does."""
        known = {old: str(uuid.uuid5(uuid.NAMESPACE_DNS, name)) for old, name in self.names.items()}
        files: dict[str, str] = {}
        for name, fixture in self.fixtures.items():
            text = json.dumps(fixture, indent=2, ensure_ascii=False, sort_keys=False)
            if self.token in text:
                sys.exit(f"{name} contains the token. Nothing was saved.")
            local: dict[str, str] = {}

            def stable(
                match: re.Match[str], name: str = name, local: dict[str, str] = local
            ) -> str:
                old = match.group()
                number = len(local) + 1
                return known.get(old) or local.setdefault(
                    old, str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{name}-{number}"))
                )

            text = STAMP.sub("2026-01-01T00:00:00+00:00", UUID.sub(stable, text))
            text = re.sub(r'"session": "\d+"', '"session": "1000000000000001"', text)
            text = re.sub(r'"local_ip": "[^"]+"', '"local_ip": "192.0.2.10"', text)
            text = re.sub(r'"mac": "[^"]+"', '"mac": "02:00:00:00:00:01"', text)
            files[name] = text + "\n"
        if OUT.exists():
            shutil.rmtree(OUT)
        OUT.mkdir(parents=True)
        for name, text in files.items():
            (OUT / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
        print(f"Saved {len(self.fixtures)} files in {OUT}")


def wait_for(what: str, check: Callable[[], bool], limit: float = 120) -> float:
    started = time.monotonic()
    while not check():
        if time.monotonic() - started > limit:
            sys.exit(f"Gave up waiting: {what}")
        time.sleep(0.5)
    return round(time.monotonic() - started, 1)


def board_ran(board: str, request_ids: list[str]) -> bool:
    """Did the board itself log a result for this call?"""
    log = docker("logs", board)
    return any("PluginCall result: ECHO" in log.partition(one)[2] for one in request_ids)


def prepare(rec: Recorder) -> None:
    admin = stack.login(*stack.ADMIN)
    boards = stack.must("GET", f"{stack.IOTRONIC}/boards", admin)["boards"]
    if FOREIGN not in {board["name"] for board in boards}:
        place = {"latitude": "0", "longitude": "0", "altitude": "0"}
        body = {"name": FOREIGN, "code": "lab-foreign", "type": "virtual", "location": [place]}
        stack.must("POST", f"{stack.IOTRONIC}/boards", admin, body)
    for board in stack.BOARDS:
        for plugin in stack.PLUGINS:
            path = f"{stack.IOTRONIC}/boards/{board}/plugins"
            stack.must("PUT", path, rec.token, {"plugin": plugin, "onboot": False})
    # Start from a board without our plugins, so that every run records the same thing.
    for plugin in stack.PLUGINS:
        path = f"{stack.IOTRONIC}/boards/board-a1/plugins/{plugin}"
        stack.http("POST", path, rec.token, {"action": "PluginStop", "parameters": {}})
        stack.must("DELETE", path, rec.token)
    rec.learn_names()


def normal(rec: Recorder) -> None:
    a1, plugins = "board-a1", "boards/board-a1/plugins"
    rec.call("list_boards", "All boards of the project, all online", "GET", "boards")
    rec.call("list_fleets", "All fleets", "GET", "fleets")
    rec.call("list_fleet_boards", "The boards of one fleet", "GET", "fleets/fleet-a/boards")
    fleet = next(f["uuid"] for f in rec.get("fleets")["fleets"] if f["name"] == "fleet-a")
    rec.call("list_fleet_boards_by_id", "The same, by fleet ID", "GET", f"fleets/{fleet}/boards")
    rec.call(
        "list_fleet_boards_first_page",
        "One board per page. The next link has lost the fleet",
        "GET",
        f"fleets/{fleet}/boards?limit=1",
    )
    rec.call("get_board", "One board, with its owner", "GET", "boards/board-a1")
    rec.call("get_board_not_owner", "A board of someone else", "GET", f"boards/{FOREIGN}")
    rec.call("list_plugins", "The plugins this user may use", "GET", "plugins")
    rec.call("board_plugins_empty", "A board without plugins", "GET", plugins)
    rec.act(
        "call_not_injected",
        "Call a plugin that is not on the board",
        a1,
        "echo",
        "PluginCall",
        parameters={"message": "hello"},
    )
    for plugin in stack.PLUGINS:
        rec.call(
            f"inject_{plugin.replace('-', '_')}",
            f"Put {plugin} on a board",
            "PUT",
            plugins,
            {"plugin": plugin, "onboot": False},
            board=a1,
        )
    rec.call(
        "inject_again",
        "Inject a plugin that is already there",
        "PUT",
        plugins,
        {"plugin": "echo", "onboot": False},
        board=a1,
    )
    rec.call("board_plugins", "A board with plugins", "GET", plugins)
    rec.act("call_ok", "Call a plugin", a1, "echo", "PluginCall", parameters={"message": "hello"})
    rec.act(
        "status_never_started", "Status before the first start", a1, "heartbeat", "PluginStatus"
    )
    rec.act("start_ok", "Start a plugin", a1, "heartbeat", "PluginStart")
    rec.act("status_running", "Status while it runs", a1, "heartbeat", "PluginStatus")
    rec.act("start_twice", "Start it again", a1, "heartbeat", "PluginStart")
    rec.act("restart_ok", "Restart it", a1, "heartbeat", "PluginReboot")
    rec.act("stop_ok", "Stop it", a1, "heartbeat", "PluginStop")
    rec.act("status_stopped", "Status after the stop", a1, "heartbeat", "PluginStatus")
    rec.act("stop_twice", "Stop it again", a1, "heartbeat", "PluginStop")
    rec.act("restart_stopped", "Restart a stopped plugin", a1, "heartbeat", "PluginReboot")
    rec.act(
        "restart_wrong_kind",
        "Restart a plugin meant for PluginCall",
        a1,
        "echo",
        "PluginReboot",
        parameters={"message": "hello"},
    )
    rec.call("remove_ok", "Remove a plugin that runs", "DELETE", f"{plugins}/heartbeat", board=a1)
    rec.call("remove_twice", "Remove it again", "DELETE", f"{plugins}/heartbeat", board=a1)


def refused(rec: Recorder) -> None:
    a1, hello = "board-a1", {"message": "hello"}
    rec.act("missing_parameter", "Leave out a parameter", a1, "echo", "PluginCall")
    rec.act(
        "unknown_action", "An action that does not exist", a1, "echo", "Dance", parameters=hello
    )
    rec.act("unknown_plugin", "A plugin that does not exist", a1, "nothing", "PluginCall")
    body = {"action": "PluginCall", "parameters": hello}
    rec.call(
        "unknown_board", "A board that does not exist", "POST", "boards/nowhere/plugins/echo", body
    )
    rec.call("not_owner", "A board of someone else", "POST", f"boards/{FOREIGN}/plugins/echo", body)
    rec.call("bad_token", "An invalid token", "GET", "boards", token="invalid")  # noqa: S106
    place = {"latitude": "0", "longitude": "0", "altitude": "0"}
    rec.call(
        "create_board_denied",
        "Create a board without the role",
        "POST",
        "boards",
        {"name": "extra", "code": "extra", "location": [place]},
    )
    rec.call(
        "board_action_denied",
        "Ping a board without being admin",
        "POST",
        "boards/board-a1/action",
        stack.PING,
    )


def slow_client(rec: Recorder) -> None:
    ids = rec.act(
        "client_timeout",
        "The client gives up after 2 s, the plugin needs 6 s",
        "board-a1",
        "slow-echo",
        "PluginCall",
        parameters={"message": "late", "seconds": 6},
        timeout=2,
    )
    wait_for("the late result", lambda: rec.history(ids)[0]["request"]["status"] == "COMPLETED", 30)
    rec.later("client_timeout", ids)


def stopped_board(rec: Recorder) -> None:
    board, ids = "board-a2", list[str]()

    def slow_call() -> None:
        ids.extend(
            rec.act(
                "board_stopped_mid_call",
                "The board stops while the plugin runs",
                board,
                "slow-echo",
                "PluginCall",
                parameters={"message": "lost", "seconds": 60},
            )
        )

    thread = threading.Thread(target=slow_call)
    thread.start()
    time.sleep(3)
    docker("stop", "-t", "2", board)
    thread.join()
    wait_for(f"{board} offline", lambda: stack.status()[board] != "online")
    rec.call("list_boards_one_offline", "One board is offline", "GET", "boards")
    rec.act(
        "board_offline",
        "Call a board that is known to be offline",
        board,
        "echo",
        "PluginCall",
        parameters={"message": "hello"},
    )
    docker("start", board)
    wait_for(f"{board} online", lambda: stack.status()[board] == "online")
    rec.later("board_stopped_mid_call", ids)


def frozen_board(rec: Recorder) -> None:
    """A frozen board is like a lost network: nobody tells the cloud."""
    board, name = "board-b1", "board_frozen"
    docker("pause", board)
    try:
        started = time.monotonic()
        ids = rec.act(
            name,
            "The board looks online but does not react",
            board,
            "echo",
            "PluginCall",
            parameters={"message": "hello"},
        )
        wait_for(f"{board} offline", lambda: stack.status()[board] != "online")
        offline_after = round(time.monotonic() - started, 1)
    finally:
        docker("unpause", board)
    wait_for(f"{board} online", lambda: stack.status()[board] == "online")
    time.sleep(5)
    rec.later(
        name, ids, seconds_until_offline=offline_after, board_ran_the_call=board_ran(board, ids)
    )


def main() -> None:
    if set(stack.status().values()) != {"online"}:
        sys.exit("Not all boards are online. Run: uv run python deploy/stack.py up")
    rec = Recorder()
    prepare(rec)
    normal(rec)
    refused(rec)
    try:
        slow_client(rec)
        stopped_board(rec)
        frozen_board(rec)
    finally:
        docker("start", *stack.BOARDS)
    rec.save()


if __name__ == "__main__":
    main()
