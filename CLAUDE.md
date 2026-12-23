# s4t-agent

An AI agent that operates Stack4Things (OpenStack IoTronic) IoT boards from natural-language
goals. It calls the IoTronic REST API as tools, reports partial failures of fleet operations
correctly, and needs human approval for every write. Later steps add an MCP server and one
agent per fleet.

## Commands

- Install: `uv sync`
- Check everything: `uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest`
- Integration tests, with Stack4Things running: `uv run pytest -m integration`

## Rules

- Build only the step I ask for. Show a short plan and wait for my OK before writing code.
- Never report success for a board without a confirmed response. A timeout after sending a
  write is "unknown", not "failed".
- Never retry a write automatically.
- The LLM can never approve its own operation.
- No secrets in code, logs or tests.
- Every behaviour has a test. Unit tests need no network, no LLM and no running Stack4Things.
- Record important choices in `docs/decisions` as short numbered files.
