"""Operations on many boards, with one result per board."""

from s4t_agent.fleet.executor import Limits, run_on_boards
from s4t_agent.fleet.operations import run_plugin_action
from s4t_agent.fleet.results import BoardResult, FleetResult, FleetStatus, Outcome

__all__ = [
    "BoardResult",
    "FleetResult",
    "FleetStatus",
    "Limits",
    "Outcome",
    "run_on_boards",
    "run_plugin_action",
]
