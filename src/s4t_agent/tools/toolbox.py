"""The tools for a language model or an MCP client, independent of any provider.

No tool can approve an operation. The write tools only propose one.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from s4t_agent.fleet import FleetResult
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import IotronicError
from s4t_agent.iotronic.models import Action
from s4t_agent.policy import Gate, Operation, Refused, Risk, State
from s4t_agent.policy.rules import TOOL_RISKS

type Data = dict[str, Any]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoInput(Input):
    pass


class BoardInput(Input):
    board: str = Field(description="Board name or ID")


class PluginOnBoardInput(BoardInput):
    plugin: str = Field(description="Plugin name")


class OperationInput(Input):
    operation_id: str = Field(description="The ID from a write tool, such as op-1a2b3c4d")


class TargetInput(Input):
    plugin: str = Field(description="Plugin name")
    fleet: str | None = Field(None, description="Act on every board of this fleet")
    boards: list[str] = Field([], description="Or act on these boards, by name or ID")

    @model_validator(mode="after")
    def one_target(self) -> "TargetInput":
        if (self.fleet is None) == (not self.boards):
            raise ValueError("give either fleet or boards, not both")
        return self


class ParametersInput(TargetInput):
    parameters: dict[str, Any] = Field({}, description="The plugin's parameters")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[Input]
    handler: Callable[[Any], Awaitable[Data]]

    @property
    def risk(self) -> Risk | None:
        return TOOL_RISKS.get(self.name)

    @property
    def input_schema(self) -> Data:
        return self.input_model.model_json_schema()


class ToolResult(BaseModel):
    """Either data or an error. An error is an answer for the model, not a crash."""

    ok: bool
    data: Data = {}
    error: str | None = None
    message: str | None = None


PROPOSE = (
    " This only proposes the operation. It returns an operation ID, and a human must approve it"
    " before run_approved_operation can run it."
)
WRITES: dict[str, tuple[Action, str]] = {
    "inject_plugin": (Action.INJECT, "Put a plugin on boards, or update it there."),
    "call_plugin": (Action.CALL, "Run a plugin that returns a result, on boards that have it."),
    "start_plugin": (Action.START, "Start a long-running plugin on boards that have it."),
    "stop_plugin": (Action.STOP, "Stop a long-running plugin on boards."),
    "restart_plugin": (
        Action.RESTART,
        "Restart a long-running plugin on boards. It also starts a stopped one.",
    ),
    "remove_plugin": (Action.REMOVE, "Remove a plugin from boards, even if it is running."),
}
WITH_PARAMETERS = (Action.CALL, Action.START, Action.RESTART)


class Toolbox:
    def __init__(self, client: IotronicClient, gate: Gate) -> None:
        self._client = client
        self._gate = gate
        self._tools = {tool.name: tool for tool in [*self._reads(), *self._writes()]}

    @property
    def tools(self) -> Sequence[Tool]:
        """The usable tools: only those with a known risk."""
        return [tool for tool in self._tools.values() if tool.risk is not None]

    async def run(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None or tool.risk is None:
            return ToolResult(ok=False, error="UnknownTool", message=f"There is no tool {name!r}")
        try:
            data = await tool.handler(tool.input_model.model_validate(dict(arguments)))
        except ValidationError as error:
            problems = [
                f"{'.'.join(map(str, one['loc'])) or 'input'}: {one['msg']}"
                for one in error.errors()
            ]
            return ToolResult(ok=False, error="InvalidInput", message="; ".join(problems))
        except (IotronicError, Refused) as error:
            return ToolResult(ok=False, error=type(error).__name__, message=str(error))
        return ToolResult(ok=True, data=data)

    def _reads(self) -> list[Tool]:
        client = self._client

        async def list_boards(_: NoInput) -> Data:
            fleets = {fleet.uuid: fleet.name for fleet in await client.list_fleets()}
            return {
                "boards": [
                    {
                        "id": b.uuid,
                        "name": b.name,
                        "status": b.status,
                        "fleet": fleets.get(b.fleet or ""),
                    }
                    for b in await client.list_boards()
                ]
            }

        async def list_fleets(_: NoInput) -> Data:
            return {"fleets": [{"id": f.uuid, "name": f.name} for f in await client.list_fleets()]}

        async def list_plugins(_: NoInput) -> Data:
            return {
                "plugins": [
                    {"id": p.uuid, "name": p.name, "kind": "call" if p.callable else "long-running"}
                    for p in await client.list_plugins()
                ]
            }

        async def list_board_plugins(asked: BoardInput) -> Data:
            names = {plugin.uuid: plugin.name for plugin in await client.list_plugins()}
            return {
                "plugins": [
                    {"id": p.plugin, "name": names.get(p.plugin), "status": p.status}
                    for p in await client.list_board_plugins(asked.board)
                ]
            }

        async def get_plugin_status(asked: PluginOnBoardInput) -> Data:
            return {"state": await client.plugin_status(asked.board, asked.plugin)}

        async def get_operation(asked: OperationInput) -> Data:
            return describe(self._gate.get(asked.operation_id))

        return [
            Tool(
                "list_boards",
                "List all boards with status and fleet. A board that just lost its connection can"
                " still show as online for almost a minute.",
                NoInput,
                list_boards,
            ),
            Tool("list_fleets", "List the fleets.", NoInput, list_fleets),
            Tool(
                "list_plugins",
                'List the plugins that exist. Use call_plugin for kind "call", and start, stop or'
                ' restart for kind "long-running".',
                NoInput,
                list_plugins,
            ),
            Tool(
                "list_board_plugins",
                "List the plugins on one board. It doesn't say if they run.",
                BoardInput,
                list_board_plugins,
            ),
            Tool(
                "get_plugin_status",
                "Ask one online board if a long-running plugin is ALIVE or DEAD.",
                PluginOnBoardInput,
                get_plugin_status,
            ),
            Tool(
                "get_operation",
                "Get the state of a proposed operation, and its results if it ran.",
                OperationInput,
                get_operation,
            ),
        ]

    def _writes(self) -> list[Tool]:
        def proposer(action: Action) -> Callable[[TargetInput], Awaitable[Data]]:
            async def propose(asked: TargetInput) -> Data:
                parameters = asked.parameters if isinstance(asked, ParametersInput) else {}
                plan = await self._gate.propose(
                    action,
                    asked.plugin,
                    fleet=asked.fleet,
                    boards=asked.boards,
                    parameters=parameters,
                )
                return describe(Operation(plan=plan, state=State.PENDING))

            return propose

        async def run_approved(asked: OperationInput) -> Data:
            return describe_result(await self._gate.run(asked.operation_id))

        return [
            *(
                Tool(
                    name,
                    text + PROPOSE,
                    ParametersInput if action in WITH_PARAMETERS else TargetInput,
                    proposer(action),
                )
                for name, (action, text) in WRITES.items()
            ),
            Tool(
                "run_approved_operation",
                "Run an operation that a human approved. It runs once and returns one result per"
                " board. Unknown means that it may have run: tell the human, and don't propose it"
                " again by yourself.",
                OperationInput,
                run_approved,
            ),
        ]


def describe(operation: Operation) -> Data:
    plan = operation.plan
    data: Data = {
        "operation_id": plan.id,
        "state": operation.state,
        "action": plan.action,
        "plugin": plan.plugin,
        "parameters": plan.parameters,
        "boards": [board.name for board in plan.boards],
        "expires_at": plan.expires_at.isoformat(),
    }
    if operation.state is State.PENDING:
        data["next"] = f"A human must approve it with: uv run s4t approve {plan.id}"
    if operation.result:
        data["result"] = describe_result(operation.result)
    return data


def describe_result(result: FleetResult) -> Data:
    return {
        "status": result.status,
        "summary": result.summary(),
        "boards": [board.model_dump(mode="json") for board in result.results],
    }
