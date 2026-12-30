"""The tools as a model sees them."""

import json

import pytest
from fake_lab import Lab

from s4t_agent.policy import Risk
from s4t_agent.policy.rules import TOOL_RISKS
from s4t_agent.tools import Toolbox


def toolbox(lab: Lab) -> Toolbox:
    return Toolbox(lab.client, lab.gate)


async def test_every_tool_is_described_and_classified(lab: Lab) -> None:
    tools = toolbox(lab).tools
    assert {tool.name for tool in tools} == set(TOOL_RISKS)
    for tool in tools:
        assert len(tool.description) > 10
        assert tool.input_schema["type"] == "object"
        assert tool.input_schema["additionalProperties"] is False
        json.dumps(tool.input_schema)
    assert TOOL_RISKS["remove_plugin"] is Risk.DESTRUCTIVE


async def test_no_tool_can_approve(lab: Lab) -> None:
    for word in ("approve", "approve_operation", "reject"):
        assert (await toolbox(lab).run(word, {})).error == "UnknownTool"
    assert [t.name for t in toolbox(lab).tools if "approve" in t.name] == ["run_approved_operation"]


async def test_a_tool_without_a_risk_is_refused(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(TOOL_RISKS, "list_boards")
    assert "list_boards" not in {tool.name for tool in toolbox(lab).tools}
    assert (await toolbox(lab).run("list_boards", {})).error == "UnknownTool"


async def test_reads(lab: Lab) -> None:
    box = toolbox(lab)
    boards = (await box.run("list_boards", {})).data["boards"]
    assert boards[0]["fleet"] == "fleet-a"
    assert len((await box.run("list_fleets", {})).data["fleets"]) == 2
    plugins = (await box.run("list_plugins", {})).data["plugins"]
    assert {p["name"]: p["kind"] for p in plugins}["heartbeat"] == "long-running"


async def test_every_write_tool_only_proposes(lab: Lab) -> None:
    box = toolbox(lab)
    for tool in box.tools:
        if tool.risk is Risk.READ or tool.name == "run_approved_operation":
            continue
        long_running = tool.name.split("_")[0] in ("start", "stop", "restart")
        plugin = "heartbeat" if long_running else "echo"
        result = await box.run(tool.name, {"plugin": plugin, "fleet": "fleet-a"})
        assert result.data["state"] == "pending", tool.name
        assert "human must approve" in result.data["next"]
    assert lab.api.writes == []
    assert len(lab.store.list()) == 6


async def test_the_way_of_one_operation(lab: Lab) -> None:
    box = toolbox(lab)
    wanted = {"plugin": "echo", "boards": ["board-a1"], "parameters": {"message": "ciao"}}
    proposed = await box.run("call_plugin", wanted)
    asked = {"operation_id": proposed.data["operation_id"]}
    early = await box.run("run_approved_operation", asked)
    assert (early.ok, early.error) == (False, "Refused")
    lab.desk.approve(lab.store.get(asked["operation_id"]).plan)
    done = await box.run("run_approved_operation", asked)
    assert done.data["status"] == "complete"
    assert "1 of 1 boards succeeded" in done.data["summary"]
    later = await box.run("get_operation", asked)
    assert (later.data["state"], later.data["result"]) == ("done", done.data)
    json.dumps(later.model_dump(mode="json"))


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"plugin": "echo"},
        {"plugin": "echo", "fleet": "fleet-a", "boards": ["board-a1"]},
        {"plugin": "echo", "fleet": "fleet-a", "approved": True},
        {"plugin": "echo", "fleet": "fleet-a", "parameters": "message"},
    ],
)
async def test_wrong_input_is_an_answer(lab: Lab, arguments: dict[str, object]) -> None:
    result = await toolbox(lab).run("call_plugin", arguments)
    assert (result.ok, result.error) == (False, "InvalidInput")
    assert result.message


async def test_an_unknown_operation(lab: Lab) -> None:
    result = await toolbox(lab).run("get_operation", {"operation_id": "op-none"})
    assert (result.ok, result.error) == (False, "Refused")
