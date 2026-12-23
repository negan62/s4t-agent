# s4t-agent

An AI agent that operates [Stack4Things](https://github.com/MDSLab) IoT boards from
plain-language goals, with human approval for every change.

Status: early development. Only the project setup exists so far.

## Development

You need Git and [uv](https://docs.astral.sh/uv/). uv downloads Python 3.12 if you don't have it.

```bash
uv sync
uv run s4t --version
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
```
