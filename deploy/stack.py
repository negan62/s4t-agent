# ruff: noqa: S310, S603, S607
"""Run a local Stack4Things with four virtual boards. For a private lab only.

uv run python deploy/stack.py up      start everything and register the boards
uv run python deploy/stack.py test    inject and call a plugin on every board
uv run python deploy/stack.py status  list the boards
uv run python deploy/stack.py down    stop, and keep the data
uv run python deploy/stack.py reset   stop, and delete this lab's data
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
UPSTREAM = HERE / "upstream"
UPSTREAM_URL = "https://github.com/MDSLab/Stack4Things_DockerCompose_deployment"
UPSTREAM_COMMIT = "3b106f1f0620ec5c7ec3603105373f33e8ef6a5e"

PROJECT = "s4t-lab"
KEYSTONE = "http://127.0.0.1:5000/v3"
IOTRONIC = "http://127.0.0.1:8812/v1"

# Lab passwords. The admin one is fixed by the public deployment.
ADMIN = ("admin", "s4t", "admin")
AGENT = ("s4t-agent", "agent-lab", "agents")
SETUP_ROLE = "admin_iot_project"  # may create boards
AGENT_ROLE = "user_iot"

BOARDS = {
    "board-a1": "fleet-a",
    "board-a2": "fleet-a",
    "board-b1": "fleet-b",
    "board-b2": "fleet-b",
}

PING = {"action": "DevicePing", "parameters": {}}

# Name: (file in plugins/, returns a result when called, parameters with their defaults)
PLUGINS: dict[str, tuple[str, bool, dict[str, Any]]] = {
    "echo": ("echo.py", True, {"message": "hi"}),
    "slow-echo": ("slow_echo.py", True, {"message": "hi", "seconds": 1}),
    "heartbeat": ("heartbeat.py", False, {}),
}


def compose(*args: str) -> None:
    fetch_upstream()
    files = [UPSTREAM / "docker-compose.yml", HERE / "compose.override.yml"]
    command = ["docker", "compose", "-p", PROJECT, "--project-directory", str(UPSTREAM)]
    for file in files:
        command += ["-f", str(file)]
    subprocess.run([*command, *args], check=True)


def fetch_upstream() -> None:
    if not UPSTREAM.exists():
        # Windows line endings would break the configuration files inside the containers.
        clone = ["git", "clone", "--quiet", "-c", "core.autocrlf=false"]
        subprocess.run([*clone, UPSTREAM_URL, str(UPSTREAM)], check=True)
    git = ["git", "-C", str(UPSTREAM)]
    subprocess.run([*git, "checkout", "--quiet", UPSTREAM_COMMIT], check=True)


def http(
    method: str, url: str, token: str = "", body: Any = None, timeout: float = 130
) -> tuple[int, Any, Any]:
    headers = {"Content-Type": "application/json", "X-Auth-Token": token}
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, text, reply = response.status, response.read().decode(), response.headers
    except urllib.error.HTTPError as error:
        status, text, reply = error.code, error.read().decode(), error.headers
    try:
        return status, json.loads(text), reply
    except ValueError:
        return status, text, reply


def must(method: str, url: str, token: str = "", body: Any = None) -> Any:
    status, reply, _ = http(method, url, token, body)
    if status >= 400:
        sys.exit(f"{method} {url} failed with {status}: {reply}")
    return reply


def login(user: str, password: str, project: str) -> str:
    domain = {"id": "default"}
    identity = {
        "methods": ["password"],
        "password": {"user": {"name": user, "domain": domain, "password": password}},
    }
    scope = {"project": {"name": project, "domain": domain}}
    body = {"auth": {"identity": identity, "scope": scope}}
    status, reply, headers = http("POST", f"{KEYSTONE}/auth/tokens", body=body)
    if status != 201:
        sys.exit(f"Keystone login failed for {user} with {status}: {reply}")
    return str(headers["X-Subject-Token"])


def find_or_create(kind: str, name: str, token: str, extra: dict[str, Any]) -> str:
    found = must("GET", f"{KEYSTONE}/{kind}s?name={name}", token)[f"{kind}s"]
    if not found:
        body = {kind: {"name": name, "domain_id": "default", **extra}}
        found = [must("POST", f"{KEYSTONE}/{kind}s", token, body)[kind]]
    return str(found[0]["id"])


def seed() -> None:
    admin = login(*ADMIN)
    user, password, project = AGENT
    project_id = find_or_create("project", project, admin, {})
    user_id = find_or_create("user", user, admin, {"password": password})
    roles = {role["name"]: role["id"] for role in must("GET", f"{KEYSTONE}/roles", admin)["roles"]}
    grants = f"{KEYSTONE}/projects/{project_id}/users/{user_id}/roles"
    must("PUT", f"{grants}/{roles[AGENT_ROLE]}", admin)
    must("PUT", f"{grants}/{roles[SETUP_ROLE]}", admin)
    try:
        agent = login(*AGENT)
        fleets = {f["name"]: f["uuid"] for f in must("GET", f"{IOTRONIC}/fleets", agent)["fleets"]}
        for name in sorted(set(BOARDS.values()) - set(fleets)):
            fleets[name] = must("POST", f"{IOTRONIC}/fleets", agent, {"name": name})["uuid"]
        known = {board["name"] for board in must("GET", f"{IOTRONIC}/boards", agent)["boards"]}
        for name, fleet in BOARDS.items():
            if name not in known:
                place = {"latitude": "38.19", "longitude": "15.55", "altitude": "0"}
                board = {
                    "name": name,
                    "code": f"lab-{name}",
                    "type": "virtual",
                    "fleet": fleets[fleet],
                    "location": [place],
                }
                must("POST", f"{IOTRONIC}/boards", agent, board)
        plugins = must("GET", f"{IOTRONIC}/plugins", agent)["plugins"]
        uploaded = {plugin["name"] for plugin in plugins}
        for name, (file, callable_, parameters) in PLUGINS.items():
            if name not in uploaded:
                plugin = {
                    "name": name,
                    "code": (HERE.parent / "plugins" / file).read_text(encoding="utf-8"),
                    "callable": callable_,
                    "public": False,
                    "parameters": parameters,
                }
                must("POST", f"{IOTRONIC}/plugins", agent, plugin)
    finally:
        # The agent must not keep the right to create boards.
        must("DELETE", f"{grants}/{roles[SETUP_ROLE]}", admin)


def status() -> dict[str, str]:
    boards = must("GET", f"{IOTRONIC}/boards", login(*AGENT))["boards"]
    return {board["name"]: board["status"] for board in boards}


def wait_for_conductor() -> None:
    """The API answers reads before the conductor listens. A write sent too early is lost."""
    queues = ["docker", "exec", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "consumers"]
    print("Waiting for the IoTronic conductor...")
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        listed = subprocess.run(queues, check=False, capture_output=True, text=True).stdout
        if ["iotronic.conductor_manager", "1"] in [line.split() for line in listed.splitlines()]:
            return
        time.sleep(2)
    sys.exit("The conductor did not start. Try: docker logs iotronic-conductor")


def up() -> None:
    # The boards start last, because they can only connect once they are registered.
    compose(
        "up",
        "-d",
        "crossbar",
        "ca_service",
        "iotronic-wagent",
        "iotronic-wstun",
        "iotronic-ui",
        "rabbitmq-setup",
    )
    wait_for_conductor()
    seed()
    compose("up", "-d", *BOARDS)
    print("Waiting for the boards to connect...")
    # A stored "online" can be out of date after a restart, so ask each board to answer.
    # IoTronic lets only an admin ping a board.
    admin = login(*ADMIN)
    deadline = time.monotonic() + 240
    for name in BOARDS:
        while http("POST", f"{IOTRONIC}/boards/{name}/action", admin, PING)[0] != 200:
            if time.monotonic() > deadline:
                sys.exit(f"{name} does not answer. Try: docker logs {name}")
            time.sleep(3)
        print(f"{name} answers")


def test() -> None:
    agent = login(*AGENT)
    failed = False
    for name in BOARDS:
        url = f"{IOTRONIC}/boards/{name}/plugins"
        code, reply, _ = http("PUT", url, agent, {"plugin": "echo", "onboot": False})
        if code == 200:
            call = {"action": "PluginCall", "parameters": {"message": f"hello from {name}"}}
            code, reply, _ = http("POST", f"{url}/echo", agent, call)
        failed = failed or code != 200
        print(name, code, reply)
    sys.exit(1 if failed else 0)


def main() -> None:
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "up":
        up()
    elif command == "test":
        test()
    elif command == "status":
        print(status())
    elif command == "down":
        compose("down")
    elif command == "reset":
        compose("down", "--volumes")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
