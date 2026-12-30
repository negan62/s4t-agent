"""An append-only log: one JSON object per line."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SECRET = re.compile(r"passw|secret|token|credential|api.?key|private.?key", re.IGNORECASE)


class AuditLog:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "audit.jsonl"

    def write(self, event: str, **facts: Any) -> None:
        """Return only when the line is on the disk. If this fails, the caller must stop."""
        entry = {"time": datetime.now(UTC).isoformat(), "event": event, **hide_secrets(facts)}
        with self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())


def hide_secrets(value: Any) -> Any:
    """Hide values whose name sounds secret. A secret in a normal text can't be recognised."""
    if isinstance(value, dict):
        return {
            key: "[hidden]" if SECRET.search(str(key)) else hide_secrets(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [hide_secrets(item) for item in value]
    return value
