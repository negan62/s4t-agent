"""A record of every run, to find out later why the agent did something."""

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from s4t_agent.policy.audit import hide_secrets


class Trace:
    """One JSON object per line. A run that stops halfway keeps its lines."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}.jsonl"
        self.path = folder / name

    def write(self, event: str, **facts: Any) -> None:
        entry = {"time": datetime.now(UTC).isoformat(), "event": event, **hide_secrets(facts)}
        with self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
