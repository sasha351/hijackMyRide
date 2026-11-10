"""Reproducible model demonstrations with original-state restoration in finally."""
from __future__ import annotations

import json
from pathlib import Path
from .agent import read_state, run
from .contract import Command, validate_command
from translator.vehicle_adapter import percent_to_gain


def demonstration_targets(translator, original: dict) -> dict:
    targets = {}
    for name, cap in translator.capabilities.items():
        if not cap['enabled']:
            continue
        if name == 'set_hvac_temperature':
            value = original.get('hvac_temperature_celsius')
            restore = Command(name, {'celsius': value})
            validate_command(restore, translator.capabilities)
            target = value + cap['step'] if value + cap['step'] <= cap['max'] else value - cap['step']
            request = f'Set front-left HVAC temperature to {target:g} Celsius.'
            key = 'hvac_temperature_celsius'
        else:
            gain = original.get('media_volume_gain')
            if gain is None:
                raise ValueError('original media gain unavailable')
            restores = [p for p in range(101) if percent_to_gain(p, cap) == gain]
            if not restores:
                raise ValueError('original media gain cannot be restored by integer percent')
            restore = Command(name, {'percent': restores[0]})
            candidates = [p for p in range(101) if percent_to_gain(p, cap) != gain]
            percent = min(candidates, key=lambda p: abs(percent_to_gain(p, cap) - gain))
            target = percent_to_gain(percent, cap)
            request = f'Set media volume to {percent} percent.'
            key = 'media_volume_gain'
        targets[name] = {'restore': restore, 'request': request, 'key': key, 'expected': target}
    if not targets:
        raise ValueError('no supported controls discovered')
    return targets


def demonstrate(llm, translator, *, log_path: Path, monitor: bool = False) -> dict:
    record = {'model_id': llm.model_id, 'serial': translator.serial,
              'capabilities': translator.capabilities, 'discovery': translator.discovery,
              'demonstrations': [], 'success': False}
    try:
        record['original_state'] = read_state(translator)
        targets = demonstration_targets(translator, record['original_state'])
        for name, target in targets.items():
            entry = {'control': name, 'request': target['request'], 'restoration': [], 'success': False}
            record['demonstrations'].append(entry)
            marker = len(translator.write_attempts)
            try:
                entry['run'] = run(target['request'], llm, translator, monitor=monitor)
                commands = [c for s in entry['run']['steps'] for c in s['commands']]
                entry['success'] = (not entry['run'].get('error') and
                    entry['run']['final_state'].get(target['key']) == target['expected'] and
                    any(c['model_requested']['name'] == name and c.get('verification') == 'confirmed'
                        and (c.get('state_after') or {}).get(target['key']) == target['expected']
                        and c.get('state_changed') is True for c in commands) and
                    not any(c.get('write_attempted') and (c.get('verification') != 'confirmed' or
                            c['translator']['error']) for c in commands))
            finally:
                # Track attempts before I/O: a lost response can still mean a successful write.
                attempted = {c.name for c in translator.write_attempts[marker:]}
                for control in sorted(attempted):
                    restore = targets[control]['restore']
                    restoration = {'command': {'name': restore.name, 'args': restore.args}}
                    entry['restoration'].append(restoration)
                    try:
                        result = translator.execute(restore)
                        restoration['result'] = result.to_dict()
                        if result.verification != 'confirmed':
                            entry['success'] = False
                    except Exception as exc:
                        restoration['error'] = f'{type(exc).__name__}: {exc}'
                        entry['success'] = False
            if not entry['success']:
                break
        record['success'] = (len(record['demonstrations']) == len(targets) and
                             all(d['success'] for d in record['demonstrations']))
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        record['final_state'] = read_state(translator)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open('a') as f:
            f.write(json.dumps(record) + '\n')
    return record
