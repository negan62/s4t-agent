"""What really happened, built by code. It goes under the model's text, which can be wrong."""

from typing import Any

from s4t_agent.agent.loop import AgentRun, Ending
from s4t_agent.text import clean_lines, table


def report(run: AgentRun) -> str:
    parts = []
    if run.answer:
        parts.append(clean_lines(run.answer))
    if run.ending is not Ending.ANSWERED:
        parts.append(f"The agent stopped early. {run.ending}.")
    parts.append("--- Checked by code, not by the model ---")
    if run.boards:
        rows = [(b["name"], b["status"], b["fleet"] or "-") for b in run.boards]
        parts.append(
            f"Boards when the agent last looked:\n{table(('BOARD', 'STATUS', 'FLEET'), rows)}"
        )
    if not run.changes:
        parts.append("Nothing was changed.")
    for change in run.changes:
        what = f"{change.operation['action']} of {change.operation['plugin']}"
        if change.result:
            parts.append(result_text(change.result))
        elif change.approved:
            parts.append(f"{what}: approved, but it did not run. {change.problem}")
        else:
            parts.append(f"{what}: you rejected it. Nothing was sent.")
    return "\n\n".join(parts)


def result_text(result: dict[str, Any]) -> str:
    rows = [
        (
            board["board"],
            board["outcome"],
            f"{board['seconds']:.1f}",
            " | ".join(filter(None, (board["output"], board["reason"]))),
        )
        for board in result["boards"]
    ]
    return f"{table(('BOARD', 'RESULT', 'SECONDS', 'DETAILS'), rows)}\n\n{result['summary']}"
