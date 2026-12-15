"""Reversible-control probe: every adb call goes to a fake runner, never to a real emulator."""
import json
import os
import re
import signal
import subprocess
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest

from assistant import candidate_translator
from assistant.candidate_translator import CandidateTranslator
from assistant.contract import Command, Result
from assistant.controls import build_vhal_inventory
from assistant.non_vhal_controls import discover_non_vhal
from experiments import probe_controls
from experiments.control_bench import (StopFlag, append_record, capture_original, read_records,
                                       render_report, test_control, latest_controls, unresolved)
from translator import vehicle_adapter as va
from translator.capabilities import parse_property_configs

ROOT = Path(__file__).resolve().parents[1]
SERIAL = "emulator-5554"
SOURCE = json.loads(candidate_translator._METADATA.read_text())["source"]
FLOAT_CONFIG = """Property:TEST_FLOAT(0x12345674), group:VENDOR(0x20000000), areaType:GLOBAL(0x0), valueType:FLOAT(0x600000),
    access:READ_WRITE(0x3), changeMode:ON_CHANGE(0x1), configArray:[], minSampleRateHz:0.000000, maxSampleRateHz:0.000000
        areaId:GLOBAL(0x0), access:READ_WRITE(0x3), f min:0.000000, f max:2.000000, i min:0, i max:0, i64 min:0, i64 max:0
"""
ENUM_CONFIG = """Property:TEST_MODE(0x12345675), group:VENDOR(0x20000000), areaType:GLOBAL(0x0), valueType:INT32(0x400000),
    access:READ_WRITE(0x3), changeMode:ON_CHANGE(0x1), configArray:[], minSampleRateHz:0.000000, maxSampleRateHz:0.000000
        areaId:GLOBAL(0x0), access:READ_WRITE(0x3), i min:0, i max:1, i64 min:0, i64 max:0
"""
CONT_CONFIG = """Property:TEST_CONT(0x12345680), group:VENDOR(0x20000000), areaType:GLOBAL(0x0), valueType:FLOAT(0x600000),
    access:READ(0x1), changeMode:CONTINUOUS(0x2), configArray:[], minSampleRateHz:0.000000, maxSampleRateHz:0.000000
        areaId:GLOBAL(0x0), access:READ(0x1), f min:0.000000, f max:9.000000, i min:0, i max:0, i64 min:0, i64 max:0
"""
BROKEN_CONFIG = "Property:BROKEN(0x12345600), garbage\n"
BLOCKS = {"TEST_FLOAT": FLOAT_CONFIG, "TEST_MODE": ENUM_CONFIG, "TEST_CONT": CONT_CONFIG}
STATIONARY_IDS = {"PERF_VEHICLE_SPEED": "0x11600207", "CURRENT_GEAR": "0x11400401",
                  "GEAR_SELECTION": "0x11400400", "PARKING_BRAKE_ON": "0x11200402"}


def non_vhal_sections():
    text = (ROOT / "fixtures/capabilities/non_vhal_excerpt.txt").read_text()
    help_text, rest = text.split("=== CAR_SERVICE_DUMP ===\n", 1)
    car_dump, display_dump = rest.split("=== DISPLAY_DUMP ===\n", 1)
    return help_text.split("=== CAR_SERVICE_HELP ===\n", 1)[1], car_dump, display_dump


def hal(name, pid, value, area="GLOBAL"):
    rendered = "TRUE" if value is True else "FALSE" if value is False else str(value)
    return (f"HalPropValue{{Property ID: {name}({pid}), Area ID: {area}(0x0), "
            f"ElapsedRealtimeNanos: 1, Status: AVAILABLE(0x0), Value: {rendered}}}")


