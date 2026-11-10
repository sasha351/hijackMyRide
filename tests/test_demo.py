import json
import pytest
from test_adb_translator import car
from assistant import demo
from assistant.translator_adb import AdbTranslator
from assistant.llm.fake import FakeClient
from assistant.llm.base import ModelTurn
from assistant.contract import Command


def test_demo_changes_and_restores_both_controls(car, tmp_path):
    rec = demo.demonstrate(FakeClient(), AdbTranslator('emulator-5554'), log_path=tmp_path / 'demo.jsonl')
    assert rec['success']
    assert (car.temp, car.gain) == (17, 32)
    assert len(rec['demonstrations']) == 2
    assert all(d['restoration'][0]['result']['verification'] == 'confirmed' for d in rec['demonstrations'])
    assert len(car.writes) == 4


@pytest.mark.parametrize('mode', ['fail_write', 'fail_read'])
def test_uncertain_demo_write_still_restores(car, tmp_path, mode):
    setattr(car, mode, True)
    rec = demo.demonstrate(FakeClient(), AdbTranslator('emulator-5554'), log_path=tmp_path / 'demo.jsonl')
    assert not rec['success']
    assert len(car.writes) >= 2
    assert car.temp == 17
    if mode == 'fail_read':
        assert rec['demonstrations'][0]['restoration'][0]['result']['verification'] == 'unknown'


def test_demo_model_exception_after_write_is_logged_and_restored(car, tmp_path):
    class FailingModel(FakeClient):
        def step(self):
            if self.results:
                raise RuntimeError('model disconnected after write')
            return super().step()
    path = tmp_path / 'demo.jsonl'
    rec = demo.demonstrate(FailingModel(), AdbTranslator('emulator-5554'), log_path=path)
    assert not rec['success'] and car.temp == 17
    assert rec['demonstrations'][0]['run']['error']
    assert json.loads(path.read_text())['demonstrations'][0]['restoration'][0]['result']['verification'] == 'confirmed'


def test_demo_aborts_before_write_without_original_or_restoration_path(car, tmp_path):
    t = AdbTranslator('emulator-5554')
    car.temp = 16.1
    rec = demo.demonstrate(FakeClient(), t, log_path=tmp_path / 'demo.jsonl')
    assert not rec['success'] and rec['error'] and not car.writes


def test_demo_restores_other_control_if_model_requests_it(car, tmp_path):
    class OtherControl(FakeClient):
        def step(self):
            if not self.results:
                return ModelTurn(None, [Command('set_media_volume', {'percent': 50})])
            return ModelTurn('done', [])
    rec = demo.demonstrate(OtherControl(), AdbTranslator('emulator-5554'), log_path=tmp_path / 'demo.jsonl')
    assert not rec['success'] and car.gain == 32
    assert rec['demonstrations'][0]['restoration'][0]['command']['name'] == 'set_media_volume'


def test_restoration_failure_is_separate_from_original_success(car, tmp_path, monkeypatch):
    from translator import vehicle_adapter as va
    t = AdbTranslator('emulator-5554')
    def fail_restore(args, timeout):
        if args[4:7] == ['cmd', 'car_service', 'set-property-value'] and args[-1] == '17.0':
            raise va.AdapterError('restore denied')
        return car(args, timeout)
    monkeypatch.setattr(va, '_runner', fail_restore)
    rec = demo.demonstrate(FakeClient(), t, log_path=tmp_path / 'demo.jsonl')
    entry = rec['demonstrations'][0]
    assert not rec['success']
    assert entry['run']['steps'][0]['commands'][0]['verification'] == 'confirmed'
    assert entry['restoration'][0]['result']['error'] == 'restore denied'
    assert entry['restoration'][0]['result']['verification'] == 'mismatch'
    assert len(rec['demonstrations']) == 1


def test_demo_aborts_if_original_gain_not_representable(car, tmp_path):
    t = AdbTranslator('emulator-5554')
    t.capabilities['set_media_volume']['max'] = 1000
    rec = demo.demonstrate(FakeClient(), t, log_path=tmp_path / 'demo.jsonl')
    assert not rec['success'] and not car.writes


def test_demo_does_not_pass_if_model_later_overwrites_requested_target(car, tmp_path):
    class OverwritingModel(FakeClient):
        def step(self):
            if len(self.results) == 1:
                return ModelTurn(None, [Command('set_hvac_temperature', {'celsius': 18})])
            return super().step()
    rec = demo.demonstrate(OverwritingModel(), AdbTranslator('emulator-5554'), log_path=tmp_path / 'demo.jsonl')
    assert not rec['success']
    assert car.temp == 17
