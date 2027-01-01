"""What is allowed. Anything that nobody listed is refused."""

import tomllib
from collections.abc import Collection
from enum import StrEnum
from pathlib import Path

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    PositiveFloat,
    PositiveInt,
    ValidationError,
)

from s4t_agent.fleet import Limits


class Refused(Exception):
    """Our own rules say no. Nothing was sent to any board."""


class Risk(StrEnum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


# Every tool needs an entry here. A tool without one can't be used.
TOOL_RISKS = {
    "list_boards": Risk.READ,
    "list_fleets": Risk.READ,
    "list_plugins": Risk.READ,
    "list_board_plugins": Risk.READ,
    "get_plugin_status": Risk.READ,
    "get_operation": Risk.READ,
    "inject_plugin": Risk.WRITE,
    "call_plugin": Risk.WRITE,
    "start_plugin": Risk.WRITE,
    "stop_plugin": Risk.WRITE,
    "restart_plugin": Risk.WRITE,
    "remove_plugin": Risk.DESTRUCTIVE,
    "run_approved_operation": Risk.WRITE,
}


class RunLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    concurrency: PositiveInt = Limits.concurrency
    board_seconds: PositiveFloat = Limits.board_seconds
    total_seconds: PositiveFloat = Limits.total_seconds

    def for_executor(self) -> Limits:
        return Limits(self.concurrency, self.board_seconds, self.total_seconds)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_plugins: frozenset[str]
    allowed_fleets: frozenset[str]
    max_boards: PositiveInt
    approval_minutes: PositiveFloat = Field(le=1440)
    follow_up_seconds: NonNegativeFloat = 10
    limits: RunLimits = RunLimits()

    @classmethod
    def load(cls, path: Path) -> "Policy":
        """Without a valid file nothing is allowed."""
        try:
            return cls.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
        except OSError as error:
            raise Refused(f"Can't read the policy file {path}") from error
        except (tomllib.TOMLDecodeError, ValidationError) as error:
            raise Refused(f"The policy file {path} is not valid: {error}") from error

    def check(self, plugin: str, fleets: Collection[str | None]) -> None:
        """Check one operation. `fleets` has one entry per board, None for a board without one."""
        if plugin not in self.allowed_plugins:
            raise Refused(f"Plugin {plugin!r} is not in the policy's allowed_plugins")
        if not fleets:
            raise Refused("There are no boards to act on")
        if len(fleets) > self.max_boards:
            raise Refused(f"{len(fleets)} boards are more than the policy's max_boards")
        if wrong := {str(fleet) for fleet in fleets if fleet not in self.allowed_fleets}:
            raise Refused(f"Fleets not in the policy's allowed_fleets: {', '.join(sorted(wrong))}")
