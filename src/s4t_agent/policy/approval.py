"""Decisions by a human. Only the command line uses this module.

Never import it from tools, agent, mcp_server or multi: a language model must not reach it.
"""

from collections.abc import Callable
from datetime import datetime

from s4t_agent.policy.audit import AuditLog
from s4t_agent.policy.gate import utc_now
from s4t_agent.policy.operations import OperationStore, Plan, State
from s4t_agent.policy.rules import Refused


class ApprovalDesk:
    def __init__(
        self,
        store: OperationStore,
        audit: AuditLog,
        *,
        human: str,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._audit = audit
        self._human = human
        self._now = now

    def plan_to_decide(self, operation_id: str) -> Plan:
        operation = self._store.get(operation_id)
        if operation.state is not State.PENDING:
            raise Refused(f"Operation {operation_id} is already {operation.state}")
        if operation.expired(self._now()):
            raise Refused(f"Operation {operation_id} expired. Propose it again.")
        return operation.plan

    def approve(self, seen: Plan) -> None:
        """Approve the plan that the human saw, not only its ID."""
        self._decide(seen, State.APPROVED)

    def reject(self, seen: Plan) -> None:
        self._decide(seen, State.REJECTED)

    def _decide(self, seen: Plan, decision: State) -> None:
        digest = seen.digest()
        try:
            if self.plan_to_decide(seen.id).digest() != digest:
                raise Refused(f"Operation {seen.id} changed while you were looking at it")
            # Log first: an approval without a log line must not exist.
            self._audit.write(decision, operation_id=seen.id, by=self._human, digest=digest)
            if not self._store.move(seen.id, State.PENDING, decision, digest):
                raise Refused(f"Operation {seen.id} was decided by someone else just now")
        except Refused as error:
            self._audit.write("refused", by=self._human, reason=str(error), operation_id=seen.id)
            raise