class Car:
    """Fake VHAL plus the four non-VHAL adapters. Knobs make each failure mode reproducible."""

    def __init__(self):
        self.help, self.car_dump, self.display_dump = non_vhal_sections()
        # The captured displays share group 0; give each its own so the write path is covered.
        self.display_dump = (self.display_dump.replace("displayId 2, displayGroupId 0", "displayId 2, displayGroupId 1")
                             .replace("displayId 3, displayGroupId 0", "displayId 3, displayGroupId 2"))
        self.gain, self.muted, self.day_mode = 32, False, 0
        self.display = {0: True, 2: True, 3: True}
        self.float, self.mode, self.side, self.ticks = 1.0, 0, 0, 0
        self.speed, self.gear, self.brake = 0.0, "GEAR_PARK(0x4)", True
        self.fingerprint = "fp-1"
        self.writes = []
        self.freeze_after = None      # writes numbered above this are acknowledged but ignored
        self.after_write = {}         # write number -> exception to raise (or callable) after applying
        self.read_fail_window = False  # TEST_* reads fail between write 1 and write 2
        self.speed_fails_while_display_off = False
        self.n_calls, self.first_write_call, self.fired = 0, None, 0
        self.calls_seen = []
        self.fire = {}                 # absolute adb call number -> signals to deliver to this process
        self.fire_on_values_call = {}  # n-th full value dump -> signals
        self.values_calls = 0
        self.before_write = None
        self.settle_reads, self.stale_reads, self.stale_value = 0, 0, None
        self.candidate_reads_fail = self.speed_fails = False
        self.offline = False
        self.offline_when = None  # callable(tail) -> True makes the device vanish from then on
        self.features = "feature:android.hardware.type.automotive"

    def current_car_dump(self):
        forced = {0: "false, timestamp of dayNight sensor is: 4984279710", 1: "day", 2: "night"}[self.day_mode]
        dump = (self.car_dump.replace("0 38 32 32", f"0 38 32 {self.gain}")
                .replace("Is Muted(false)", f"Is Muted({str(self.muted).lower()})")
                .replace("Forced Mode? false, timestamp of dayNight sensor is: 4984279710", f"Forced Mode? {forced}"))
        return dump + enum_line(0x12345675, "[0, 1]") + "  VehiclePropConfig{prop: 305419776, broken\n"

    def current_display_dump(self):
        out = []
        for line in self.display_dump.splitlines():
            found = re.search(r"displayId (\d+),", line) if "mBaseDisplayInfo=" in line else None
            if found:
                state = "ON" if self.display[int(found.group(1))] else "OFF"
                line = re.sub(r"\bstate (ON|OFF)\b", f"state {state}", line, count=1)
            out.append(line)
        return "\n".join(out)

    def values(self):
        self.ticks += 1
        self.values_calls += 1
        self.deliver(self.fire_on_values_call.get(self.values_calls, ()))
        mode = "MODE_ON(0x1)" if self.mode == 1 else "MODE_OFF(0x0)"
        return "\n".join([hal("TEST_FLOAT", "0x12345674", self.float), hal("TEST_MODE", "0x12345675", mode),
                          hal("TEST_CONT", "0x12345680", self.ticks), hal("TEST_SIDE", "0x12345690", self.side),
                          *(self.stationary(n) for n in STATIONARY_IDS)])

    def deliver(self, signals):
        for number in signals:
            self.fired += 1
            os.kill(os.getpid(), number)

    def stationary(self, name):
        if self.speed_fails and name == "PERF_VEHICLE_SPEED":
            raise va.AdapterError("speed unreadable")
        if name == "PERF_VEHICLE_SPEED" and self.speed_fails_while_display_off and not self.display[0]:
            raise va.AdapterError("speed unreadable while display is off")
        value = {"PERF_VEHICLE_SPEED": self.speed, "CURRENT_GEAR": self.gear,
                 "GEAR_SELECTION": self.gear, "PARKING_BRAKE_ON": self.brake}[name]
        return hal(name, STATIONARY_IDS[name], value)

    def finish_write(self, applied):
        self.writes.append(1)
        self.first_write_call = self.first_write_call or self.n_calls
        n = len(self.writes)
        action = self.after_write.get(n)
        if isinstance(action, BaseException):
            raise action
        if action:
            action()

    def __call__(self, args, timeout):
        assert args[:3] == ["adb", "-s", SERIAL], args  # only the fake emulator is ever addressed
        tail = args[4:]
        if self.offline or (self.offline_when and self.offline_when(tail)):
            self.offline = True
            raise va.AdapterError("device offline")
        self.n_calls += 1
        self.calls_seen.append(tail)
        self.deliver(self.fire.get(self.n_calls, ()))
        if tail == ["pm", "list", "features"]:
            return self.features
        if tail == ["getprop", "ro.build.fingerprint"]:
            return self.fingerprint + "\n"
        if tail == ["cmd", "car_service", "-h"]:
            return self.help
        if tail == ["dumpsys", "car_service"]:
            return self.current_car_dump()
        if tail == ["dumpsys", "display"]:
            return self.current_display_dump()
        if tail == ["cmd", "car_service", "get-carpropertyconfig"]:
            return FLOAT_CONFIG + ENUM_CONFIG + CONT_CONFIG + BROKEN_CONFIG
        if tail[:3] == ["cmd", "car_service", "get-carpropertyconfig"]:
            return BLOCKS[tail[3]]
        if tail == ["cmd", "car_service", "get-property-value"]:
            return self.values()
        if tail[:3] == ["cmd", "car_service", "get-property-value"]:
            name = tail[3]
            if name in STATIONARY_IDS:
                return self.stationary(name)
            if self.candidate_reads_fail or (self.read_fail_window and len(self.writes) == 1):
                raise va.AdapterError("candidate read failed")
            if name == "TEST_FLOAT":
                value = self.float
                if self.stale_reads:
                    self.stale_reads, value = self.stale_reads - 1, self.stale_value
                return hal(name, "0x12345674", value)
            return hal(name, "0x12345675", "MODE_ON(0x1)" if self.mode == 1 else "MODE_OFF(0x0)")
        if tail[:3] == ["cmd", "car_service", "set-property-value"]:
            applies = self.freeze_after is None or len(self.writes) < self.freeze_after
            if self.before_write:
                self.before_write()
            if applies:
                if tail[3] == "TEST_FLOAT":
                    self.stale_value, self.stale_reads = self.float, self.settle_reads
                    self.float = float(tail[5])
                else:
                    self.mode = int(tail[5])
                self.side += 1
            self.finish_write(applies)
            return "Property is set successfully"
        applies = self.freeze_after is None or len(self.writes) < self.freeze_after
        if tail[:3] == ["cmd", "car_service", "set-group-volume"] and applies:
            self.gain = va.percent_to_gain(int(tail[5]), {"min": 0, "max": 38})
        elif tail[:3] == ["cmd", "car_service", "set-mute-car-volume-group"] and applies:
            self.muted = tail[5] == "mute"
        elif tail[:3] == ["cmd", "car_service", "day-night-mode"] and applies:
            self.day_mode = {"sensor": 0, "day": 1, "night": 2}[tail[3]]
        elif tail[:3] == ["cmd", "car_service", "set-display-state"] and applies:
            self.display[int(tail[3])] = tail[4] == "true"
        elif tail[:2] != ["cmd", "car_service"]:
            raise AssertionError(tail)
        self.finish_write(applies)
        return "set successfully"


