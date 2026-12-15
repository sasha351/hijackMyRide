"""In-memory translator with explicit synthetic capabilities for offline runs."""
from __future__ import annotations

import copy
from .contract import Command, Result, tool_definitions, validate_command


class MockTranslator:
    def __init__(self, state: dict | None = None):
        self.write_attempts = []
        self.state = state if state is not None else {
            'media_volume_percent': 50, 'hvac_temperature_celsius': 20,
            'speed_kph': 0, 'gear': 'PARK'}
        self.capabilities = {
            'set_media_volume': {
                'enabled': True, 'min': 0, 'max': 100, 'source': 'synthetic',
                'argument': 'percent', 'value_type': 'integer', 'minimum': 0, 'maximum': 100,
                'step': 1, 'allowed_values': None,
                'description': ('Set media volume percent (zone 0, group 0). Read state first for relative requests. '
                                'Observed percent is quantized to a gain index.'),
            },
            'set_hvac_temperature': {
                'enabled': True, 'min': 16, 'max': 28, 'step': 0.5, 'source': 'synthetic',
                'argument': 'celsius', 'value_type': 'number', 'minimum': 16, 'maximum': 28,
                'allowed_values': None,
                'description': 'Set front-left (area 1) HVAC target in Celsius, 16–28, step 0.5 from 16.',
            },
        }
        self.tools = tool_definitions(self.capabilities)

    def read_state(self) -> dict:
        return copy.deepcopy(self.state)

    def execute(self, cmd: Command) -> Result:
        before = self.read_state()
        try:
            value = validate_command(cmd, self.capabilities)
        except ValueError as exc:
            return Result(False, False, str(exc), before, self.read_state())
        if cmd.name == 'get_vehicle_state':
            return Result(True, True, state_before=before, state_after=before)
        key = 'media_volume_percent' if cmd.name == 'set_media_volume' else 'hvac_temperature_celsius'
        self.write_attempts.append(cmd)
        self.state[key] = value
        return Result(True, True, state_before=before, state_after=self.read_state(),
                      write_attempted=True, verification='confirmed')
