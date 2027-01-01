"""The small interface between the agent and a language model."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from s4t_agent.tools import Tool


class LLMError(Exception):
    """The model can't be used. The message says what to do."""


class Stop(StrEnum):
    DONE = "done"
    CUT_OFF = "cut_off"  # the answer reached its maximum length
    REFUSED = "refused"  # the model declined. Local models normally just say so in the text


class ToolCall(BaseModel):
    name: str
    arguments: dict[str, Any]
    id: str = ""  # some providers match results by ID, others by order


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    text: str = ""
    thinking: str = ""
    tool_calls: list[ToolCall] = []
    tool_name: str = ""  # for role "tool"
    tool_call_id: str = ""


@dataclass(frozen=True)
class Reply:
    message: Message
    stop: Stop = Stop.DONE
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class LLM(Protocol):
    name: str

    async def chat(self, messages: Sequence[Message], tools: Sequence[Tool]) -> Reply: ...


class ScriptedLLM:
    """A fake model for tests. It gives the prepared replies in order and keeps what it saw."""

    name = "scripted"

    def __init__(self, *replies: Reply | Exception) -> None:
        self._replies = iter(replies)
        self.closed = False
        self.seen: list[list[Message]] = []
        self.tools: list[str] = []

    async def chat(self, messages: Sequence[Message], tools: Sequence[Tool]) -> Reply:
        self.seen.append(list(messages))
        self.tools = [tool.name for tool in tools]
        reply = next(self._replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def close(self) -> None:
        self.closed = True
