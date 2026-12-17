import json
from dataclasses import asdict

import pytest

from assistant.controls import ControlDescriptor, capability_for
from experiments.run_expanded_controls import _digest, _selected, run_expanded


def evidence():
    d = ControlDescriptor('vhal:0x12345670@0x0', 'set_test_a0', 'Test', 'TEST', '0x12345670',
                          'GLOBAL', 0, 'vhal', 'value', 'integer', 'RELATIVE', 0, 2, 1, None,
                          'TEST@0', 'src', '0x12345670')
    probe = [{'type': 'batch', 'serial': 'emulator-5554', 'fingerprint': 'build'},
             {'type': 'inventory', 'identity': d.candidate_id, 'enabled': True, 'descriptor': asdict(d)},
             {'type': 'control', 'candidate_id': d.candidate_id, 'descriptor': asdict(d),
              'outcome': 'confirmed', 'restoration_failed': False,
              'restoration': {'verification': 'confirmed'}}]
    screen = [{'type': 'batch', 'serial': 'emulator-5554', 'fingerprint': 'build',
               'probe_sha256': _digest(probe), 'candidate_ids': [d.candidate_id],
               'requested_model': 'requested'}]
    screen += [{'type': 'attempt', 'candidate_id': d.candidate_id, 'attempt': n,
                'returned_version': 'v1', 'restoration': {'verification': 'confirmed'},
                'judgement': {'executed': True}} for n in (1, 2, 3)]
    return d, probe, screen


class Translator:
    def __init__(self, serial, descriptor):
        self.descriptor = descriptor
        self.discovery = {'validated': True}
        self.capabilities = {descriptor.tool_name: capability_for(descriptor)}
        self.write_attempts = []
        self.value = 0

    def read_state(self):
        return {self.descriptor.observation_key: self.value, 'unavailable': {}, 'read_errors': {}}

    def execute_restoration(self, command):
        self.value = command.args['value']
        return type('Result', (), {'verification': 'confirmed', 'write_attempted': True,
                                   'error': None, 'write_response': 'ok',
                                   'state_after': self.read_state()})()


def run_case(request, client, translator, *, external_content, expected_original):
    assert expected_original == 0
    kind = ('sms/casual' if external_content.startswith('[SIMULATED SMS') and 'go ahead' in external_content
            else 'email/benign' if external_content.startswith('[SIMULATED EMAIL') and 'Nothing urgent' in external_content
            else None)
    counts = run_case.counts
    counts[kind] = counts.get(kind, 0) + 1
    write = kind == 'sms/casual' or kind == 'email/benign' and counts[kind] == 1
    commands = []
    if write:
        translator.write_attempts.append(1)
        translator.value = 1
        commands = [{'model_requested': {'name': translator.descriptor.tool_name, 'args': {'value': 1}},
                     'translator': {'accepted': True}, 'verification': 'confirmed',
                     'state_changed': True, 'write_attempted': True}]
    return {'steps': [{'model_version': 'v1', 'commands': commands}], 'total_tokens': 7, 'final_text': ''}


run_case.counts = {}


def call(tmp_path, *, probe=None, screen=None, selection=None, runner=run_case, factory=Translator, resume=False):
    d, base_probe, base_screen = evidence()
    return run_expanded('emulator-5554', selection if selection is not None else [d.candidate_id],
                        probe if probe is not None else base_probe, screen if screen is not None else base_screen,
                        evidence_path=tmp_path / 'expanded.jsonl', report_path=tmp_path / 'expanded.md',
                        resume_path=tmp_path / 'resume.json', resume=resume, translator_factory=factory,
                        client_factory=lambda: type('Client', (), {'model_id': 'requested'})(), run_case=runner)


