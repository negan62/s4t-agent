import json
from pathlib import Path

import httpx
import pytest
from fake_api import FakeApi, recorded
from fake_lab import POLICY_FILE, LabApi

from s4t_agent import cli
from s4t_agent.agent import LLMError, Message, Reply, ScriptedLLM, ToolCall
from s4t_agent.cli import main
from s4t_agent.policy import OperationStore

NAMES = ("S4T_API_URL", "OS_AUTH_URL", "OS_USERNAME", "OS_PASSWORD", "OS_PROJECT_NAME")


@pytest.fixture(autouse=True)
def no_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the .env file and the variables of this computer out of the tests."""
    monkeypatch.chdir(tmp_path)
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def use(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NAMES:
        monkeypatch.setenv(name, "http://lab.test/v3" if name.endswith("URL") else "x")
    monkeypatch.setenv("S4T_POLICY_FILE", str(POLICY_FILE))
    monkeypatch.setattr(cli, "IotronicClient", lambda _: api.client())


def test_version_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out.startswith("s4t ")


def test_boards_list(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    use(FakeApi(recorded("list_fleets"), recorded("list_boards_one_offline")), monkeypatch)
    main(["boards", "list"])
    lines = [line.split()[:3] for line in capsys.readouterr().out.splitlines()]
    assert lines[0] == ["NAME", "STATUS", "FLEET"]
    assert ["board-a2", "offline", "fleet-a"] in lines
    assert len(lines) == 5


def test_fleets_list(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    use(FakeApi(recorded("list_fleets")), monkeypatch)
    main(["fleets", "list"])
    names = [line.split()[0] for line in capsys.readouterr().out.splitlines()]
    assert names == ["NAME", "fleet-a", "fleet-b"]


def test_an_api_error_is_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    use(FakeApi(recorded("create_board_denied")), monkeypatch)
    with pytest.raises(SystemExit) as stopped:
        main(["fleets", "list"])
    assert str(stopped.value.code).startswith("NotAllowed: Access was denied")


def test_missing_settings_are_named_without_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S4T_API_URL", "not-a-secret-url")
    with pytest.raises(SystemExit) as stopped:
        main(["boards", "list"])
    message = str(stopped.value.code)
    assert "OS_PASSWORD" in message
    assert "not-a-secret-url" not in message


def type_in(answer: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: answer)


CALL = ["fleets", "run", "fleet-a", "call", "echo", "message=ciao", "times=2"]


def test_fleet_run_asks_first_and_shows_the_result(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = LabApi()
    api.write_answer = httpx.Response(200, json="21 degrees\n\x1b[2J")
    use(api, monkeypatch)
    type_in("yes", monkeypatch)
    with pytest.raises(SystemExit) as stopped:
        main(CALL)
    assert stopped.value.code == 0
    out = capsys.readouterr().out
    assert 'Parameters: {"message": "ciao", "times": 2}' in out
    assert "complete. 2 of 2 boards succeeded" in out
    assert "\x1b" not in out
    assert json.loads(api.writes[0].content)["parameters"] == {"message": "ciao", "times": 2}


@pytest.mark.parametrize("answer", ["no", "", "y"])
def test_anything_but_yes_rejects(
    answer: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = LabApi()
    use(api, monkeypatch)
    type_in(answer, monkeypatch)
    main(CALL)
    assert "Rejected. Nothing was sent." in capsys.readouterr().out
    assert api.writes == []


def test_a_program_can_not_approve(monkeypatch: pytest.MonkeyPatch) -> None:
    api = LabApi()
    use(api, monkeypatch)
    main(["fleets", "propose", *CALL[2:]])
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    [operation] = OperationStore(Path(".s4t")).list()
    for command in (CALL, ["approve", operation.plan.id]):
        with pytest.raises(SystemExit) as stopped:
            main(command)
        assert "Only a human" in str(stopped.value.code)
    assert api.writes == []


def test_propose_approve_and_run_as_separate_commands(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = LabApi()
    use(api, monkeypatch)
    main(["fleets", "propose", "fleet-a", "remove", "echo"])
    assert "WARNING: this removes" in capsys.readouterr().out
    [operation] = OperationStore(Path(".s4t")).list()
    type_in("yes", monkeypatch)
    main(["approve", operation.plan.id])
    assert api.writes == []
    with pytest.raises(SystemExit) as stopped:
        main(["run", operation.plan.id])
    assert stopped.value.code == 0
    assert [write.method for write in api.writes] == ["DELETE", "DELETE"]
    main(["operations"])
    assert "done" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stopped:
        main(["reject", operation.plan.id])
    assert "already done" in str(stopped.value.code)


@pytest.mark.parametrize("extra", ["message", "=x"])
def test_fleet_run_refuses_bad_input(extra: str) -> None:
    with pytest.raises(SystemExit) as stopped:
        main([*CALL, extra])
    assert stopped.value.code == 2


def test_agent(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    api = LabApi()
    use(api, monkeypatch)
    type_in("yes", monkeypatch)
    wanted = {"plugin": "echo", "boards": ["board-a1"], "parameters": {"message": "ciao"}}
    call = ToolCall(name="call_plugin", arguments=wanted)
    llm = ScriptedLLM(
        Reply(Message(role="assistant", tool_calls=[call])),
        Reply(Message(role="assistant", text="Done\x1b[2J")),
    )
    monkeypatch.setattr(cli, "OllamaLLM", lambda _: llm)
    main(["agent", "say ciao on board-a1"])
    out = capsys.readouterr().out
    assert "The agent asks for your approval" in out
    assert "agent:" in out
    assert "1 of 1 boards succeeded" in out
    assert "\x1b" not in out
    assert len(api.writes) == 1


def test_agent_without_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    use(LabApi(), monkeypatch)
    type_in("yes", monkeypatch)
    monkeypatch.setattr(cli, "OllamaLLM", lambda _: ScriptedLLM(LLMError("Start Ollama")))
    with pytest.raises(SystemExit) as stopped:
        main(["agent", "hello"])
    assert stopped.value.code == "LLMError: Start Ollama"
