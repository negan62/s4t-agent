import json
from pathlib import Path

import httpx
import pytest
from fake_api import FakeApi, recorded

from s4t_agent import cli
from s4t_agent.cli import main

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


def test_fleet_run_shows_a_partial_result(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FakeApi(
        recorded("list_fleets"),
        recorded("list_fleet_boards_by_id"),
        httpx.Response(200, json={"requests": []}),
        httpx.Response(200, json="21 degrees\n\x1b[2J"),
        recorded("board_offline"),
    )
    use(api, monkeypatch)
    with pytest.raises(SystemExit) as stopped:
        main(["fleets", "run", "fleet-a", "call", "echo", "message=ciao", "times=2"])
    assert stopped.value.code == 1
    out = capsys.readouterr().out
    assert "partial. 1 of 2 boards succeeded" in out
    assert "Offline, nothing sent: board-a" in out
    assert "\x1b" not in out
    body = json.loads(api.requests[-1].content)
    assert body["parameters"] == {"message": "ciao", "times": 2}


@pytest.mark.parametrize("extra", ["message", "=x", "--board-seconds=0", "--total-seconds=nan"])
def test_fleet_run_refuses_bad_input(extra: str) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["fleets", "run", "fleet-a", "call", "echo", extra])
    assert stopped.value.code == 2
