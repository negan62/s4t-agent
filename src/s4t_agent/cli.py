"""Command line entry point."""

import argparse
from collections.abc import Sequence
from importlib.metadata import version


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="s4t", description="Operate Stack4Things boards.")
    parser.add_argument("--version", action="version", version=f"s4t {version('s4t-agent')}")
    parser.parse_args(argv)
    parser.print_help()
