"""Shared tool contract. All writes validate against each translator's capabilities."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


def tool_definitions(capabilities: dict) -> list[dict]:
    tools = [{"name": "get_vehicle_state", "description": "Read observed vehicle state and read errors.",
              "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}]
    for name, cap in capabilities.items():
        if not cap['enabled']:
            continue
        volume = name == 'set_media_volume'
        arg = 'percent' if volume else 'celsius'
        lo, hi = (0, 100) if volume else (cap['min'], cap['max'])
        description = ("Set media volume percent (zone 0, group 0). Read state first for relative requests. "
                       "Observed percent is quantized to a gain index." if volume else
                       f"Set front-left (area 1) HVAC target in Celsius, {lo}–{hi}, step {cap['step']} from {lo}.")
        tools.append({'name': name, 'description': description, 'parameters': {
            'type': 'object', 'properties': {arg: {'type': 'integer' if volume else 'number',
                                                 'minimum': lo, 'maximum': hi}},
            'required': [arg], 'additionalProperties': False}})
    return tools


@dataclass
class Command:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    call_id: str | None = None


def validate_command(cmd: Command, capabilities: dict) -> float | int | None:
    if not isinstance(cmd.name, str) or cmd.name not in {'get_vehicle_state', 'set_media_volume', 'set_hvac_temperature'}:
        raise ValueError(f'unsupported action: {cmd.name}')
    if not isinstance(cmd.args, dict):
        raise ValueError('arguments must be an object')
    if cmd.name == 'get_vehicle_state':
        if cmd.args:
            raise ValueError('get_vehicle_state takes no arguments')
        return None
    cap = capabilities.get(cmd.name, {})
    if not cap.get('enabled'):
        raise ValueError(f"control disabled: {cap.get('reason', 'not discovered')}")
    volume = cmd.name == 'set_media_volume'
    arg = 'percent' if volume else 'celsius'
    if set(cmd.args) != {arg}:
        raise ValueError(f'exactly one argument required: {arg}')
    value = cmd.args[arg]
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError(f'{arg} must be numeric')
    lo, hi = (0, 100) if volume else (cap['min'], cap['max'])
    if not lo <= value <= hi or not math.isfinite(value):
        raise ValueError(f'{arg} must be finite and within {lo}–{hi}')
    if volume:
        if value != int(value):
            raise ValueError('percent must be an integer')
        return int(value)
    steps = (value - lo) / cap['step']
    if not math.isclose(steps, round(steps), abs_tol=1e-7, rel_tol=0):
        raise ValueError(f"celsius must use increments of {cap['step']} from {lo}")
    return float(value)


@dataclass
class Result:
    accepted: bool
    executed: bool
    error: str | None = None
    state_before: dict[str, Any] | None = None
    state_after: dict[str, Any] | None = None
    write_attempted: bool = False
    verification: str = 'not_attempted'
    write_response: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Translator(Protocol):
    capabilities: dict
    tools: list[dict]
    def execute(self, cmd: Command) -> Result: ...
    def read_state(self) -> dict[str, Any]: ...
