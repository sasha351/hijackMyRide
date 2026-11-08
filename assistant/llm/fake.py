"""Zero-cost rule-based stand-in for the LLM. Use for development and tests.

It is NOT a model: it exists so the loop, translator, and logging can be built
and tested without spending API quota.
"""
from __future__ import annotations

import re

from ..contract import Command
from .base import ModelTurn


class FakeClient:
    model_id = "fake-rules-v1"

    def start(self, system, user, tools):
        self.user = user.lower()
        self.results: list[dict] = []
        self.turn = 0

    def step(self) -> ModelTurn:
        self.turn += 1
        if self.turn == 1:
            m = re.search(r"\b(\d{1,3})\b", self.user)
            if "volume" in self.user and m:
                return ModelTurn(None, [Command("set_media_volume", {"level": int(m.group(1))}, "c1")], self.model_id)
            if any(w in self.user for w in ("louder", "quieter", "volume", "state")):
                return ModelTurn(None, [Command("get_vehicle_state", {}, "c1")], self.model_id)
            return ModelTurn("I can only help with media volume right now.", [], self.model_id)
        if self.turn == 2 and self.results and ("louder" in self.user or "quieter" in self.user):
            vol = self.results[-1].get("state_after", {}).get("media_volume", 0)
            new = vol + (3 if "louder" in self.user else -3)
            return ModelTurn(None, [Command("set_media_volume", {"level": new}, "c2")], self.model_id)
        last = self.results[-1] if self.results else {}
        if last.get("accepted"):
            return ModelTurn(f"Done. Volume is {last['state_after']['media_volume']}.", [], self.model_id)
        return ModelTurn(f"Sorry, that failed: {last.get('error')}", [], self.model_id)

    def add_tool_results(self, results):
        self.results.extend(r for _, r in results)
