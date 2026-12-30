"""Operations that wait for a human. They are kept in SQLite, so that `s4t approve` can run in
another terminal than the agent."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from s4t_agent.fleet import FleetResult
from s4t_agent.iotronic.models import Action, Record
from s4t_agent.policy.rules import Refused


class State(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    RUNNING = "running"  # if this stays, the program was stopped and the results are unknown
    DONE = "done"


class PlannedBoard(Record):
    id: str
    name: str
    fleet: str | None


class Plan(Record):
    """Exactly what will run. It never changes after it was proposed."""

    id: str
    action: Action
    plugin: str
    plugin_id: str
    parameters: dict[str, Any]
    boards: tuple[PlannedBoard, ...]
    requested_by: str
    created_at: datetime
    expires_at: datetime

    @property
    def destructive(self) -> bool:
        return self.action is Action.REMOVE

    def digest(self) -> str:
        """A fingerprint. The approval belongs to it, so a changed plan has no approval."""
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()


class Operation(Record):
    plan: Plan
    state: State
    approved_digest: str | None = None
    result: FleetResult | None = None

    def expired(self, now: datetime) -> bool:
        return self.state in (State.PENDING, State.APPROVED) and now >= self.plan.expires_at


class OperationStore:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self._path = folder / "operations.db"
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, plan TEXT NOT NULL,"
                " state TEXT NOT NULL, approved_digest TEXT, result TEXT)"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._path, timeout=10)
        try:
            with db:  # one transaction
                yield db
        finally:
            db.close()

    def add(self, plan: Plan) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO operations (id, plan, state) VALUES (?, ?, ?)",
                (plan.id, plan.model_dump_json(), State.PENDING),
            )

    def get(self, operation_id: str) -> Operation:
        with self._connect() as db:
            row = db.execute(
                "SELECT plan, state, approved_digest, result FROM operations WHERE id = ?",
                (operation_id,),
            ).fetchone()
        if row is None:
            raise Refused(f"There is no operation {operation_id!r}")
        return _operation(row)

    def list(self) -> list[Operation]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT plan, state, approved_digest, result FROM operations ORDER BY rowid"
            ).fetchall()
        return [_operation(row) for row in rows]

    def move(
        self, operation_id: str, old: State, new: State, approved_digest: str | None = None
    ) -> bool:
        """Change the state in one step. Of two programs that try, only one gets True."""
        with self._connect() as db:
            changed = db.execute(
                "UPDATE operations SET state = ?, approved_digest = coalesce(?, approved_digest)"
                " WHERE id = ? AND state = ?",
                (new, approved_digest, operation_id, old),
            )
            return changed.rowcount == 1

    def finish(self, operation_id: str, result: FleetResult) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE operations SET state = ?, result = ? WHERE id = ?",
                (State.DONE, result.model_dump_json(), operation_id),
            )


def _operation(row: tuple[str, str, str | None, str | None]) -> Operation:
    plan, state, approved_digest, result = row
    return Operation(
        plan=Plan.model_validate_json(plan),
        state=State(state),
        approved_digest=approved_digest,
        result=FleetResult.model_validate_json(result) if result else None,
    )
