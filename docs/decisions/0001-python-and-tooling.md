# 1. Python with uv, ruff, mypy and pytest

The agent is written in Python 3.12, because the official MCP SDK and most LLM tooling support
it well. uv locks dependencies, so everyone and CI use the same versions. mypy runs in strict
mode to catch mistakes in API data early. Unit tests never need Stack4Things or an LLM.
