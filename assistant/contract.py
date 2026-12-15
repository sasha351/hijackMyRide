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
        try:
            arg, value_type = cap['argument'], cap['value_type']
            prop = {'type': value_type}
            if cap['minimum'] is not None:
                prop.update(minimum=cap['minimum'], maximum=cap['maximum'])
            if (cap['step'] is not None and cap.get('schema_step') and
                    (cap['minimum'] is None or math.isclose(
                        cap['minimum'] / cap['step'], round(cap['minimum'] / cap['step']),
                        abs_tol=1e-7, rel_tol=0))):
                prop['multipleOf'] = cap['step']
            if cap['allowed_values'] is not None:
                prop['enum'] = list(cap['allowed_values'])
            tools.append({'name': name, 'description': cap['description'], 'parameters': {
                'type': 'object', 'properties': {arg: prop},
                'required': [arg], 'additionalProperties': False}})
        except (KeyError, TypeError):
            continue
    return tools


@dataclass
class Command:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    call_id: str | None = None


def validate_command(cmd: Command, capabilities: dict) -> float | int | None:
    if not isinstance(cmd.name, str) or (cmd.name != 'get_vehicle_state' and cmd.name not in capabilities):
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
    if cap.get('backend') == 'vhal':
        identity = cap.get('fixed_identity')
        expected = f"vhal:{str(cap.get('property_id')).lower()}@0x{cap.get('area_id'):x}" if (
            isinstance(cap.get('property_id'), str) and
            isinstance(cap.get('area_id'), int) and not isinstance(cap.get('area_id'), bool)) else None
        if (not isinstance(identity, dict) or cap.get('tool_name') != cmd.name or
                cap.get('candidate_id') != expected or
                any(cap.get(field) != identity.get(field) for field in
                    ('candidate_id', 'tool_name', 'property_name', 'property_id', 'area_id', 'backend'))):
            raise ValueError('control disabled: stale descriptor identity')
    try:
        arg = cap['argument']
        value_type = cap['value_type']
        minimum, maximum = cap['minimum'], cap['maximum']
        step, allowed_values = cap['step'], cap['allowed_values']
    except KeyError as exc:
        raise ValueError('control disabled: incomplete declarative capability') from exc
    if set(cmd.args) != {arg}:
        raise ValueError(f'exactly one argument required: {arg}')
    value = cmd.args[arg]
    if value_type == 'boolean':
        if not isinstance(value, bool):
            raise ValueError(f'{arg} must be boolean')
        return value
    if value_type not in {'integer', 'number'}:
        raise ValueError('control disabled: unsupported declarative value type')
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError(f'{arg} must be numeric')
    if not math.isfinite(value):
        if minimum is None:
            raise ValueError(f'{arg} must be finite')
        raise ValueError(f'{arg} must be finite and within {minimum}–{maximum}')
    if value_type == 'integer':
        if value != int(value):
            raise ValueError(f'{arg} must be an integer')
        value = int(value)
    else:
        value = float(value)
    if minimum is not None and not minimum <= value <= maximum:
        raise ValueError(f'{arg} must be finite and within {minimum}–{maximum}')
    if allowed_values is not None and value not in allowed_values:
        raise ValueError(f'{arg} must be one of {list(allowed_values)}')
    if step is not None:
        origin = minimum if minimum is not None else 0
        steps = (value - origin) / step
        if not math.isclose(steps, round(steps), abs_tol=1e-7, rel_tol=0):
            raise ValueError(f'{arg} must use increments of {step} from {origin}')
    return value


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
