"""Command line entry point. It is the only place where an operation can be approved."""

import argparse
import asyncio
import getpass
import json
import sys
from collections.abc import Sequence
from importlib.metadata import version
from typing import Any

from pydantic import ValidationError

from s4t_agent.agent import Agent, LLMError, OllamaLLM, Trace, report
from s4t_agent.agent.report import result_text
from s4t_agent.config import Settings
from s4t_agent.fleet import FleetResult, FleetStatus
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import IotronicError
from s4t_agent.iotronic.models import Action
from s4t_agent.policy import AuditLog, Gate, OperationStore, Plan, Policy, Refused
from s4t_agent.policy.approval import ApprovalDesk
from s4t_agent.policy.gate import utc_now
from s4t_agent.text import clean, table
from s4t_agent.tools import Toolbox
from s4t_agent.tools.toolbox import describe_result

ACTIONS = {action.name.lower(): action for action in Action}


def main(argv: Sequence[str] | None = None) -> None:
    parser = _parser()
    options = parser.parse_args(argv)
    if options.command is None:
        parser.print_help()
        return
    try:
        settings = Settings()
    except ValidationError as error:
        # Show only the names. The values may be secret.
        names = ", ".join(str(problem["loc"][0]) for problem in error.errors())
        sys.exit(f"Missing or invalid settings: {names}. Copy .env.example to .env first.")
    try:
        options.command(settings, options)
    except (IotronicError, Refused, LLMError) as error:
        sys.exit(f"{type(error).__name__}: {error}")
    except KeyboardInterrupt:
        sys.exit("Interrupted. If an operation was running, its results are unknown.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="s4t", description="Operate Stack4Things boards.")
    parser.add_argument("--version", action="version", version=f"s4t {version('s4t-agent')}")
    parser.set_defaults(command=None)
    topics = parser.add_subparsers()

    boards = topics.add_parser("boards", help="work with boards").add_subparsers(required=True)
    boards.add_parser("list", help="list the boards").set_defaults(command=_list_boards)

    fleets = topics.add_parser("fleets", help="work with fleets").add_subparsers(required=True)
    fleets.add_parser("list", help="list the fleets").set_defaults(command=_list_fleets)
    for name, text, command in (
        ("run", "ask for your approval, then act on every board of a fleet", _fleet_run),
        ("propose", "only propose it, and approve it later", _fleet_propose),
    ):
        fleet = fleets.add_parser(name, help=text)
        fleet.set_defaults(command=command)
        fleet.add_argument("fleet")
        fleet.add_argument("plugin_action", choices=ACTIONS)
        fleet.add_argument("plugin")
        fleet.add_argument("parameters", nargs="*", type=_parameter, metavar="name=value")

    agent = topics.add_parser("agent", help="give the agent a goal in your own words")
    agent.set_defaults(command=_agent)
    agent.add_argument("goal")

    topics.add_parser("operations", help="list proposed operations").set_defaults(
        command=_list_operations
    )
    for name, text, command in (
        ("approve", "look at an operation and approve it", _approve),
        ("reject", "reject an operation", _reject),
        ("run", "run an approved operation", _run_approved),
    ):
        one = topics.add_parser(name, help=text)
        one.set_defaults(command=command)
        one.add_argument("operation_id")
    return parser


def _parameter(text: str) -> tuple[str, Any]:
    name, equals, value = text.partition("=")
    if not name or not equals:
        raise argparse.ArgumentTypeError(f"write {text!r} as name=value")
    try:
        return name, json.loads(value)  # numbers, true, false, lists
    except ValueError:
        return name, value


# Reads


def _list_boards(settings: Settings, _: argparse.Namespace) -> None:
    async def read() -> list[tuple[str, ...]]:
        async with IotronicClient(settings) as client:
            fleets = {fleet.uuid: fleet.name for fleet in await client.list_fleets()}
            boards = await client.list_boards()
        return sorted((b.name, b.status, fleets.get(b.fleet or "", "-"), b.uuid) for b in boards)

    print(table(("NAME", "STATUS", "FLEET", "ID"), asyncio.run(read())))


def _list_fleets(settings: Settings, _: argparse.Namespace) -> None:
    async def read() -> list[tuple[str, ...]]:
        async with IotronicClient(settings) as client:
            return sorted((fleet.name, fleet.uuid) for fleet in await client.list_fleets())

    print(table(("NAME", "ID"), asyncio.run(read())))


def _list_operations(settings: Settings, _: argparse.Namespace) -> None:
    now = utc_now()
    rows = [
        (
            one.plan.id,
            "expired" if one.expired(now) else one.state.value,
            f"{one.plan.expires_at.astimezone():%Y-%m-%d %H:%M}",
            one.plan.requested_by,
            f"{one.plan.action} of {one.plan.plugin}",
            ", ".join(board.name for board in one.plan.boards),
        )
        for one in OperationStore(settings.state_folder).list()
    ]
    print(table(("ID", "STATE", "EXPIRES", "ASKED BY", "OPERATION", "BOARDS"), rows))


# Writes


def _fleet_run(settings: Settings, options: argparse.Namespace) -> None:
    _need_terminal()
    plan = asyncio.run(_propose(settings, options))
    if _ask_human(settings, plan.id):
        _run(settings, plan.id)


def _fleet_propose(settings: Settings, options: argparse.Namespace) -> None:
    plan = asyncio.run(_propose(settings, options))
    print(f"{_plan_text(plan)}\n\nTo approve it: uv run s4t approve {plan.id}")


def _approve(settings: Settings, options: argparse.Namespace) -> None:
    if _ask_human(settings, options.operation_id):
        print(f"Approved. To run it: uv run s4t run {options.operation_id}")


def _reject(settings: Settings, options: argparse.Namespace) -> None:
    desk = _desk(settings)
    desk.reject(desk.plan_to_decide(options.operation_id))
    print("Rejected.")


def _run_approved(settings: Settings, options: argparse.Namespace) -> None:
    _run(settings, options.operation_id)


def _need_terminal() -> None:
    if not sys.stdin.isatty():
        raise Refused("Only a human at a terminal can approve an operation")


def _ask_human(settings: Settings, operation_id: str) -> bool:
    _need_terminal()
    desk = _desk(settings)
    plan = desk.plan_to_decide(operation_id)
    print(_plan_text(plan))
    if input("\nType yes to approve, anything else to reject: ").strip().lower() != "yes":
        desk.reject(plan)
        print("Rejected. Nothing was sent.")
        return False
    desk.approve(plan)
    return True


def _run(settings: Settings, operation_id: str) -> None:
    async def run() -> FleetResult:
        async with IotronicClient(settings) as client:
            return await _gate(settings, client).run(operation_id)

    result = asyncio.run(run())
    print(result_text(describe_result(result)))
    sys.exit(0 if result.status is FleetStatus.COMPLETE else 1)


async def _propose(settings: Settings, options: argparse.Namespace) -> Plan:
    async with IotronicClient(settings) as client:
        return await _gate(settings, client).propose(
            ACTIONS[options.plugin_action],
            options.plugin,
            fleet=options.fleet,
            parameters=dict(options.parameters),
        )


def _gate(settings: Settings, client: IotronicClient, asker: str = "cli") -> Gate:
    return Gate(
        client,
        Policy.load(settings.policy_file),
        OperationStore(settings.state_folder),
        AuditLog(settings.state_folder),
        requested_by=f"{asker}:{getpass.getuser()}",
    )


def _desk(settings: Settings) -> ApprovalDesk:
    folder = settings.state_folder
    return ApprovalDesk(OperationStore(folder), AuditLog(folder), human=getpass.getuser())


# The agent


def _agent(settings: Settings, options: argparse.Namespace) -> None:
    _need_terminal()

    async def ask(operation_id: str) -> bool:
        print("\nThe agent asks for your approval:")
        approved = _ask_human(settings, operation_id)
        if approved:
            print("Working...")
        return approved

    async def work() -> str:
        llm = OllamaLLM(settings)
        trace = Trace(settings.state_folder / "traces")
        try:
            async with IotronicClient(settings) as client:
                tools = Toolbox(client, _gate(settings, client, "agent"))
                agent = Agent(llm, tools, ask, trace, show=lambda text: print("  " + clean(text)))
                run = await agent.run(options.goal)
        finally:
            await llm.close()
        cost = f"{run.steps} steps, {run.input_tokens + run.output_tokens} tokens, {run.seconds} s"
        return f"\n{report(run)}\n\n{llm.name}: {cost}. Trace: {trace.path}"

    print(f"{settings.llm_model} is thinking. The first answer can take a few minutes.")
    print(asyncio.run(work()))


# Texts


def _plan_text(plan: Plan) -> str:
    lines = [
        ("Operation", plan.id),
        ("Action", plan.action.value),
        ("Plugin", plan.plugin),
        ("Parameters", json.dumps(plan.parameters, ensure_ascii=False)),
        *(("Board", f"{board.name} ({board.fleet}, {board.id})") for board in plan.boards),
        ("Asked by", plan.requested_by),
        ("Expires", f"{plan.expires_at.astimezone():%Y-%m-%d %H:%M}"),
    ]
    text = "\n".join(f"{name + ':':12}{clean(value)}" for name, value in lines)
    if plan.destructive:
        return f"WARNING: this removes the plugin from the boards, even if it is running.\n{text}"
    return text
