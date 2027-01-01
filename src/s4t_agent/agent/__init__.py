"""The agent: a hand-written tool loop around one language model."""

from s4t_agent.agent.llm import LLM, LLMError, Message, Reply, ScriptedLLM, Stop, ToolCall
from s4t_agent.agent.loop import Agent, AgentLimits, AgentRun, Ending
from s4t_agent.agent.ollama import OllamaLLM
from s4t_agent.agent.report import report
from s4t_agent.agent.trace import Trace

__all__ = [
    "LLM",
    "Agent",
    "AgentLimits",
    "AgentRun",
    "Ending",
    "LLMError",
    "Message",
    "OllamaLLM",
    "Reply",
    "ScriptedLLM",
    "Stop",
    "ToolCall",
    "Trace",
    "report",
]
