"""Command line entry point."""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from importlib.metadata import version

from pydantic import ValidationError

from s4t_agent.config import Settings
from s4t_agent.iotronic import IotronicClient
from s4t_agent.iotronic.errors import IotronicError


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="s4t", description="Operate Stack4Things boards.")
    parser.add_argument("--version", action="version", version=f"s4t {version('s4t-agent')}")
    topics = parser.add_subparsers(dest="topic")
    for topic in ("boards", "fleets"):
        actions = topics.add_parser(topic, help=f"work with {topic}")
        actions.add_subparsers(dest="action", required=True).add_parser(
            "list", help=f"list the {topic}"
        )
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
        rows = asyncio.run(_boards(settings) if options.topic == "boards" else _fleets(settings))
    except IotronicError as error:
        sys.exit(f"{type(error).__name__}: {error}")
    print(_table(rows))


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


def _table(rows: list[tuple[str, ...]]) -> str:
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    lines = ("  ".join(map(str.ljust, row, widths)).rstrip() for row in rows)
    return "\n".join(lines)
