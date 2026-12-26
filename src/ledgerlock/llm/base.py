"""The provider-neutral shapes every model provider returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def to_json(self) -> dict:
        return {"in": self.input_tokens, "out": self.output_tokens, "cache_read": self.cache_read_tokens,
                "cache_write": self.cache_write_tokens}


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class ToolResult:
    tool_use_id: str
    content: str
    is_error: bool = False


@dataclass
class ReadResult:
    data: dict | None  # parsed JSON, or None when the model refused or failed
    model: str
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = ""
    error: str | None = None


@dataclass
class Turn:
    tool_calls: list[ToolCall]
    text: str
    stop_reason: str  # tool_use | end_turn | refusal | max_tokens | error
    model: str
    usage: Usage = field(default_factory=Usage)
    error: str | None = None

    def to_json(self) -> dict:
        return {"tool_calls": [{"id": c.id, "name": c.name, "input": c.input} for c in self.tool_calls],
                "text": self.text[:2000], "stop_reason": self.stop_reason, "model": self.model,
                "usage": self.usage.to_json(), "error": self.error}


class ClerkSession(Protocol):
    async def send(self, user_text: str) -> Turn: ...
    async def send_results(self, results: list[ToolResult]) -> Turn: ...


class Provider(Protocol):
    name: str
    reader_model: str
    clerk_model: str

    async def read(self, system: str, user: str, schema: dict, *, case_key: str) -> ReadResult: ...
    def clerk(self, system: str, tools: list[dict], *, case_key: str) -> ClerkSession: ...
