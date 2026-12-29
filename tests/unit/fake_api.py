"""Keystone and IoTronic, played from the recordings in tests/fixtures/iotronic."""

import json
from collections.abc import Callable, Coroutine, Iterator
from pathlib import Path
from typing import Any

import httpx

from s4t_agent.config import Settings
from s4t_agent.iotronic import IotronicClient

FIXTURES = Path(__file__).parent.parent / "fixtures" / "iotronic"

Answer = httpx.Response | type[httpx.RequestError]


def load(name: str) -> dict[str, Any]:
    fixture: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return fixture


def recorded(name: str) -> httpx.Response:
    response = load(name)["response"]
    if response["status"] == 204:
        return httpx.Response(204)
    return httpx.Response(response["status"], json=response["body"])


OWN_BOARD = load("get_board")["response"]["body"]
BOARD_IDS = {b["name"]: b["uuid"] for b in load("list_boards")["response"]["body"]["boards"]}
BOARD_NAMES = {board_id: name for name, board_id in BOARD_IDS.items()}


class FakeApi:
    """Answers logins and board lookups by itself, and everything else from the given answers."""

    def __init__(self, *answers: Answer) -> None:
        self.answers: Iterator[Answer] = iter(answers)
        self.logins = 0
        self.login_answer: Callable[[int], Answer] = self.good_login
        self.requests: list[httpx.Request] = []  # without logins and board lookups
        self.waits: list[float] = []

    @staticmethod
    def good_login(number: int, seconds: int = 3600) -> httpx.Response:
        token = {
            "user": {"id": OWN_BOARD["owner"]},
            "issued_at": "2026-01-01T00:00:00.000000Z",
            "expires_at": f"2026-01-01T{seconds // 3600:02}:{seconds % 3600 // 60:02}:00.000000Z",
        }
        headers = {"X-Subject-Token": f"token-{number}"}
        return httpx.Response(201, json={"token": token}, headers=headers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        name = path.removeprefix("/v1/boards/")
        name = BOARD_NAMES.get(name, name)  # both work, as in IoTronic
        if path == "/v3/auth/tokens":
            self.logins += 1
            answer = self.login_answer(self.logins)
        elif request.method == "GET" and name in BOARD_IDS:
            return httpx.Response(200, json=OWN_BOARD | {"name": name, "uuid": BOARD_IDS[name]})
        elif request.method == "GET" and name == "board-foreign":
            return recorded("get_board_not_owner")
        else:
            self.requests.append(request)
            answer = next(self.answers)  # a request that the test did not expect fails here
        if isinstance(answer, httpx.Response):
            return answer
        raise answer("simulated", request=request)

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)

    def client(
        self,
        handler: Callable[[httpx.Request], Coroutine[None, None, httpx.Response]] | None = None,
    ) -> IotronicClient:
        transport = httpx.MockTransport(handler or self)
        return IotronicClient(settings(), transport=transport, sleep=self.wait)


def settings() -> Settings:
    values = {
        "S4T_API_URL": "http://iotronic.test:8812",
        "OS_AUTH_URL": "http://keystone.test:5000/v3",
        "OS_USERNAME": "agent",
        "OS_PASSWORD": "secret-password",
        "OS_PROJECT_NAME": "agents",
    }
    return Settings.model_validate(values)
