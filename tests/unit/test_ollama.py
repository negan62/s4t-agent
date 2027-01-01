"""The translation to and from Ollama's API."""

import json
from typing import Any

import httpx
import pytest
from fake_api import settings
from fake_lab import Lab

from s4t_agent.agent import LLMError, Message, OllamaLLM, Reply, Stop, ToolCall
from s4t_agent.tools import Toolbox

OK: dict[str, Any] = {
    "message": {"role": "assistant", "content": "hi"},
    "done_reason": "stop",
    "prompt_eval_count": 50,
    "eval_count": 5,
}
HELLO = [Message(role="user", text="hello")]


class FakeOllama:
    def __init__(self, status: int = 200, **changes: Any) -> None:
        self.answer = httpx.Response(status, json=OK | changes)
        self.body: dict[str, Any] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        self.body = json.loads(request.content)
        return self.answer

    async def chat(self, messages: list[Message], lab: Lab | None = None) -> Reply:
        llm = OllamaLLM(settings(), transport=httpx.MockTransport(self))
        try:
            tools = Toolbox(lab.client, lab.gate).tools if lab else []
            return await llm.chat(messages, tools)
        finally:
            await llm.close()


async def test_a_plain_answer() -> None:
    reply = await FakeOllama().chat(HELLO)
    assert (reply.message.text, reply.stop) == ("hi", Stop.DONE)
    assert (reply.input_tokens, reply.output_tokens, reply.cost_usd) == (50, 5, 0.0)


async def test_what_we_send(lab: Lab) -> None:
    ollama = FakeOllama()
    call = ToolCall(name="list_boards", arguments={})
    history = [
        *HELLO,
        Message(role="assistant", thinking="hm", tool_calls=[call]),
        Message(role="tool", text="{}", tool_name="list_boards"),
    ]
    await ollama.chat(history, lab)
    assert ollama.body["stream"] is False
    assert ollama.body["options"]["num_ctx"] == settings().llm_context
    names = [tool["function"]["name"] for tool in ollama.body["tools"]]
    assert "restart_plugin" in names
    _, assistant, tool = ollama.body["messages"]
    assert assistant["thinking"] == "hm"
    assert assistant["tool_calls"][0]["function"] == {"name": "list_boards", "arguments": {}}
    assert tool == {"role": "tool", "content": "{}", "tool_name": "list_boards"}


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"board": "a"}, {"board": "a"}),
        ('{"board": "a"}', {"board": "a"}),
        (None, {}),
        ("not json", {}),
        ([1], {"": [1]}),
    ],
)
async def test_tool_calls(arguments: object, expected: dict[str, Any]) -> None:
    calls = [{"function": {"name": "get", "arguments": arguments}}]
    reply = await FakeOllama(message={"content": "", "tool_calls": calls}).chat(HELLO)
    assert reply.message.tool_calls == [ToolCall(name="get", arguments=expected)]


async def test_a_cut_off_answer() -> None:
    assert (await FakeOllama(done_reason="length").chat(HELLO)).stop is Stop.CUT_OFF


@pytest.mark.parametrize(
    ("ollama", "message"),
    [
        (FakeOllama(404, error="model not found"), "ollama pull"),
        (FakeOllama(400, error="does not support tools"), "does not support tools"),
        (FakeOllama(200, message=None), "Ollama answered 200"),
        (FakeOllama(prompt_eval_count=16384), "too long"),
    ],
)
async def test_errors_say_what_to_do(ollama: FakeOllama, message: str) -> None:
    with pytest.raises(LLMError, match=message):
        await ollama.chat(HELLO)


async def test_ollama_is_not_running() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    llm = OllamaLLM(settings(), transport=httpx.MockTransport(refuse))
    with pytest.raises(LLMError, match="Start the Ollama app"):
        await llm.chat(HELLO, [])
    await llm.close()
