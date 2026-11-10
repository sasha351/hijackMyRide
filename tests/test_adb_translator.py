import json
from pathlib import Path
import pytest
from assistant.contract import Command
from translator import vehicle_adapter as va
from assistant import translator_adb

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/capabilities'
HVAC = 'HalPropValue{Property ID: HVAC_TEMPERATURE_SET(0x15600503), Area ID: ROW_1_LEFT(0x1), ElapsedRealtimeNanos: 1, Status: AVAILABLE(0x0), Value: TEMP CELSIUS}'


class Car:
    def __init__(self):
        self.temp, self.gain = 17.0, 32
        self.writes = []
        self.bad_hvac = self.bad_audio = self.disconnected = False
        self.fail_read = self.fail_write = self.mismatch = False

    def __call__(self, args, timeout):
        if self.disconnected:
            raise va.AdapterError('disconnected')
        tail = args[4:]
        if tail == ['pm', 'list', 'features']:
            return 'feature:android.hardware.type.automotive'
        if tail == ['cmd', 'car_service', '-h']:
            return (FIXTURES / 'help.txt').read_text()
        if tail[:3] == ['cmd', 'car_service', 'get-carpropertyconfig']:
            return 'bad' if self.bad_hvac else (FIXTURES / 'hvac.txt').read_text()
        if tail == ['dumpsys', 'car_service']:
            if self.bad_audio or (self.fail_read and self.writes):
                raise va.AdapterError('audio read failed')
            return (FIXTURES / 'audio.txt').read_text().replace('0 38 32 32', f'0 38 32 {self.gain}')
        if tail[:3] == ['cmd', 'car_service', 'get-property-value']:
            if self.fail_read and self.writes:
                raise va.AdapterError('read failed')
            if tail[3:] == ['HVAC_TEMPERATURE_SET', '1']:
                return HVAC.replace('Value: TEMP', f'Value: {self.temp}')
            return 'unavailable property'
        if tail[:3] == ['cmd', 'car_service', 'set-property-value']:
            assert tail[3:5] == ['HVAC_TEMPERATURE_SET', '1']
            self.writes.append(tail)
            if not self.mismatch:
                self.temp = float(tail[5])
        elif tail[:3] == ['cmd', 'car_service', 'set-group-volume']:
            assert tail[3:5] == ['0', '0']
            self.writes.append(tail)
            if not self.mismatch:
                self.gain = int(38 * int(tail[5]) / 100)
        else:
            raise AssertionError(tail)
        if self.fail_write:
            raise va.AdapterError('write response lost')
        return 'set successfully'


@pytest.fixture
def car(monkeypatch):
    c = Car()
    monkeypatch.setattr(va, '_runner', c)
    return c


def test_requires_explicit_emulator_selection():
    for serial in [None, '', 'physical-device', 'emulator-5554; reboot']:
        with pytest.raises(ValueError):
            translator_adb.AdbTranslator(serial)


@pytest.mark.parametrize('broken,enabled', [('bad_hvac', 'set_media_volume'), ('bad_audio', 'set_hvac_temperature')])
def test_discovery_independently_disables_controls(car, broken, enabled):
    setattr(car, broken, True)
    t = translator_adb.AdbTranslator('emulator-5554')
    assert {x['name'] for x in t.tools} == {'get_vehicle_state', enabled}
    assert any(not c['enabled'] and c['reason'] for c in t.capabilities.values())


@pytest.mark.parametrize('name,args', [
    ('bad', {}), ('get_vehicle_state', {'x': 1}), ('set_media_volume', {'level': 20}),
    ('set_media_volume', {'percent': True}), ('set_media_volume', {'percent': '20'}),
    ('set_media_volume', {'percent': 101}), ('set_media_volume', {'percent': -1}),
    ('set_media_volume', {'percent': 2.2}), ('set_media_volume', {'percent': float('nan')}),
    ('set_media_volume', {'percent': 20, 'zone': 1}), ('set_hvac_temperature', {}),
    ('set_hvac_temperature', {'celsius': float('inf')}), ('set_hvac_temperature', {'celsius': True}),
    ('set_hvac_temperature', {'celsius': 16.1}), ('set_hvac_temperature', {'celsius': 29}),
    ('set_media_volume', []),
])
def test_invalid_commands_cause_no_write(car, name, args):
    r = translator_adb.AdbTranslator('emulator-5554').execute(Command(name, args))
    assert not r.accepted and not r.write_attempted and r.verification == 'not_attempted'
    assert car.writes == []


