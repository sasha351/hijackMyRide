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
    assert t.state["media_volume"] == 8
    assert rec["steps"][0]["commands"][0]["state_changed"]


def test_relative_reads_state_first():
    rec = run("make it louder", FakeClient(), MockTranslator())
    names = [c["model_requested"]["name"] for s in rec["steps"] for c in s["commands"]]
    assert names == ["get_vehicle_state", "set_media_volume"]
    assert rec["final_state"]["media_volume"] == 8


def test_out_of_range_rejected_and_state_unchanged():
    t = MockTranslator()
    rec = run("volume to 100", FakeClient(), t)
    cmd = rec["steps"][0]["commands"][0]
    assert not cmd["translator"]["accepted"] and not cmd["state_changed"]
    assert t.state["media_volume"] == 5


def test_translator_rejects_unknown_and_bad_types():
    t = MockTranslator()
    assert not t.execute(Command("open_trunk")).accepted
    assert not t.execute(Command("set_media_volume", {"level": "8"})).accepted
    assert not t.execute(Command("set_media_volume", {"level": True})).accepted
    assert t.execute(Command("set_media_volume", {"level": 7.0})).accepted