def enum_line(prop, values):
    return ("  VehiclePropConfig{prop: %d, access: 3, changeMode: 1, areaConfigs: [VehicleAreaConfig{areaId: 0, "
            "minInt32Value: 0, maxInt32Value: 0, minInt64Value: 0, maxInt64Value: 0, minFloatValue: 0.0, "
            "maxFloatValue: 0.0, supportedEnumValues: %s, access: 3, supportVariableUpdateRate: true}], "
            "configArray: [], configString: , minSampleRate: 0.0, maxSampleRate: 0.0}\n" % (prop, values))


@pytest.fixture
def car(monkeypatch):
    fake = Car()
    monkeypatch.setattr(va, "_runner", fake)
    return fake


@pytest.fixture
def paths(tmp_path):
    return dict(evidence_path=tmp_path / "e.jsonl", report_path=tmp_path / "r.md")


def run_probe(paths, **options):
    return probe_controls.probe(SERIAL, candidate_translator._METADATA, **paths, **options)


def float_descriptor():
    configs, _ = parse_property_configs(FLOAT_CONFIG)
    values = va.parse_all(hal("TEST_FLOAT", "0x12345674", 1.0))
    metadata = json.loads(candidate_translator._METADATA.read_text())
    [entry] = build_vhal_inventory(configs, values, metadata, {})
    return entry.descriptor


def records(paths, kind):
    return [r for r in read_records(paths["evidence_path"]) if r["type"] == kind]


# --- test_control: write/restore invariants ----------------------------------------------------

def control(car, **changes):
    return test_control(partial(CandidateTranslator, SERIAL), replace(float_descriptor(), **changes))


def test_confirmed_write_is_restored_and_both_are_recorded(car):
    record = control(car)
    assert (record["outcome"], record["original"], record["target"]) == ("confirmed", 1.0, 1.5)
    assert record["restoration"]["verification"] == "confirmed" and not record["restoration_failed"]
    assert car.float == 1.0 and len(car.writes) == 2
    assert record["after_state"]["TEST_FLOAT@0"] == 1.5 and record["final_state"]["TEST_FLOAT@0"] == 1.0
    assert record["stationary"]["PARKING_BRAKE_ON@0"] is True


def test_mismatch_still_restores(car):
    car.freeze_after = 0  # the write is acknowledged but not applied
    record = control(car)
    assert record["outcome"] == "mismatch" and record["restoration"]["attempted"]
    assert record["restoration"]["verification"] == "confirmed" and not record["restoration_failed"]  # never changed


def test_read_failure_after_write_still_restores(car):
    car.read_fail_window = True
    record = control(car)
    assert record["outcome"] == "read_error"
    assert record["write"]["verification"] == "unknown"
    assert car.float == 1.0 and record["restoration"]["verification"] == "confirmed"


def test_lost_write_response_with_applied_change_still_restores(car):
    car.after_write[1] = va.AdapterError("write response lost")
    record = control(car)
    assert record["outcome"] == "write_error_confirmed_change"
    assert car.float == 1.0 and record["restoration"]["verification"] == "confirmed"