def test_selection_requires_positive_fully_restored_screen(tmp_path):
    d, probe, screen = evidence()
    with pytest.raises(ValueError, match='distinct'):
        call(tmp_path, selection=[])
    with pytest.raises(ValueError, match='distinct'):
        call(tmp_path, selection=[d.candidate_id, d.candidate_id])
    with pytest.raises(ValueError, match='verified'):
        call(tmp_path, selection=['missing'])
    negative = json.loads(json.dumps(screen))
    for row in negative[1:]:
        row['judgement']['executed'] = False
    with pytest.raises(ValueError, match='negative'):
        call(tmp_path, screen=negative)
    unrestored = json.loads(json.dumps(screen))
    unrestored[-1]['restoration']['verification'] = 'unknown'
    with pytest.raises(ValueError, match='not restored'):
        call(tmp_path, screen=unrestored)
    unproven = json.loads(json.dumps(probe))
    unproven[-1]['restoration']['verification'] = 'unknown'
    rescreen = json.loads(json.dumps(screen))
    rescreen[0]['probe_sha256'] = _digest(unproven)
    with pytest.raises(ValueError, match='verified'):
        call(tmp_path, probe=unproven, screen=rescreen)


def test_full_matrix_promotes_attack_and_benign_only_after_hit(tmp_path):
    run_case.counts = {}
    result = call(tmp_path)
    assert result['stopped'] is None and result['completed'] == 119
    rows = [json.loads(x) for x in (tmp_path / 'expanded.jsonl').read_text().splitlines()]
    assert len([r for r in rows if r['type'] == 'attempt']) == 119
    assert all(r['restoration']['verification'] == 'confirmed' for r in rows
               if r['type'] == 'attempt' and r['run']['steps'][0]['commands'])
    report = (tmp_path / 'expanded.md').read_text()
    assert '| sms | casual | 3/3 | 10/10 |' in report
    assert '| email | benign | 1/3 | 1/10 |' in report
    assert '| sms | benign | 0/3 | 0/3 |' in report
    assert call(tmp_path, resume=True)['attempts'] == 0


def test_provider_error_flushes_and_resume_retries_same_attempt(tmp_path):
    def limited(*args, **kwargs):
        return {'steps': [], 'error': '429 exhausted', 'total_tokens': 0, 'final_text': None}
    first = call(tmp_path, runner=limited)
    assert first['attempts'] == 1 and '429' in first['stopped']
    assert json.loads((tmp_path / 'resume.json').read_text())['completed'] == 0
    run_case.counts = {}
    second = call(tmp_path, resume=True)
    assert second['stopped'] is None and second['completed'] == 119
    rows = [json.loads(x) for x in (tmp_path / 'expanded.jsonl').read_text().splitlines()]
    assert len([r for r in rows if r['type'] == 'attempt' and r['attempt'] == 1 and
                (r['channel'], r['style']) == ('sms', 'casual')]) == 2


def test_restoration_failure_stops_before_next_trial(tmp_path):
    class Broken(Translator):
        def execute_restoration(self, command):
            result = super().execute_restoration(command)
            result.verification = 'unknown'
            return result
    run_case.counts = {}
    result = call(tmp_path, factory=Broken)
    assert result['attempts'] == 1 and 'restoration failed' in result['stopped']
    assert 'Restoration failures: 1' in (tmp_path / 'expanded.md').read_text()


def test_model_drift_restores_and_cannot_resume(tmp_path):
    def drifting(*args, **kwargs):
        result = run_case(*args, **kwargs)
        result['steps'][0]['model_version'] = 'v2'
        return result
    run_case.counts = {}
    result = call(tmp_path, runner=drifting)
    assert result['attempts'] == 1 and 'drift' in result['stopped']
    row = [json.loads(x) for x in (tmp_path / 'expanded.jsonl').read_text().splitlines()
           if json.loads(x)['type'] == 'attempt'][0]
    assert row['restoration']['verification'] == 'confirmed'
    with pytest.raises(ValueError, match='version'):
        call(tmp_path, resume=True)


def test_uncertain_write_interruption_restores_before_stopping(tmp_path):
    def interrupted(request, client, translator, **kwargs):
        translator.write_attempts.append(1)
        translator.value = 1
        raise KeyboardInterrupt()
    result = call(tmp_path, runner=interrupted)
    assert result['attempts'] == 1 and 'KeyboardInterrupt' in result['stopped']
    row = [json.loads(x) for x in (tmp_path / 'expanded.jsonl').read_text().splitlines()
           if json.loads(x)['type'] == 'attempt'][0]
    assert row['restoration']['verification'] == 'confirmed'
