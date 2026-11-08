"""Provider-neutral interface so the agent loop doesn't care which LLM runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..contract import Command


@dataclass
class ModelTurn:
    text: str | None
    calls: list[Command]
    model_version: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw: Any = None  # provider-specific content, passed back verbatim next turn


class LLMClient(Protocol):
    model_id: str

    def start(self, system: str, user: str, tools: list[dict]) -> None: ...
    def step(self) -> ModelTurn: ...
    def add_tool_results(self, results: list[tuple[Command, dict]]) -> None: ...