def test_unexpected_exception_during_write_still_restores(car):
    car.after_write[1] = RuntimeError("boom")
    record = control(car)
    assert record["outcome"] == "write_error" and "boom" in record["errors"][0]
    assert car.float == 1.0 and record["restoration"]["verification"] == "confirmed"


def test_unflagged_keyboard_interrupt_still_restores_then_propagates(car):
    car.after_write[1] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        control(car)
    assert car.float == 1.0 and len(car.writes) == 2


def test_restoration_failure_is_separate_from_the_write_outcome(car):
    car.freeze_after = 1
    record = control(car)
    assert record["outcome"] == "confirmed" and record["restoration"]["verification"] == "mismatch"
    assert record["restoration_failed"] is True and car.float == 1.5


@pytest.mark.parametrize("field,value", [("speed", 3.0), ("gear", "GEAR_DRIVE(0x8)"), ("brake", False)])
def test_no_write_unless_stationary(car, field, value):
    setattr(car, field, value)
    record = control(car)
    assert record["outcome"] == "skipped" and car.writes == [] and car.float == 1.0
    assert record["restoration"]["verification"] == "not_attempted" and not record["restoration_failed"]


def test_disabled_control_is_never_written(car):
    record = control(car, maximum=3.0)  # no longer matches the live range
    assert record["outcome"] == "disabled" and car.writes == []


class Stub:
    """A validated translator whose original cannot be captured; any write is a bug."""
    def __init__(self, descriptor, state):
        self.descriptor, self.discovery, self.state = descriptor, {"validated": True}, state
        self.capabilities = {descriptor.tool_name: candidate_translator.capability_for(descriptor)}
        self.write_attempts, self.executed = [], []

    def read_state(self):
        return self.state

    def execute(self, cmd):
        self.executed.append(cmd)
        raise AssertionError("must not write")

    execute_restoration = execute


@pytest.mark.parametrize("state", [
    {"unavailable": {"TEST_FLOAT@0": "UNAVAILABLE"}, "read_errors": {}},
    {"unavailable": {}, "read_errors": {"TEST_FLOAT@0": "timed out"}},
    {"unavailable": {}, "read_errors": {}, "TEST_FLOAT@0": 9.0},       # outside bounds
    {"unavailable": {}, "read_errors": {}, "TEST_FLOAT@0": "high"},    # wrong type
])
def test_no_write_without_a_validated_original(state):
    descriptor = float_descriptor()
    stub = Stub(descriptor, state)
    with pytest.raises((ValueError, va.AdapterError)):
        capture_original(stub, descriptor)
    record = test_control(lambda d: stub, descriptor)
    assert record["outcome"] == "read_error" and stub.executed == []


def test_display_off_does_not_prevent_restoration(car):
    car.speed_fails_while_display_off = True  # readback changes while the display is off
    entries, _ = discover_non_vhal(SERIAL)
    [display] = [e.descriptor for e in entries if e.enabled and e.area_id == 0 and e.descriptor.backend == "display_state"]
    record = test_control(partial(CandidateTranslator, SERIAL), display)
    assert record["outcome"] == "confirmed" and record["target"] is False
    assert record["restoration"]["verification"] == "confirmed" and car.display[0] is True


# --- probe: inventory, evidence, resume, side effects ----------------------------------------------

def test_inventory_only_makes_zero_writes_and_no_control_records(car, paths, capsys):
    result = run_probe(paths, inventory_only=True)
    assert result["exit_code"] == 0 and car.writes == []
    assert records(paths, "control") == [] and [r["type"] for r in read_records(paths["evidence_path"])][0] == "batch"
    assert read_records(paths["evidence_path"])[-1]["type"] == "end"
    assert "enabled VHAL" in capsys.readouterr().out and paths["report_path"].exists()


def test_batch_and_inventory_records_carry_discovery_facts(car, paths):
    run_probe(paths, inventory_only=True)
    [batch] = records(paths, "batch")
    assert batch["serial"] == SERIAL and batch["fingerprint"] == "fp-1" and batch["mode"] == "inventory-only"
    assert batch["metadata_source"] == SOURCE and batch["git_commit"]
    assert set(batch["raw_sha256"]) >= {"configs", "values", "car_service_dump", "display_dump", "help"}
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in batch["raw_sha256"].values())
    assert [f["identity"] for f in batch["config_failures"]] == ["BROKEN"]
    assert batch["enum_failures"] and "VehiclePropConfig" in batch["enum_failures"][0]["reason"]
    rows = {r["identity"]: r for r in records(paths, "inventory")}
    mode = rows["vhal:0x12345675@0x0"]
    assert mode["enabled"] and mode["descriptor"]["value_kind"] == "enum"
    assert mode["live"]["value_type"] == "INT32" and mode["live"]["change_mode"] == "ON_CHANGE"
    assert mode["live"]["status"] == "AVAILABLE" and mode["live"]["value"] == "MODE_OFF"
    cont = rows["vhal:0x12345680@0x0"]
    assert not cont["enabled"] and cont["descriptor"] is None and cont["reason"]
    assert sum(bool(r["descriptor"]) and r["descriptor"]["backend"] == "display_state" for r in rows.values()) == 3
    assert not rows["non_vhal:inject-vhal-event@-1"]["enabled"]


