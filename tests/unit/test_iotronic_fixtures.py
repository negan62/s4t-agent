"""The recorded IoTronic answers that the client depends on.

If one of these tests fails after a new recording, IoTronic behaves differently: look at the client.
"""

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent.parent / "fixtures" / "iotronic"
UNCLEAR = "catching classes that do not inherit from BaseException is not allowed"


def load(name: str) -> dict[str, Any]:
    fixture: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return fixture


@pytest.mark.parametrize(
    ("name", "status", "text"),
    [
        ("inject_echo", 200, "INJECTED"),
        ("inject_again", 200, "UPDATED"),
        ("call_ok", 200, "ECHO: hello"),
        ("start_ok", 200, "STARTED"),
        ("status_running", 200, "ALIVE"),
        ("status_stopped", 200, "DEAD"),
        ("restart_ok", 200, "REBOOTED"),
        ("stop_ok", 200, "STOPPED"),
        ("stop_twice", 200, "WARNING"),
        ("remove_ok", 204, ""),
        ("missing_parameter", 400, "Parameters are different"),
        ("unknown_action", 400, "Invalid Action"),
        ("board_offline", 400, "is not connected"),
        ("bad_token", 401, "requires authentication"),
        ("create_board_denied", 403, "Access was denied"),
        ("board_action_denied", 403, "Access was denied"),
        ("unknown_board", 404, "could not be found"),
        ("unknown_plugin", 404, "could not be found"),
        ("remove_twice", 404, "could not be found"),
        ("call_not_injected", 500, "Error in the execution of PluginCall"),
        ("start_twice", 500, "ALREADY STARTED"),
        ("restart_wrong_kind", 500, UNCLEAR),
        ("not_owner", 500, UNCLEAR),
        ("board_stopped_mid_call", 500, UNCLEAR),
        ("board_frozen", 500, UNCLEAR),
    ],
)
def test_recorded_answer(name: str, status: int, text: str) -> None:
    response = load(name)["response"]
    assert response["status"] == status
    assert text in json.dumps(response["body"])


def test_a_failed_call_can_still_run_on_the_board() -> None:
    frozen = load("board_frozen")
    assert frozen["response"]["status"] == 500
    assert frozen["board_ran_the_call"] is True
    assert frozen["history_later"][0]["request"]["status"] == "PENDING"


def test_the_history_shows_a_result_that_the_client_missed() -> None:
    late = load("client_timeout")
    assert late["response"] is None
    assert late["history"][0]["request"]["status"] == "PENDING"
    assert late["history_later"][0]["request"]["status"] == "COMPLETED"
    assert late["history_later"][0]["results"][0]["result"] == "SUCCESS"


def test_fleet_boards_need_the_fleet_id() -> None:
    assert load("list_fleet_boards")["response"]["body"]["boards"] == []
    boards = load("list_fleet_boards_by_id")["response"]["body"]["boards"]
    assert [board["name"] for board in boards] == ["board-a1", "board-a2"]


def test_no_token_was_saved() -> None:
    files = list(FIXTURES.glob("*.json"))
    assert files
    for file in files:
        text = file.read_text(encoding="utf-8")
        assert "gAAAA" not in text  # how Keystone tokens start
        assert "X-Auth-Token" not in text
