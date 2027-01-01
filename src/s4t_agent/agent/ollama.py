"""A free model on this computer, through Ollama's own API (https://docs.ollama.com/api/chat)."""

import json
from collections.abc import Sequence
from typing import Any

import httpx

from s4t_agent.agent.llm import LLMError, Message, Reply, Stop, ToolCall
from s4t_agent.config import Settings
from s4t_agent.tools import Tool

MAX_ANSWER_TOKENS = 4096


class OllamaLLM:
    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.name = settings.llm_model
        self._context = settings.llm_context
        self._think = settings.llm_think
        # A model on a laptop can need minutes. The agent has its own time limit.
        timeout = httpx.Timeout(None, connect=5)
        self._http = httpx.AsyncClient(
            base_url=str(settings.ollama_url), timeout=timeout, transport=transport
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def chat(self, messages: Sequence[Message], tools: Sequence[Tool]) -> Reply:
        body: dict[str, Any] = {
            "model": self.name,
            "messages": [_to_ollama(message) for message in messages],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.input_schema,
                    },
                }
                for tool in tools
            ],
            "stream": False,
            "think": self._think,
            "keep_alive": "15m",
            "options": {
                "num_ctx": self._context,
                "num_predict": MAX_ANSWER_TOKENS,
                "temperature": 0,
                "seed": 1,
            },
        }
        try:
            response = await self._http.post("/api/chat", json=body)
        except httpx.ConnectError as error:
            raise LLMError("Ollama is not running. Start the Ollama app first.") from error
        except httpx.RequestError as error:
            raise LLMError(f"Ollama did not answer: {type(error).__name__}") from error
        try:
            reply = response.json()
        except ValueError:
            reply = {}
        if response.status_code == 404:
            raise LLMError(f"The model is not on this computer. Run: ollama pull {self.name}")
        if response.status_code != 200 or not isinstance(reply.get("message"), dict):
            reason = reply.get("error", "no explanation")
            raise LLMError(f"Ollama answered {response.status_code}: {reason}")
        used = int(reply.get("prompt_eval_count") or 0), int(reply.get("eval_count") or 0)
        if sum(used) >= self._context:
            # Ollama silently drops the oldest messages, and with them our rules.
            raise LLMError("The conversation is too long for the model. Raise LLM_CONTEXT.")
        return Reply(
            message=_from_ollama(reply["message"]),
            stop=Stop.CUT_OFF if reply.get("done_reason") == "length" else Stop.DONE,
            input_tokens=used[0],
            output_tokens=used[1],
        )


def _to_ollama(message: Message) -> dict[str, Any]:
    item: dict[str, Any] = {"role": message.role, "content": message.text}
    if message.thinking:
        item["thinking"] = message.thinking
    if message.tool_calls:
        item["tool_calls"] = [
            {"type": "function", "function": {"name": call.name, "arguments": call.arguments}}
            for call in message.tool_calls
        ]
    if message.role == "tool":
        item["tool_name"] = message.tool_name
    return item


def _from_ollama(item: dict[str, Any]) -> Message:
    calls = []
    for call in item.get("tool_calls") or []:
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if isinstance(arguments, str):  # small models sometimes send JSON inside a string
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = None
        if not isinstance(arguments, dict):
            arguments = {"": arguments} if arguments else {}  # our own check will explain it
        calls.append(ToolCall(name=str(function.get("name")), arguments=arguments))
    return Message(
        role="assistant",
        text=item.get("content") or "",
        thinking=item.get("thinking") or "",
        tool_calls=calls,
    )