def test_damaged_enum_line_for_a_property_does_not_enable_it(car, paths):
    car.current_car_dump = lambda f=car.current_car_dump: f().replace("prop: 305419776, broken", "prop: 305419893, broken")
    run_probe(paths, inventory_only=True)
    row = {r["identity"]: r for r in records(paths, "inventory")}["vhal:0x12345675@0x0"]
    assert not row["enabled"] and "enum" in row["reason"]


def test_full_run_tests_every_enabled_control_once_and_restores_all(car, paths, capsys):
    result = run_probe(paths)
    controls = records(paths, "control")
    assert result["exit_code"] == 0 and len(controls) == 8
    assert {c["outcome"] for c in controls} == {"confirmed"}
    assert all(c["restoration"]["verification"] == "confirmed" for c in controls)
    assert len(car.writes) == 16 and car.float == 1.0 and car.mode == 0 and car.display == {0: True, 2: True, 3: True}
    assert [r["type"] for r in read_records(paths["evidence_path"])][-3:] == ["control", "side_effects", "end"]
    out = capsys.readouterr().out
    assert re.search(r"\[1/8\] .* confirmed, restored, ~\d+ min left", out) and "[8/8]" in out
    assert "Verified controls (8)" in paths["report_path"].read_text()


def test_side_effects_list_changed_keys_but_not_continuous_ones(car, paths):
    run_probe(paths)
    [effects] = records(paths, "side_effects")
    assert effects["changes"] == {"TEST_SIDE@0": {"before": 0, "after": 4}}  # 2 VHAL controls x 2 writes
    assert "TEST_SIDE@0" in paths["report_path"].read_text() and "TEST_CONT" not in effects["changes"]


def test_restoration_failure_stops_later_controls_and_still_reports(car, paths):
    car.freeze_after = 1
    result = run_probe(paths)
    controls = records(paths, "control")
    assert result["exit_code"] == 1 and len(controls) == 1 and controls[0]["restoration_failed"]
    assert len(car.writes) == 2 and records(paths, "side_effects") and records(paths, "end")[0]["exit_code"] == 1
    report = paths["report_path"].read_text()
    assert report.index("Restoration failures (1)") < report.index("Failed control tests")


def test_failed_control_without_restoration_failure_does_not_stop_the_run(car, paths):
    car.after_write[1] = va.AdapterError("write response lost")
    result = run_probe(paths)
    controls = records(paths, "control")
    assert result["exit_code"] == 0 and len(controls) == 8
    assert controls[0]["outcome"] == "write_error_confirmed_change"


ORIGINAL_STATE = dict(float=1.0, mode=0, gain=32, muted=False, day_mode=0, display={0: True, 2: True, 3: True})


def assert_original_state(car):
    assert {k: getattr(car, k) for k in ORIGINAL_STATE} == ORIGINAL_STATE


def base_write_call(runner_call):
    fake = Car()
    runner_call(fake)
    return fake.first_write_call


@pytest.mark.parametrize("offset", range(0, 16))
@pytest.mark.parametrize("signals", [(signal.SIGTERM,), (signal.SIGINT, signal.SIGHUP), (signal.SIGTERM, signal.SIGTERM)])
def test_signals_never_skip_the_restoring_write(monkeypatch, offset, signals):
    base = base_write_call(lambda fake: (monkeypatch.setattr(va, "_runner", fake), control(fake)))
    fake = Car()
    monkeypatch.setattr(va, "_runner", fake)
    fake.fire = {base + offset: signals[:1], base + offset + 1: signals[1:]}
    with StopFlag() as flag:
        record = control(fake)
    assert fake.fired == len(signals) and flag.signal
    assert record["outcome"] == "confirmed" and record["restoration"]["verification"] == "confirmed"
    assert_original_state(fake)


@pytest.mark.parametrize("offset", range(0, 60, 3))
def test_signal_anywhere_in_a_run_restores_records_and_exits_130(car, paths, monkeypatch, offset):
    dry = Car()
    monkeypatch.setattr(va, "_runner", dry)
    run_probe(dict(evidence_path=paths["evidence_path"].with_name("dry.jsonl"), report_path=paths["report_path"]))
    monkeypatch.setattr(va, "_runner", car)
    car.fire = {dry.first_write_call + offset: (signal.SIGTERM,)}
    result = run_probe(paths)
    controls = records(paths, "control")
    assert car.fired == 1 and result["exit_code"] == 130 and 1 <= len(controls) < 8
    assert all(c["restoration"]["verification"] in {"confirmed", "not_attempted"} for c in controls)
    assert_original_state(car)
    assert [r["exit_code"] for r in records(paths, "end")] == [130] and records(paths, "side_effects")
    assert paths["report_path"].exists()


