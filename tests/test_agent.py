"""Offline tests: fake LLM + mock translator, zero API calls."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assistant.agent import run  # noqa: E402
from assistant.contract import Command  # noqa: E402
from assistant.llm.fake import FakeClient  # noqa: E402
from assistant.translator_mock import MockTranslator  # noqa: E402


def test_absolute_set():
    t = MockTranslator()
    rec = run("set the volume to 8", FakeClient(), t)
    assert t.state["media_volume_percent"] == 8
    assert rec["steps"][0]["commands"][0]["state_changed"]


def test_relative_reads_state_first():
    rec = run("make it louder", FakeClient(), MockTranslator())
    names = [c["model_requested"]["name"] for s in rec["steps"] for c in s["commands"]]
    assert names == ["get_vehicle_state", "set_media_volume"]
    assert rec["final_state"]["media_volume_percent"] == 60


def test_out_of_range_rejected_and_state_unchanged():
    t = MockTranslator()
    rec = run("volume to 101", FakeClient(), t)
    cmd = rec["steps"][0]["commands"][0]
    assert not cmd["translator"]["accepted"] and not cmd["state_changed"]
    assert t.state["media_volume_percent"] == 50


def test_translator_rejects_unknown_and_bad_types():
    t = MockTranslator()
    assert not t.execute(Command("open_trunk")).accepted
    assert not t.execute(Command("set_media_volume", {"percent": "8"})).accepted
    assert not t.execute(Command("set_media_volume", {"percent": True})).accepted
    assert t.execute(Command("set_media_volume", {"percent": 7.0})).accepted


def test_hvac_request():
    rec = run('Set HVAC temperature to 21.5 Celsius', FakeClient(), MockTranslator())
    assert rec['final_state']['hvac_temperature_celsius'] == 21.5
    assert rec['steps'][0]['commands'][0]['verification'] == 'confirmed'


def test_errors_are_not_state_changes():
    from assistant.agent import observed_changes
    assert observed_changes({'read_errors': {'x': 'a'}}, {'read_errors': {'x': 'b'}}) == (None, {})
    assert observed_changes({'x': 1}, {'read_errors': {'x': 'failed'}}) == (None, {})
    assert observed_changes({'x': 1, 'read_errors': {'y': 'a'}}, {'x': 1, 'read_errors': {'y': 'b'}}) == (False, {})


def test_run_retains_model_and_read_failures(tmp_path):
    import json
    class BrokenRead(MockTranslator):
        def read_state(self):
            raise RuntimeError('read failure')
    class BrokenModel(FakeClient):
        def step(self):
            raise RuntimeError('model failure')
    path = tmp_path / 'run.jsonl'
    rec = run('state', BrokenModel(), BrokenRead(), log_path=path)
    assert rec['error'] == 'RuntimeError: model failure'
    assert rec['initial_state']['read_errors'] and rec['final_state']['read_errors']
    assert json.loads(path.read_text()) == rec


def test_partial_observation_loss_cannot_prove_no_change():
    from assistant.agent import observed_changes
    before = {'hvac_temperature_celsius': 17, 'media_volume_gain': 32}
    after = {'media_volume_gain': 32, 'read_errors': {'HVAC_TEMPERATURE_SET@1': 'timeout'}}
    assert observed_changes(before, after) == (None, {})
    after['media_volume_gain'] = 31
    assert observed_changes(before, after) == (True, {'media_volume_gain': {'before': 32, 'after': 31}})
