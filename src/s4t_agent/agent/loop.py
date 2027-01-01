"""The agent: a model that chooses tools, inside limits that it can't change."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from s4t_agent.agent.llm import LLM, Message, Reply, Stop, ToolCall
from s4t_agent.agent.prompt import SYSTEM
from s4t_agent.agent.trace import Trace
from s4t_agent.fleet import Outcome
from s4t_agent.policy import Risk
from s4t_agent.tools import Toolbox, ToolResult

# The loop itself runs an operation right after the human approved it.
NOT_FOR_THE_MODEL = {"run_approved_operation", "get_operation"}
MAX_RESULT_LETTERS = 6000

type AskHuman = Callable[[str], Awaitable[bool]]


@dataclass(frozen=True)
class AgentLimits:
    steps: int = 15  # calls to the model
    tokens: int = 200_000  # in and out, over all steps
    seconds: float = 900  # without the time that the human needs


class Ending(StrEnum):
    ANSWERED = "answered"
    STEPS = "It reached the maximum number of steps"
    TOKENS = "It reached the maximum number of tokens"
    SECONDS = "It reached the time limit"
    CUT_OFF = "The model's answer was too long and was cut off"
    REFUSED = "The model refused"
    EMPTY = "The model gave no answer"


@dataclass
class Change:
    """One proposed operation. Code fills this in, so the model can't change what it says."""

    operation: dict[str, Any]
    approved: bool
    result: dict[str, Any] | None = None  # as in tools.toolbox.describe_result
    problem: str = ""


@dataclass
class AgentRun:
    goal: str
    answer: str = ""
    ending: Ending = Ending.ANSWERED
    changes: list[Change] = field(default_factory=list)
    boards: list[dict[str, Any]] = field(default_factory=list)  # from the last list_boards
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


class Agent:
    def __init__(
        self,
        llm: LLM,
        toolbox: Toolbox,
        ask_human: AskHuman,
        trace: Trace,
        *,
        limits: AgentLimits | None = None,
        show: Callable[[str], None] = lambda _: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._llm = llm
        self._toolbox = toolbox
        self._ask_human = ask_human
        self._trace = trace
        self._limits = limits or AgentLimits()
        self._show = show
        self._clock = clock
        self._tools = {t.name: t for t in toolbox.tools if t.name not in NOT_FOR_THE_MODEL}
        self._waited = 0.0  # for the human
        self._closed: dict[str, str] = {}  # calls that may not be repeated, and why

    async def run(self, goal: str) -> AgentRun:
        """Work on one goal. Use a new Agent for the next one."""
        run = AgentRun(goal=goal)
        started = self._clock()
        self._trace.write("goal", text=goal, model=self._llm.name)
        try:
            run.ending = await self._loop(run, started)
        finally:
            run.seconds = round(self._clock() - started - self._waited, 1)
            self._trace.write(
                "end",
                ending=run.ending.name,
                answer=run.answer,
                steps=run.steps,
                input_tokens=run.input_tokens,
                output_tokens=run.output_tokens,
                cost_usd=run.cost_usd,
                seconds=run.seconds,
            )
        return run

    async def _loop(self, run: AgentRun, started: float) -> Ending:
        messages = [Message(role="system", text=SYSTEM), Message(role="user", text=run.goal)]
        asked_again = False
        while True:
            left = self._limits.seconds - (self._clock() - started - self._waited)
            if left <= 0:
                return Ending.SECONDS
            if run.steps >= self._limits.steps:
                return Ending.STEPS
            if run.input_tokens + run.output_tokens >= self._limits.tokens:
                return Ending.TOKENS
            try:
                # Only the model gets this time limit. A running board operation has its own.
                async with asyncio.timeout(left):
                    reply = await self._ask_model(run, messages)
            except TimeoutError:
                return Ending.SECONDS
            messages.append(reply.message)
            if reply.stop is Stop.CUT_OFF:
                return Ending.CUT_OFF  # half a tool call must not run
            if reply.stop is Stop.REFUSED:
                run.answer = reply.message.text
                return Ending.REFUSED
            if not reply.message.tool_calls:
                run.answer = reply.message.text.strip()
                if run.answer:
                    return Ending.ANSWERED
                if asked_again:
                    return Ending.EMPTY
                asked_again = True
                messages.append(Message(role="user", text="Please continue, or give your answer."))
                continue
            for call in reply.message.tool_calls:  # one after the other, in the model's order
                result = await self._use_tool(run, call)
                messages.append(
                    Message(
                        role="tool", text=_text(result), tool_name=call.name, tool_call_id=call.id
                    )
                )

    async def _ask_model(self, run: AgentRun, messages: list[Message]) -> Reply:
        run.steps += 1
        started = self._clock()
        reply = await self._llm.chat(messages, list(self._tools.values()))
        run.input_tokens += reply.input_tokens
        run.output_tokens += reply.output_tokens
        run.cost_usd += reply.cost_usd
        self._trace.write(
            "model",
            step=run.steps,
            message=reply.message.model_dump(exclude_defaults=True),
            stop=reply.stop,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            seconds=round(self._clock() - started, 1),
        )
        return reply

    async def _use_tool(self, run: AgentRun, call: ToolCall) -> ToolResult:
        self._show(f"{call.name} {json.dumps(call.arguments, ensure_ascii=False)}")
        started, waited = self._clock(), self._waited
        result = await self._decide_and_run(run, call)
        self._trace.write(
            "tool",
            name=call.name,
            arguments=call.arguments,
            result=result.model_dump(mode="json"),
            seconds=round(self._clock() - started - (self._waited - waited), 1),
        )
        return result

    async def _decide_and_run(self, run: AgentRun, call: ToolCall) -> ToolResult:
        tool = self._tools.get(call.name)
        if tool is None:
            known = ", ".join(self._tools)
            return ToolResult(ok=False, error="UnknownTool", message=f"Use one of: {known}")
        key = json.dumps([call.name, call.arguments], sort_keys=True)
        if key in self._closed:
            return ToolResult(ok=False, error="NotRepeated", message=self._closed[key])
        result = await self._toolbox.run(call.name, call.arguments)
        if tool.risk is Risk.READ:
            if call.name == "list_boards" and result.ok:
                run.boards = result.data["boards"]
            return result
        if not result.ok:
            return result

        operation = result.data
        operation_id = operation["operation_id"]
        asked = self._clock()
        approved = await self._ask_human(operation_id)
        self._waited += self._clock() - asked
        self._trace.write("human", operation_id=operation_id, approved=approved)
        change = Change(operation=operation, approved=approved)
        run.changes.append(change)
        if not approved:
            self._closed[key] = "The human already rejected this. Don't ask again."
            return ToolResult(
                ok=False, error="Rejected", message="The human rejected it. Nothing was sent."
            )
        done = await self._toolbox.run("run_approved_operation", {"operation_id": operation_id})
        if not done.ok:
            change.problem = done.message or "It could not run"
            return done
        change.result = done.data
        if any(board["outcome"] == Outcome.UNKNOWN for board in done.data["boards"]):
            self._closed[key] = "Some results are unknown, so this must not be repeated."
        return done


def _text(result: ToolResult) -> str:
    text = json.dumps(result.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False)
    if len(text) > MAX_RESULT_LETTERS:
        return text[:MAX_RESULT_LETTERS] + " ... [the rest was cut off]"
    return text