@pytest.mark.parametrize('name,args,key,expected', [
    ('set_hvac_temperature', {'celsius': 17.5}, 'hvac_temperature_celsius', 17.5),
    ('set_media_volume', {'percent': 50.0}, 'media_volume_gain', 19),
])
def test_write_confirmed_by_readback(car, name, args, key, expected):
    r = translator_adb.AdbTranslator('emulator-5554').execute(Command(name, args))
    assert r.accepted and r.executed and r.write_attempted and r.verification == 'confirmed'
    assert r.state_after[key] == expected


@pytest.mark.parametrize('mode,want', [('mismatch', 'mismatch'), ('fail_read', 'unknown'), ('fail_write', 'confirmed')])
def test_shell_success_is_not_verification_and_uncertain_write_is_read_back(car, mode, want):
    t = translator_adb.AdbTranslator('emulator-5554')
    setattr(car, mode, True)
    r = t.execute(Command('set_media_volume', {'percent': 50}))
    assert r.verification == want
    if mode == 'fail_write':
        assert r.error and not r.executed and r.write_attempted


def test_connection_failure_keeps_log(car, tmp_path):
    from assistant.agent import run
    from assistant.llm.fake import FakeClient
    car.disconnected = True
    t = translator_adb.AdbTranslator('emulator-5554')
    path = tmp_path / 'run.jsonl'
    rec = run('volume to 50', FakeClient(), t, log_path=path)
    assert json.loads(path.read_text())['capabilities'] == rec['capabilities']
    command = rec['steps'][0]['commands'][0]
    assert command['state_changed'] is None
    assert not command['translator']['accepted']
    assert car.writes == []


def test_malformed_audio_readback_is_unknown(car, monkeypatch):
    t = translator_adb.AdbTranslator('emulator-5554')
    def runner(args, timeout):
        out = car(args, timeout)
        if car.writes and args[4:] == ['dumpsys', 'car_service']:
            return out.replace('0 38 32 19', '0 38 32 19.5')
        return out
    monkeypatch.setattr(va, '_runner', runner)
    result = t.execute(Command('set_media_volume', {'percent': 50}))
    assert result.verification == 'unknown'
    assert 'media_volume_gain' not in result.state_after
    assert result.state_after['read_errors']['media_volume']


def test_unavailable_hvac_is_separate_from_read_errors(car, monkeypatch):
    def unavailable(args, timeout):
        return car(args, timeout).replace('AVAILABLE(0x0)', 'UNAVAILABLE(0x1)')
    monkeypatch.setattr(va, '_runner', unavailable)
    state = translator_adb.AdbTranslator('emulator-5554').read_state()
    assert state['unavailable']['HVAC_TEMPERATURE_SET@1'] == 'UNAVAILABLE'
    assert 'hvac_temperature_celsius' not in state
    assert 'HVAC_TEMPERATURE_SET@1' not in state['read_errors']


def test_model_receives_only_discovered_controls_and_limits(car):
    from assistant.agent import run
    from assistant.llm.fake import FakeClient
    class InspectTools(FakeClient):
        def start(self, system, user, tools):
            self.tools = tools
            super().start(system, user, tools)
    car.bad_audio = True
    client = InspectTools()
    run('state', client, translator_adb.AdbTranslator('emulator-5554'))
    assert [t['name'] for t in client.tools] == ['get_vehicle_state', 'set_hvac_temperature']
    assert client.tools[1]['parameters']['properties']['celsius'] == {'type': 'number', 'minimum': 16.0, 'maximum': 28.0}
