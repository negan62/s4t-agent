"""Command line entry point."""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from importlib.metadata import version
from typing import Any

from pydantic import ValidationError

from s4t_agent.config import Settings
from s4t_agent.fleet import FleetResult, FleetStatus, Limits, run_plugin_action
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import IotronicError
from s4t_agent.iotronic.models import Action

ACTIONS = {action.name.lower(): action for action in Action}


def main(argv: Sequence[str] | None = None) -> None:
    parser = _parser()
    options = parser.parse_args(argv)
    if options.topic is None:
        parser.print_help()
        return
    try:
        settings = Settings()
    except ValidationError as error:
        # Show only the names. The values may be secret.
        names = ", ".join(str(problem["loc"][0]) for problem in error.errors())
        sys.exit(f"Missing or invalid settings: {names}. Copy .env.example to .env first.")
    try:
        if options.action == "run":
            result = asyncio.run(_run(settings, options))
            print(f"{_table(_result_rows(result))}\n\n{result.summary()}")
            sys.exit(0 if result.status is FleetStatus.COMPLETE else 1)
        rows = asyncio.run(_boards(settings) if options.topic == "boards" else _fleets(settings))
    except IotronicError as error:
        sys.exit(f"{type(error).__name__}: {error}")
    except KeyboardInterrupt:
        sys.exit("Interrupted. If a plugin operation was running, its results are unknown.")
    print(_table(rows))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="s4t", description="Operate Stack4Things boards.")
    parser.add_argument("--version", action="version", version=f"s4t {version('s4t-agent')}")
    topics = parser.add_subparsers(dest="topic")
    boards = topics.add_parser("boards", help="work with boards")
    boards.add_subparsers(dest="action", required=True).add_parser("list", help="list the boards")
    fleets = topics.add_parser("fleets", help="work with fleets")
    actions = fleets.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="list the fleets")
    run = actions.add_parser("run", help="run a plugin action on every board of a fleet")
    run.add_argument("fleet")
    run.add_argument("plugin_action", choices=ACTIONS)
    run.add_argument("plugin")
    run.add_argument(
        "parameters", nargs="*", type=_parameter, metavar="name=value", help="plugin parameters"
    )
    run.add_argument(
        "--board-seconds", type=_seconds, default=Limits.board_seconds, help="limit for one board"
    )
    run.add_argument(
        "--total-seconds", type=_seconds, default=Limits.total_seconds, help="limit for the fleet"
    )
    return parser


def _parameter(text: str) -> tuple[str, Any]:
    name, equals, value = text.partition("=")
    if not name or not equals:
        raise argparse.ArgumentTypeError(f"write {text!r} as name=value")
    try:
        return name, json.loads(value)  # numbers, true, false, lists
    except ValueError:
        return name, value


def _seconds(text: str) -> float:
    seconds = float(text)
    if not 0 < seconds < 86400:
        raise argparse.ArgumentTypeError("must be between 0 and 86400")
    return seconds


async def _boards(settings: Settings) -> list[tuple[str, ...]]:
    async with IotronicClient(settings) as client:
        fleets = {fleet.uuid: fleet.name for fleet in await client.list_fleets()}
        boards = await client.list_boards()
    rows = [(b.name, b.status, fleets.get(b.fleet or "", "-"), b.uuid) for b in boards]
    return [("NAME", "STATUS", "FLEET", "ID"), *sorted(rows)]


async def _fleets(settings: Settings) -> list[tuple[str, ...]]:
    async with IotronicClient(settings) as client:
        fleets = await client.list_fleets()
    return [("NAME", "ID"), *sorted((fleet.name, fleet.uuid) for fleet in fleets)]


async def _run(settings: Settings, options: argparse.Namespace) -> FleetResult:
    limits = Limits(board_seconds=options.board_seconds, total_seconds=options.total_seconds)
    async with IotronicClient(settings) as client:
        boards = await client.list_fleet_boards(options.fleet)
        return await run_plugin_action(
            client,
            boards,
            ACTIONS[options.plugin_action],
            options.plugin,
            dict(options.parameters),
            limits,
        )


def _result_rows(result: FleetResult) -> list[tuple[str, ...]]:
    rows = [
        (
            r.board,
            r.outcome.value,
            f"{r.seconds:.1f}",
            " | ".join(filter(None, (r.output, r.reason))),
        )
        for r in result.results
    ]
    return [("BOARD", "RESULT", "SECONDS", "DETAILS"), *rows]


def _table(rows: list[tuple[str, ...]]) -> str:
    # Boards write some of these texts. Control characters could change the terminal.
    clean = [["".join(c if c.isprintable() else " " for c in cell) for cell in row] for row in rows]
    widths = [max(map(len, column)) for column in zip(*clean, strict=True)]
    lines = ("  ".join(map(str.ljust, row, widths)).rstrip() for row in clean)
    return "\n".join(lines)