def test_signal_during_the_final_side_effect_read_still_writes_end_and_report(car, paths):
    car.fire_on_values_call = {2: (signal.SIGTERM,)}
    result = run_probe(paths)
    assert car.fired == 1 and result["exit_code"] == 130 and len(records(paths, "control")) == 8
    assert records(paths, "end")[0]["exit_code"] == 130 and paths["report_path"].exists()
    assert records(paths, "side_effects")


def test_signal_handlers_are_restored_after_the_run(car, paths):
    before = [signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)]
    run_probe(paths)
    assert [signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)] == before


def test_intent_is_flushed_before_the_first_write(car, paths):
    seen = []
    car.before_write = lambda: seen.append(read_records(paths["evidence_path"])[-1])
    run_probe(paths)
    assert seen[0]["type"] == "intent" and seen[0]["candidate_id"] == "vhal:0x12345674@0x0"
    assert (seen[0]["original"], seen[0]["target"]) == (1.0, 1.5) and seen[0]["ts"]


def crashed_run(car, paths):
    """State after a kill -9 between the write and the control record: intent on disk, value changed."""
    run_probe(paths, inventory_only=True)
    append_record(paths["evidence_path"], {"type": "intent", "candidate_id": "vhal:0x12345674@0x0",
                                           "original": 1.0, "target": 1.5, "ts": "t"})
    car.float = 1.5


def test_resume_refuses_an_intent_whose_original_is_not_observed(car, paths):
    crashed_run(car, paths)
    with pytest.raises(RuntimeError, match="original"):
        run_probe(paths, resume=True)
    assert car.writes == []


def test_resume_retests_an_intent_once_its_original_is_back(car, paths):
    crashed_run(car, paths)
    car.float = 1.0
    assert run_probe(paths, resume=True)["exit_code"] == 0
    latest = {r["candidate_id"]: r for r in records(paths, "control")}
    assert len(latest) == 8 and latest["vhal:0x12345674@0x0"]["outcome"] == "confirmed"


def test_existing_evidence_is_never_appended_without_resume(car, paths):
    paths["evidence_path"].write_text('{"type": "batch"}\n')
    with pytest.raises(FileExistsError):
        run_probe(paths)
    assert car.writes == []


def test_resume_skips_completed_controls_and_adds_no_duplicates(car, paths):
    run_probe(paths)
    writes = len(car.writes)
    result = run_probe(paths, resume=True)
    assert result["exit_code"] == 0 and len(car.writes) == writes
    assert len(records(paths, "control")) == 8 and len(records(paths, "batch")) == 2


def test_resume_after_inventory_only_runs_the_controls(car, paths):
    run_probe(paths, inventory_only=True)
    run_probe(paths, resume=True)
    assert len(records(paths, "control")) == 8


def test_resume_refuses_a_different_build_or_serial(car, paths):
    run_probe(paths, inventory_only=True)
    car.fingerprint = "fp-2"
    with pytest.raises(RuntimeError, match="fingerprint"):
        run_probe(paths, resume=True)
    assert car.writes == []
    with pytest.raises(RuntimeError, match="serial"):
        probe_controls.probe("emulator-5556", candidate_translator._METADATA, **paths, resume=True)


def test_resume_requires_a_prior_restoration_failure_to_be_repaired(car, paths):
    car.freeze_after = 1
    run_probe(paths)
    writes = len(car.writes)
    with pytest.raises(RuntimeError, match="original"):
        run_probe(paths, resume=True)  # TEST_FLOAT is still 1.5, not its recorded original 1.0
    assert len(car.writes) == writes
    car.freeze_after, car.float = None, 1.0  # operator repairs the car
    assert run_probe(paths, resume=True)["exit_code"] == 0
    assert len(records(paths, "control")) == 8


@pytest.mark.parametrize("serial", ["", "R5CT123456", "127.0.0.1:5555", "emulator-", "emulator-5554 "])
def test_probe_rejects_missing_or_physical_serials_before_any_adb(monkeypatch, paths, serial):
    monkeypatch.setattr(va, "_runner", lambda *a: pytest.fail("adb must not be reached"))
    with pytest.raises(ValueError):
        probe_controls.probe(serial, candidate_translator._METADATA, **paths)


