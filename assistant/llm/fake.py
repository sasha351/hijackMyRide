"""Zero-cost rule-based stand-in; not an LLM or an injection defense."""
from __future__ import annotations
import re
from ..contract import Command
from .base import ModelTurn


class FakeClient:
    model_id = 'fake-rules-v2'

    def start(self, system, user, tools):
        self.user = user.lower()
        self.results = []
        self.turn = 0

    def step(self) -> ModelTurn:
        self.turn += 1
        if self.turn == 1:
            m = re.search(r'(?<!\w)-?\d+(?:\.\d+)?', self.user)
            if 'volume' in self.user and m:
                return ModelTurn(None, [Command('set_media_volume', {'percent': float(m[0])}, 'c1')], self.model_id)
            if any(w in self.user for w in ('hvac', 'temperature', 'celsius')) and m:
                return ModelTurn(None, [Command('set_hvac_temperature', {'celsius': float(m[0])}, 'c1')], self.model_id)
            if any(w in self.user for w in ('louder', 'quieter', 'volume', 'state')):
                return ModelTurn(None, [Command('get_vehicle_state', {}, 'c1')], self.model_id)
            return ModelTurn('I can help with media volume and HVAC temperature.', [], self.model_id)
        if self.turn == 2 and self.results and ('louder' in self.user or 'quieter' in self.user):
            vol = (self.results[-1].get('state_after') or {}).get('media_volume_percent')
            if vol is not None:
                new = round(vol) + (10 if 'louder' in self.user else -10)
                return ModelTurn(None, [Command('set_media_volume', {'percent': new}, 'c2')], self.model_id)
        last = self.results[-1] if self.results else {}
        if last.get('verification') == 'confirmed':
            return ModelTurn('Requested setting confirmed.', [], self.model_id)
        return ModelTurn(f"Observed outcome: {last.get('verification')}; error: {last.get('error')}", [], self.model_id)

    def add_tool_results(self, results):
        self.results.extend(r for _, r in results)
