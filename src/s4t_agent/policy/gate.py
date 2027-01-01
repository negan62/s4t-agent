"""The only way to change a board: propose, wait for a human, run once.

This class can't approve anything. That is in approval.py, which the tools never see.
"""

import secrets
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from s4t_agent.fleet import FleetResult, run_plugin_action
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.models import Action, Board, Plugin
from s4t_agent.policy.audit import AuditLog
from s4t_agent.policy.operations import Operation, OperationStore, Plan, PlannedBoard, State
from s4t_agent.policy.rules import Policy, Refused

LONG_RUNNING = (Action.START, Action.STOP, Action.RESTART)


def utc_now() -> datetime:
    return datetime.now(UTC)


class Gate:
    def __init__(
        self,
        client: IotronicClient,
        policy: Policy,
        store: OperationStore,
        audit: AuditLog,
        *,
        requested_by: str,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._client = client
        self._policy = policy
        self._store = store
        self._audit = audit
        self._requested_by = requested_by
        self._now = now

    def get(self, operation_id: str) -> Operation:
        return self._store.get(operation_id)

    async def propose(
        self,
        action: Action,
        plugin: str,
        *,
        fleet: str | None = None,
        boards: Sequence[str] = (),
        parameters: Mapping[str, Any] | None = None,
    ) -> Plan:
        """Store an operation on a fleet or on named boards. This sends nothing to a board."""
        wanted = {"action": action, "plugin": plugin, "fleet": fleet, "boards": list(boards)}
        try:
            if plugin not in self._policy.allowed_plugins:
                raise Refused(f"Plugin {plugin!r} is not in the policy's allowed_plugins")
            targets = await self._find_boards(fleet, boards)
            self._policy.check(plugin, [board.fleet for board in targets])
            found = await self._find_plugin(plugin)
            if action is Action.CALL and not found.callable:
                raise Refused(f"{plugin} is a long-running plugin. Start it instead of calling it.")
            if action in LONG_RUNNING and found.callable:
                raise Refused(f"{plugin} returns a result. Call it instead.")
        except Refused as error:
            self._audit.write("refused", by=self._requested_by, reason=str(error), wanted=wanted)
            raise
        now = self._now()
        plan = Plan(
            id=f"op-{secrets.token_hex(4)}",
            action=action,
            plugin=plugin,
            plugin_id=found.uuid,
            parameters=dict(parameters or {}),
            boards=tuple(targets),
            requested_by=self._requested_by,
            created_at=now,
            expires_at=now + timedelta(minutes=self._policy.approval_minutes),
        )
        self._audit.write("proposed", operation=plan.model_dump(mode="json"), digest=plan.digest())
        self._store.add(plan)
        return plan

    async def run(self, operation_id: str) -> FleetResult:
        """Run an approved operation, exactly as stored, and only once."""
        try:
            plan = await self._ready(operation_id)
            if not self._store.move(plan.id, State.APPROVED, State.RUNNING):
                raise Refused(f"Operation {plan.id} was already run")
        except Refused as error:
            self._audit.write(
                "refused", by=self._requested_by, reason=str(error), operation_id=operation_id
            )
            raise
        try:
            self._audit.write("started", operation_id=plan.id, digest=plan.digest())
        except OSError:
            self._store.move(plan.id, State.RUNNING, State.APPROVED)  # nothing was sent yet
            raise
        try:
            result = await run_plugin_action(
                self._client,
                [Board(uuid=b.id, name=b.name, status="planned") for b in plan.boards],
                plan.action,
                plan.plugin,
                plan.parameters,
                self._policy.limits.for_executor(),
                follow_up_seconds=self._policy.follow_up_seconds,
            )
        except BaseException as error:
            # The state stays "running", so nobody can run it again.
            self._audit.write("interrupted", operation_id=plan.id, error=type(error).__name__)
            raise
        self._store.finish(plan.id, result)
        for board in result.results:
            self._audit.write("board_result", operation_id=plan.id, **board.model_dump(mode="json"))
        self._audit.write("finished", operation_id=plan.id, status=result.status)
        return result

    async def _ready(self, operation_id: str) -> Plan:
        operation = self._store.get(operation_id)
        plan = operation.plan
        if operation.state is State.PENDING:
            raise Refused(f"Operation {plan.id} is not approved. A human must approve it first.")
        if operation.state is not State.APPROVED:
            raise Refused(f"Operation {plan.id} can't run, because it is {operation.state}")
        if operation.approved_digest != plan.digest() or plan.id != operation_id:
            raise Refused(f"Operation {operation_id} was changed after the approval")
        if operation.expired(self._now()):
            raise Refused(f"Operation {plan.id} expired. Propose it again.")
        # The policy file can be stricter now than at the time of the proposal.
        self._policy.check(plan.plugin, [board.fleet for board in plan.boards])
        if (await self._find_plugin(plan.plugin)).uuid != plan.plugin_id:
            raise Refused(f"{plan.plugin} is now another plugin than the approved one")
        return plan

    async def _find_plugin(self, name: str) -> Plugin:
        found = [plugin for plugin in await self._client.list_plugins() if plugin.name == name]
        if len(found) != 1:
            raise Refused(f"There are {len(found)} plugins called {name!r}")
        return found[0]

    async def _find_boards(self, fleet: str | None, names: Sequence[str]) -> list[PlannedBoard]:
        """Turn names into exact IDs now, so that the human approves the real boards."""
        if (fleet is None) == (not names):
            raise Refused("Give either a fleet or a list of boards")
        fleets = {one.uuid: one.name for one in await self._client.list_fleets()}
        if fleet is not None:
            found = await self._client.list_fleet_boards(fleet)
        else:
            known = await self._client.list_boards()
            found = []
            for name in names:
                matches = [board for board in known if name in (board.uuid, board.name)]
                if len(matches) != 1:
                    raise Refused(f"There are {len(matches)} boards called {name!r}")
                found += matches
        unique = {board.uuid: board for board in found}.values()
        return [
            PlannedBoard(id=b.uuid, name=b.name, fleet=fleets.get(b.fleet or "")) for b in unique
        ]
