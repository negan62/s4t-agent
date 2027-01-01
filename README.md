# s4t-agent

An AI agent that operates [Stack4Things](https://github.com/MDSLab) IoT boards from
plain-language goals, with human approval for every change.

Status: early development. The agent works with a model on your own computer.

## Try it

Start the [local lab](deploy/README.md), copy `.env.example` to `.env`, and run:

```bash
uv run s4t boards list
uv run s4t fleets list
uv run s4t fleets run fleet-a inject echo
uv run s4t fleets run fleet-a call echo message=ciao
```

Give the agent a goal in your own words. It needs [Ollama](https://ollama.com/download) and about 7 GB
for the model:

```bash
ollama pull qwen3.5:9b
uv run s4t agent "Tell me which boards are offline and restart the heartbeat plugin on the others"
```

Every change needs your approval. `fleets run` asks you directly. You can also decide later, in another
terminal, as an MCP client will do:

```bash
uv run s4t fleets propose fleet-b inject echo
uv run s4t operations
uv run s4t approve <ID>
uv run s4t run <ID>
```

`policy.toml` limits the plugins, the fleets and the number of boards. `.s4t/audit.jsonl` records every
proposal, decision and result.

Every board gets one result: succeeded, failed, offline, unknown or not_attempted. "Unknown" means
that the board may have run the operation, so it is never repeated automatically.

## Development

You need Git and [uv](https://docs.astral.sh/uv/). uv downloads Python 3.12 if you don't have it.

```bash
uv sync
uv run s4t --version
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
uv run pytest -m integration  # needs the running lab
```
