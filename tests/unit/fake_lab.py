"""The policy layer on top of the recorded API, with a clock that tests can move."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fake_api import FakeApi, load

from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.models import Action
from s4t_agent.policy import AuditLog, Gate, OperationStore, Plan, Policy
from s4t_agent.policy.approval import ApprovalDesk

POLICY_FILE = Path(__file__).parents[2] / "policy.toml"
POLICY = Policy.load(POLICY_FILE)


class LabApi(FakeApi):
    """Answers every read from the recordings, and every write with ECHO."""

    def __init__(self) -> None:
        super().__init__()
        self.writes: list[httpx.Request] = []
        self.write_answer = httpx.Response(200, json="ECHO: ciao")
        self.lists = {
            name: load(f"list_{name}")["response"]["body"]
            for name in ("boards", "fleets", "plugins")
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.removeprefix("/v1/")
        if request.method == "GET" and name in self.lists:
            return httpx.Response(200, json=self.lists[name])
        if request.method == "GET" and name.startswith("fleets/"):
            return httpx.Response(200, json=load("list_fleet_boards_by_id")["response"]["body"])
        if request.method == "GET" and name == "requests":
            return httpx.Response(200, json={"requests": []})
        if request.method != "GET" and name.startswith("boards/"):
            self.writes.append(request)
            return self.write_answer
        return super().__call__(request)


@dataclass
class Lab:
    folder: Path
    api: LabApi
    client: IotronicClient
    time: datetime = datetime(2026, 12, 29, 12, tzinfo=UTC)
    policy: Policy = POLICY
    store: OperationStore = field(init=False)
    audit: AuditLog = field(init=False)

    def __post_init__(self) -> None:
        self.store = OperationStore(self.folder)
        self.audit = AuditLog(self.folder)

    def now(self) -> datetime:
        return self.time

    @property
    def gate(self) -> Gate:
        return Gate(
            self.client, self.policy, self.store, self.audit, requested_by="agent", now=self.now
        )

    @property
    def desk(self) -> ApprovalDesk:
        return ApprovalDesk(self.store, self.audit, human="alice", now=self.now)

    async def propose(self, **changes: Any) -> Plan:
        wanted: dict[str, Any] = {"fleet": "fleet-a", "parameters": {"message": "ciao"}} | changes
        action, plugin = wanted.pop("action", Action.CALL), wanted.pop("plugin", "echo")
        return await self.gate.propose(action, plugin, **wanted)

    async def approved(self) -> Plan:
        plan = await self.propose()
        self.desk.approve(plan)
        return plan

    def log(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.audit.path.read_text("utf-8").splitlines()]
