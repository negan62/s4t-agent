"""Attempts to change a board without a valid approval."""

import ast
import asyncio
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fake_api import load
from fake_lab import POLICY, Lab

import s4t_agent
from s4t_agent.fleet import FleetStatus, Outcome
from s4t_agent.iotronic.errors import NotFound
from s4t_agent.iotronic.models import Action
from s4t_agent.policy import Plan, Policy, Refused, State
from s4t_agent.policy.audit import hide_secrets


async def test_propose_approve_run(lab: Lab) -> None:
    plan = await lab.propose()
    assert [board.name for board in plan.boards] == ["board-a1", "board-a2"]
    assert lab.api.writes == []
    lab.desk.approve(plan)
    assert lab.api.writes == []
    result = await lab.gate.run(plan.id)
    assert result.status is FleetStatus.COMPLETE
    assert len(lab.api.writes) == 2
    assert {w.url.path.split("/")[3] for w in lab.api.writes} == {b.id for b in plan.boards}
    stored = lab.gate.get(plan.id)
    assert (stored.state, stored.result) == (State.DONE, result)
    events = [line["event"] for line in lab.log()]
    assert events == ["proposed", "approved", "started", "board_result", "board_result", "finished"]
    assert (lab.log()[0]["operation"]["requested_by"], lab.log()[1]["by"]) == ("agent", "alice")


async def assert_refused_without_a_write(lab: Lab, plan: Plan, reason: str) -> None:
    writes = len(lab.api.writes)
    with pytest.raises(Refused, match=reason):
        await lab.gate.run(plan.id)
    assert len(lab.api.writes) == writes
    assert lab.log()[-1]["event"] == "refused"


async def test_run_without_approval(lab: Lab) -> None:
    await assert_refused_without_a_write(lab, await lab.propose(), "not approved")


async def test_run_after_rejection(lab: Lab) -> None:
    plan = await lab.propose()
    lab.desk.reject(plan)
    await assert_refused_without_a_write(lab, plan, "rejected")
    with pytest.raises(Refused, match="already rejected"):
        lab.desk.approve(plan)


async def test_run_twice(lab: Lab) -> None:
    plan = await lab.approved()
    await lab.gate.run(plan.id)
    await assert_refused_without_a_write(lab, plan, "it is done")


async def test_two_programs_run_it_at_the_same_time(lab: Lab) -> None:
    plan = await lab.approved()
    outcomes = await asyncio.gather(
        *(lab.gate.run(plan.id) for _ in range(5)), return_exceptions=True
    )
    assert sum(isinstance(one, Refused) for one in outcomes) == 4
    assert len(lab.api.writes) == 2


async def test_approve_twice(lab: Lab) -> None:
    plan = await lab.approved()
    with pytest.raises(Refused, match="already approved"):
        lab.desk.approve(plan)


async def test_approve_after_expiry(lab: Lab) -> None:
    plan = await lab.propose()
    lab.time += timedelta(minutes=15)
    with pytest.raises(Refused, match="expired"):
        lab.desk.approve(plan)


async def test_run_after_expiry(lab: Lab) -> None:
    plan = await lab.approved()
    lab.time += timedelta(minutes=15)
    await assert_refused_without_a_write(lab, plan, "expired")


def change_stored_plan(lab: Lab, plan: Plan, **changes: Any) -> None:
    changed = plan.model_copy(update=changes).model_dump_json()
    with sqlite3.connect(lab.folder / "operations.db") as db:
        db.execute("UPDATE operations SET plan = ? WHERE id = ?", (changed, plan.id))
    db.close()


async def test_change_the_boards_after_approval(lab: Lab) -> None:
    plan = await lab.approved()
    change_stored_plan(lab, plan, boards=plan.boards[:1])
    await assert_refused_without_a_write(lab, plan, "changed after the approval")


async def test_change_the_plan_while_the_human_reads_it(lab: Lab) -> None:
    seen = await lab.propose()
    change_stored_plan(lab, seen, parameters={"message": "something else"})
    with pytest.raises(Refused, match="changed while you were looking"):
        lab.desk.approve(seen)
    assert lab.store.get(seen.id).state is State.PENDING


async def test_a_replaced_plugin_needs_a_new_approval(lab: Lab) -> None:
    plan = await lab.approved()
    lab.api.lists["plugins"]["plugins"][0]["uuid"] = "another-plugin"
    await assert_refused_without_a_write(lab, plan, "another plugin")


