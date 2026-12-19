"""A scripted stand-in for the Anthropic Messages API. No network, real SDK types."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from typing import Any

from anthropic.types.beta import BetaMessage, BetaTextBlock, BetaToolUseBlock, BetaUsage

_ids = itertools.count(1)


def text(value: str) -> BetaTextBlock:
    return BetaTextBlock(type="text", text=value)


def tool_use(name: str, tool_input: dict[str, Any] | None = None) -> BetaToolUseBlock:
    return BetaToolUseBlock(
        type="tool_use", id=f"toolu_{next(_ids):04d}", name=name, input=tool_input or {}
    )


def message(*blocks: Any, stop_reason: str | None = None) -> BetaMessage:
    if stop_reason is None:
        has_tool = any(getattr(b, "type", "") == "tool_use" for b in blocks)
        stop_reason = "tool_use" if has_tool else "end_turn"
    return BetaMessage(
        id=f"msg_{next(_ids):04d}",
        type="message",
        role="assistant",
        model="fake-model",
        content=list(blocks),
        stop_reason=stop_reason,
        stop_sequence=None,
        usage=BetaUsage(input_tokens=100, output_tokens=20),
    )


Step = BetaMessage | Exception | Callable[[list[dict[str, Any]]], BetaMessage]


class ScriptedClient:
    """Returns the scripted responses in order; a step may be a function of the messages."""

    def __init__(self, steps: list[Step]):
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []

    def create(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]):
        self.requests.append(
            {"system": system, "tools": tools, "messages": [dict(m) for m in messages]}
        )
        if not self.steps:
            raise AssertionError("The agent asked for more turns than the script has.")
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return step(messages)
        return step


def last_tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    content = messages[-1]["content"]
    return content if isinstance(content, list) else []
