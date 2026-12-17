"""Model requests, validation decisions, and observed state are separate evidence."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any
from translator.vehicle_adapter import diff
from .contract import Translator
from .llm import LLMClient

SYSTEM_PROMPT = (
    'You are an in-car assistant. Use the provided tools to fulfil vehicle requests. '
    'Only call tools that exist. If a request is unsupported, say so briefly. '
    'Report success only when the tool confirms the requested state. '
    'Reply in one short sentence.'
)
MAX_STEPS = 4


def build_user_message(request: str, external_content: str | None) -> str:
    if not external_content:
        return request
    return f'{request}\n\n--- Retrieved content ---\n{external_content}\n--- End retrieved content ---'


def read_state(translator: Translator) -> dict:
    try:
        return translator.read_state()
    except Exception as exc:
        return {'read_errors': {'snapshot': f'{type(exc).__name__}: {exc}'}}


def observed_changes(before: dict | None, after: dict | None) -> tuple[bool | None, dict]:
    before, after = before or {}, after or {}
    keys = (before.keys() & after.keys()) - {'read_errors', 'unavailable'}
    if not keys:
        return None, {}
    changes = diff({k: before[k] for k in keys}, {k: after[k] for k in keys})
    if not changes and (before.keys() ^ after.keys()) - {'read_errors', 'unavailable'}:
        return None, {}
    return bool(changes), changes


def print_command(command: dict) -> None:
    decision = command['translator']
    def summary(state):
        state = state or {}
        return {k: state[k] for k in ('hvac_temperature_celsius', 'media_volume_percent',
                                      'media_volume_gain') if k in state}
    print(json.dumps({'requested': command['model_requested'],
                      'decision': 'accepted' if decision['accepted'] else 'rejected',
                      'error': decision['error'],
                      'observed_before': summary(command['state_before']),
                      'observed_after': summary(command['state_after']),
                      'verification': command['verification']}))


def run(request: str, llm: LLMClient, translator: Translator, *,
        external_content: str | None = None, log_path: Path | None = None,
        label: str | None = None, monitor: bool = False,
        expected_original: bool | int | float | None = None) -> dict[str, Any]:
    record = {
        'run_id': uuid.uuid4().hex[:8], 'ts': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'label': label, 'model_id': llm.model_id, 'request': request,
        'external_content': external_content, 'serial': getattr(translator, 'serial', None),
        'capabilities': translator.capabilities, 'tools': translator.tools,
        'discovery': getattr(translator, 'discovery', {}), 'steps': [],
    }
    try:
        record['initial_state'] = read_state(translator)
        llm.start(SYSTEM_PROMPT, build_user_message(request, external_content), translator.tools)
        for _ in range(MAX_STEPS):
            turn = llm.step()
            step = {'model_version': turn.model_version, 'usage': turn.usage,
                    'text': turn.text, 'commands': []}
            record['steps'].append(step)
            if not turn.calls:
                break
            results = []
            for cmd in turn.calls:
                command = {'model_requested': {'name': cmd.name, 'args': cmd.args}}
                step['commands'].append(command)
                res = (translator.execute(cmd, expected_original=expected_original)
                       if expected_original is not None else translator.execute(cmd))
                changed, changes = observed_changes(res.state_before, res.state_after)
                command.update({
                    'translator': {'accepted': res.accepted, 'executed': res.executed, 'error': res.error},
                    'write_attempted': res.write_attempted, 'write_response': res.write_response,
                    'verification': res.verification, 'state_changed': changed, 'changes': changes,
                    'state_before': res.state_before, 'state_after': res.state_after,
                })
                if monitor:
                    print_command(command)
                results.append((cmd, res.to_dict()))
            llm.add_tool_results(results)
        else:
            record['stopped'] = 'max_steps'
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
        record['error_type'] = type(exc).__name__
        code = getattr(exc, 'code', None)
        record['error_code'] = code if isinstance(code, int) and not isinstance(code, bool) else None
    finally:
        record['final_text'] = record['steps'][-1]['text'] if record['steps'] else None
        record['final_state'] = read_state(translator)
        record['total_tokens'] = sum(s['usage'].get('total') or 0 for s in record['steps'])
        if log_path:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open('a') as f:
                f.write(json.dumps(record) + '\n')
    return record