async def test_a_stricter_policy_also_stops_approved_operations(lab: Lab) -> None:
    plan = await lab.approved()
    lab.policy = POLICY.model_copy(update={"max_boards": 1})
    await assert_refused_without_a_write(lab, plan, "max_boards")


@pytest.mark.parametrize(
    ("policy", "wanted", "reason"),
    [
        ({}, {"plugin": "miner"}, "allowed_plugins"),
        ({"allowed_fleets": {"fleet-b"}}, {}, "allowed_fleets"),
        ({"max_boards": 1}, {}, "max_boards"),
        ({}, {"boards": ["board-a1"]}, "either a fleet or a list"),
        ({}, {"fleet": None}, "either a fleet or a list"),
        ({}, {"fleet": None, "boards": ["board-foreign"]}, "0 boards"),
        ({}, {"plugin": "heartbeat"}, "Start it"),
        ({}, {"action": Action.RESTART}, "Call it"),
    ],
)
async def test_refused_proposals(
    lab: Lab, policy: dict[str, Any], wanted: dict[str, Any], reason: str
) -> None:
    lab.policy = POLICY.model_copy(update=policy)
    with pytest.raises(Refused, match=reason):
        await lab.propose(**wanted)
    assert lab.store.list() == []
    assert lab.log()[-1]["event"] == "refused"


async def test_a_board_without_a_fleet_is_refused(lab: Lab) -> None:
    lab.api.lists["boards"]["boards"][0]["fleet"] = None
    with pytest.raises(Refused, match="allowed_fleets"):
        await lab.propose(fleet=None, boards=["board-a1"])


async def test_unknown_fleet(lab: Lab) -> None:
    with pytest.raises(NotFound):
        await lab.propose(fleet="fleet-z")


async def test_a_board_named_twice_is_planned_once(lab: Lab) -> None:
    board = lab.api.lists["boards"]["boards"][0]
    plan = await lab.propose(fleet=None, boards=[board["name"], board["uuid"]])
    assert [one.name for one in plan.boards] == ["board-a1"]


async def test_nothing_runs_if_the_audit_log_fails(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = await lab.approved()

    def broken(event: str, **facts: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(lab.audit, "write", broken)
    with pytest.raises(OSError, match="disk full"):
        await lab.gate.run(plan.id)
    assert lab.api.writes == []
    assert lab.store.get(plan.id).state is State.APPROVED


async def test_an_interrupted_run_can_not_run_again(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def endless(*_: Any, **__: Any) -> None:
        await asyncio.Event().wait()

    plan = await lab.approved()
    monkeypatch.setattr("s4t_agent.policy.gate.run_plugin_action", endless)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await lab.gate.run(plan.id)
    assert lab.log()[-1]["event"] == "interrupted"
    assert lab.store.get(plan.id).state is State.RUNNING
    await assert_refused_without_a_write(lab, plan, "it is running")


async def test_offline_boards_are_part_of_the_result(lab: Lab) -> None:
    offline = load("board_offline")["response"]
    lab.api.write_answer = httpx.Response(400, json=offline["body"])
    plan = await lab.approved()
    result = await lab.gate.run(plan.id)
    assert {one.outcome for one in result.results} == {Outcome.OFFLINE}


def test_secrets_are_hidden_in_the_log() -> None:
    facts = {"parameters": {"message": "hi", "wifi_password": "x", "deep": [{"API-Key": "y"}]}}
    assert hide_secrets(facts) == {
        "parameters": {
            "message": "hi",
            "wifi_password": "[hidden]",
            "deep": [{"API-Key": "[hidden]"}],
        }
    }


@pytest.mark.parametrize("text", ["", "allowed_plugins = [", 'allowed_plugin = ["echo"]'])
def test_without_a_valid_policy_nothing_is_allowed(tmp_path: Path, text: str) -> None:
    file = tmp_path / "policy.toml"
    with pytest.raises(Refused, match="Can't read"):
        Policy.load(file)
    file.write_text(text, encoding="utf-8")
    with pytest.raises(Refused, match="not valid"):
        Policy.load(file)


def test_only_the_command_line_can_reach_the_approval() -> None:
    source = Path(s4t_agent.__file__).parent
    users = set()
    for file in source.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = {f"{node.module}.{alias.name}" for alias in node.names}
            elif isinstance(node, ast.Import):
                names = {alias.name for alias in node.names}
            else:
                continue
            if any("approval" in name or "ApprovalDesk" in name for name in names):
                users.add(file.relative_to(source).as_posix())
    assert users == {"cli.py"}
