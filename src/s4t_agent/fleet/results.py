"""What happened on each board. Code builds these texts, never an LLM."""

from collections import Counter
from enum import StrEnum

from s4t_agent.iotronic.models import Record


class Outcome(StrEnum):
    SUCCEEDED = "succeeded"  # confirmed
    FAILED = "failed"  # the board or IoTronic refused or reported an error
    OFFLINE = "offline"  # IoTronic knew it, and sent nothing
    UNKNOWN = "unknown"  # sent but not confirmed: it may have run, or may still run
    NOT_ATTEMPTED = "not_attempted"  # surely nothing was sent


class FleetStatus(StrEnum):
    COMPLETE = "complete"  # every board succeeded
    PARTIAL = "partial"  # some boards succeeded
    NONE = "none"  # no board is confirmed


class BoardResult(Record):
    board_id: str
    board: str
    outcome: Outcome
    reason: str = ""
    output: str = ""
    warning: bool = False
    seconds: float = 0.0


class FleetResult(Record):
    """One result for every requested board, in the requested order."""

    what: str
    results: tuple[BoardResult, ...]

    @property
    def counts(self) -> dict[Outcome, int]:
        found = Counter(result.outcome for result in self.results)
        return {outcome: found[outcome] for outcome in Outcome}

    @property
    def status(self) -> FleetStatus:
        succeeded = self.counts[Outcome.SUCCEEDED]
        if succeeded == 0:
            return FleetStatus.NONE
        return FleetStatus.COMPLETE if succeeded == len(self.results) else FleetStatus.PARTIAL

    def summary(self) -> str:
        if not self.results:
            return f"{self.what}: there are no boards."
        lines = [
            f"{self.what}: {self.status}. "
            f"{self.counts[Outcome.SUCCEEDED]} of {len(self.results)} boards succeeded."
        ]
        labels = {
            Outcome.FAILED: "Failed",
            Outcome.OFFLINE: "Offline, nothing sent",
            Outcome.UNKNOWN: "Unknown, may have run or may still run, so don't just repeat it",
            Outcome.NOT_ATTEMPTED: "Not attempted, nothing sent",
        }
        for outcome, label in labels.items():
            boards = [result.board for result in self.results if result.outcome is outcome]
            if boards:
                lines.append(f"{label}: {', '.join(boards)}.")
        warned = [result.board for result in self.results if result.warning]
        if warned:
            lines.append(f"Succeeded with a warning: {', '.join(warned)}.")
        return "\n".join(lines)