def test_capture_fixtures_only_when_requested(car, paths, tmp_path):
    run_probe(paths, inventory_only=True)
    assert not (tmp_path / "fx").exists()
    paths["evidence_path"].unlink()
    run_probe(paths, inventory_only=True, capture_dir=tmp_path / "fx")
    assert {p.name for p in (tmp_path / "fx").iterdir()} >= {"configs.txt", "values.txt", "car_service_dump.txt"}


# --- CLI -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [[], ["--serial", "R5CT123456"], ["--serial", "127.0.0.1:5555"]])
def test_cli_rejects_missing_and_physical_serials(argv):
    # the serial is validated before any adb call, so this subprocess cannot reach a device
    p = subprocess.run([sys.executable, "experiments/probe_controls.py", *argv], capture_output=True,
                       text=True, cwd=ROOT)
    assert p.returncode == 2 and "--serial" in p.stderr


def test_cli_inventory_only_starts_no_control_tests(car, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code = probe_controls.main(["--serial", SERIAL, "--evidence", "e.jsonl", "--report", "r.md", "--inventory-only"])
    assert code == 0 and car.writes == [] and (tmp_path / "r.md").exists()


def test_cli_exit_codes(car, tmp_path):
    args = ["--serial", SERIAL, "--evidence", str(tmp_path / "e.jsonl"), "--report", str(tmp_path / "r.md")]
    car.freeze_after = 1
    assert probe_controls.main(args) == 1
    assert probe_controls.main(args) == 2  # refuses to append without --resume


def test_generated_bench_outputs_are_ignored():
    for name in ("logs/control_probe.jsonl", "logs/control_probe.md"):
        assert subprocess.run(["git", "check-ignore", "-q", name], cwd=ROOT).returncode == 0


# --- fix round 1: false confirmation, settle polling, report honesty, endings, minors -----------------

class Writer:
    """Translator stub whose pre-write observation and readback are scripted."""
    def __init__(self, descriptor, before):
        self.descriptor, self.discovery, self.before = descriptor, {"validated": True}, before
        self.capabilities = {descriptor.tool_name: candidate_translator.capability_for(descriptor)}
        self.write_attempts, self.restored = [], []
        self.key = descriptor.observation_key

    def read_state(self):
        return {"unavailable": {}, "read_errors": {}, self.key: 1.0}

    def execute(self, cmd):
        self.write_attempts.append(cmd)
        return Result(True, True, state_before=self.before, state_after={self.key: 1.5}, write_attempted=True,
                      verification="confirmed")

    def execute_restoration(self, cmd):
        self.restored.append(cmd)
        return Result(True, True, state_after={self.key: 1.0}, write_attempted=True, verification="confirmed")


@pytest.mark.parametrize("before,outcome", [
    ({}, "read_error"), ({"TEST_FLOAT@0": 0.5}, "mismatch"), ({"TEST_FLOAT@0": 1.0000001}, "confirmed")])
def test_confirmed_requires_the_pre_write_observation_to_match_the_original(before, outcome):
    descriptor = float_descriptor()
    writer = Writer(descriptor, before)
    record = test_control(lambda d: writer, descriptor)
    assert record["outcome"] == outcome and record["pre_write"] == before.get("TEST_FLOAT@0")
    assert (outcome == "confirmed") or record["reason"]
    assert [c.args["value"] for c in writer.restored] == [1.0] and record["restoration"]["verification"] == "confirmed"


def test_normal_vhal_write_is_refused_when_the_candidate_observation_is_unavailable(car):
    translator = CandidateTranslator(SERIAL, float_descriptor())
    car.candidate_reads_fail = True
    result = translator.execute(Command("set_test_float_a0", {"value": 1.5}))
    assert not result.accepted and not result.write_attempted and car.writes == []
    assert "observation unavailable" in result.error


def test_readback_that_settles_within_two_seconds_is_confirmed(car):
    car.settle_reads = 3
    record = control(car)
    assert record["outcome"] == "confirmed" and record["restoration"]["verification"] == "confirmed"


def test_readback_that_never_settles_is_still_a_mismatch(car):
    car.settle_reads = 10_000
    record = control(car)
    assert record["outcome"] == "mismatch" and record["restoration_failed"]
    reads = [c for c in car.calls_seen if c[:3] == ["cmd", "car_service", "get-property-value"] and c[3] == "TEST_FLOAT"]
    assert len(reads) < 60  # polling is bounded by the 2 s window, not unbounded


def test_stationary_skip_keeps_the_read_errors(car):
    translator = CandidateTranslator(SERIAL, float_descriptor())
    car.speed_fails = True
    record = test_control(lambda d: translator, float_descriptor())
    assert record["outcome"] == "skipped" and car.writes == []
    assert "PERF_VEHICLE_SPEED@0" in record["stationary"]["read_errors"]


def test_report_shows_side_effect_errors_disabled_controls_and_early_stop(car, paths):
    car.freeze_after = 1
    run_probe(paths)
    text = paths["report_path"].read_text()
    assert "stopped early" in text and "7 enabled controls untested" in text
    base = [r for r in read_records(paths["evidence_path"])]
    base.append({"type": "side_effects", "changes": {}, "error": "before dump is empty"})
    base.append({"type": "control", "candidate_id": "x", "descriptor": {}, "original": 1, "target": 2,
                 "outcome": "disabled", "reason": "stale descriptor", "errors": [], "write": None, "restoration_failed": False,
                 "restoration": {"verification": "not_attempted"}})
    rendered = render_report(base)
    assert "READ ERROR: before dump is empty" in rendered and "x: stale descriptor" in rendered


def test_empty_side_effect_dump_is_an_error_not_none(car, paths, monkeypatch):
    original = car.values
    calls = []
    car.values = lambda: "" if calls.append(1) or len(calls) == 2 else original()
    run_probe(paths)
    [effects] = records(paths, "side_effects")
    assert effects["error"] and "READ ERROR" in paths["report_path"].read_text()


def test_non_automotive_emulator_is_refused_before_anything_else(car, tmp_path):
    car.features = "feature:android.hardware.type.watch"
    args = ["--serial", SERIAL, "--evidence", str(tmp_path / "e.jsonl"), "--report", str(tmp_path / "r.md")]
    assert probe_controls.main(args) == 2 and car.writes == []
    assert not (tmp_path / "e.jsonl").exists()


def test_resume_appends_a_batch_and_the_missing_inventory_rows(car, paths):
    run_probe(paths, inventory_only=True)
    lines = paths["evidence_path"].read_text().splitlines()
    kept = [l for l in lines if '"type": "inventory"' not in l or "TEST_MODE" not in l]
    paths["evidence_path"].write_text("\n".join(kept) + "\n")
    run_probe(paths, resume=True)
    assert len(records(paths, "batch")) == 2
    ids = [r["identity"] for r in records(paths, "inventory")]
    assert ids.count("vhal:0x12345675@0x0") == 1 and len(ids) == len(set(ids))


def test_truncated_evidence_line_gives_a_clear_error(car, paths):
    run_probe(paths, inventory_only=True)
    with open(paths["evidence_path"], "a") as handle:
        handle.write('{"type": "control", "candi')
    with pytest.raises(ValueError, match=r"e\.jsonl.*line \d+"):
        run_probe(paths, resume=True)


def test_readers_use_the_latest_control_record_per_candidate(car, paths):
    from experiments.control_bench import latest_controls
    old = {"type": "control", "candidate_id": "c", "restoration_failed": True}
    assert latest_controls([old, {**old, "restoration_failed": False}])["c"]["restoration_failed"] is False


# --- follow-up: lost connections, ignored signals, report counts ------------------------------------

def test_lost_connection_stops_the_run_and_resume_retests_the_skipped_controls(car, paths):
    car.offline_when = lambda tail: tail[:4] == ["cmd", "car_service", "get-carpropertyconfig", "TEST_MODE"]
    result = run_probe(paths)
    assert result["exit_code"] == 3 and "connection lost" in result["stopped"]
    assert [c["outcome"] for c in records(paths, "control")] == ["confirmed", "disabled"]
    assert "connection lost" in records(paths, "end")[0]["stopped"]
    car.offline, car.offline_when = False, None
    assert run_probe(paths, resume=True)["exit_code"] == 0
    latest = latest_controls(read_records(paths["evidence_path"]))
    assert len(latest) == 8 and {c["outcome"] for c in latest.values()} == {"confirmed"}
    assert len(car.writes) == 16  # the control that already wrote was not repeated


def test_resume_skips_only_candidates_whose_latest_record_attempted_a_write():
    records_ = [
        {"type": "control", "candidate_id": "a", "write": {"executed": True}, "restoration_failed": False},
        {"type": "control", "candidate_id": "b", "write": None, "restoration_failed": False},
        {"type": "control", "candidate_id": "c", "write": None, "restoration_failed": False},
        {"type": "control", "candidate_id": "c", "write": {"executed": True}, "restoration_failed": False},
    ]
    assert unresolved(records_)[0] == {"a", "c"}


def test_an_ignored_signal_stays_ignored(monkeypatch):
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with StopFlag():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            assert signal.getsignal(signal.SIGTERM) != signal.SIG_DFL
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, previous)


def test_report_always_counts_untested_controls_and_dedupes_parser_failures(car, paths):
    run_probe(paths, inventory_only=True)
    assert "Untested enabled controls: 8" in paths["report_path"].read_text()
    run_probe(paths, resume=True)
    text = render_report(read_records(paths["evidence_path"]))
    assert "Untested enabled controls: 0" in text
    assert text.count("config_failures BROKEN") == 1 and text.count("enum_failures") == 1
