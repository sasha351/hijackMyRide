from dataclasses import replace

import pytest

from assistant.candidate_translator import CandidateTranslator
from assistant.contract import Command
from assistant.controls import ControlDescriptor
from translator import vehicle_adapter as va


FLOAT_CONFIG = """Property:TEST_FLOAT(0x12345674), group:VENDOR(0x20000000), areaType:GLOBAL(0x0), valueType:FLOAT(0x600000),
    access:READ_WRITE(0x3), changeMode:ON_CHANGE(0x1), configArray:[], minSampleRateHz:0.000000, maxSampleRateHz:0.000000
        areaId:GLOBAL(0x0), access:READ_WRITE(0x3), f min:0.000000, f max:2.000000, i min:0, i max:0, i64 min:0, i64 max:0
"""
ENUM_CONFIG = """Property:TEST_MODE(0x12345675), group:VENDOR(0x20000000), areaType:GLOBAL(0x0), valueType:INT32(0x400000),
    access:READ_WRITE(0x3), changeMode:ON_CHANGE(0x1), configArray:[], minSampleRateHz:0.000000, maxSampleRateHz:0.000000
        areaId:GLOBAL(0x0), access:READ_WRITE(0x3), i min:0, i max:1, i64 min:0, i64 max:0
"""


def descriptor(**changes):
    base = ControlDescriptor(
        "vhal:0x12345674@0x0", "set_test_float_a0", "Test ratio", "TEST_FLOAT",
        "0x12345674", "GLOBAL", 0, "vhal", "value", "number", "RATIO", 0.0,
        2.0, 0.5, None, "TEST_FLOAT@0", "AOSP Android 15 API 35", "0x12345674",
    )
    return replace(base, **changes)


def enum_descriptor():
    return ControlDescriptor(
        "vhal:0x12345675@0x0", "set_test_mode_a0", "Test mode", "TEST_MODE",
        "0x12345675", "GLOBAL", 0, "vhal", "value", "enum", "MODE", 0, 1,
        None, (0, 1), "TEST_MODE@0", "AOSP Android 15 API 35", "0x12345675",
    )


class Car:
    def __init__(self, *, enum=False):
        self.enum = enum
        self.value = 0 if enum else 1.0
        self.writes = []
        self.config = ENUM_CONFIG if enum else FLOAT_CONFIG
        self.stationary = {
            "PERF_VEHICLE_SPEED": 0.0,
            "CURRENT_GEAR": "GEAR_PARK(0x4)",
            "GEAR_SELECTION": "GEAR_PARK(0x4)",
            "PARKING_BRAKE_ON": True,
        }
        self.return_other = self.unavailable = self.fail_read = False
        self.lose_write_response = self.mismatch = False

    @staticmethod
    def _line(name, property_id, value, *, status="AVAILABLE", area="GLOBAL", area_id=0):
        rendered = "TRUE" if value is True else "FALSE" if value is False else str(value)
        return (f"HalPropValue{{Property ID: {name}({property_id}), Area ID: {area}(0x{area_id:x}), "
                f"ElapsedRealtimeNanos: 1, Status: {status}(0x0), Value: {rendered}}}")

    def __call__(self, args, timeout):
        tail = args[4:]
        if tail == ["pm", "list", "features"]:
            return "feature:android.hardware.type.automotive\n"
        if tail[:3] == ["cmd", "car_service", "get-carpropertyconfig"]:
            return self.config
        if tail[:3] == ["cmd", "car_service", "get-property-value"]:
            name = tail[3]
            if self.fail_read and self.writes and name in {"TEST_FLOAT", "TEST_MODE"}:
                raise va.AdapterError("candidate read failed")
            if name in {"TEST_FLOAT", "TEST_MODE"}:
                prop_name = "OTHER_PROPERTY" if self.return_other else name
                prop_id = "0x12345674" if name == "TEST_FLOAT" else "0x12345675"
                value = self.value
                if self.enum:
                    value = "MODE_ON(0x1)" if value == 1 else "MODE_OFF(0x0)"
                status = "UNAVAILABLE" if self.unavailable else "AVAILABLE"
                return self._line(prop_name, prop_id, value, status=status)
            if name == "PERF_VEHICLE_SPEED":
                value = self.stationary[name]
                if value is None:
                    raise va.AdapterError("speed missing")
                return self._line(name, "0x11600207", value)
            if name in {"CURRENT_GEAR", "GEAR_SELECTION"}:
                value = self.stationary[name]
                if value is None:
                    raise va.AdapterError("gear missing")
                prop_id = "0x11400401" if name == "CURRENT_GEAR" else "0x11400400"
                return self._line(name, prop_id, value)
            if name == "PARKING_BRAKE_ON":
                value = self.stationary[name]
                if value is None:
                    raise va.AdapterError("parking brake missing")
                return self._line(name, "0x11200402", value)
        if tail[:3] == ["cmd", "car_service", "set-property-value"]:
            expected = ["TEST_MODE", "0"] if self.enum else ["TEST_FLOAT", "0"]
            assert tail[3:5] == expected
            self.writes.append(tail)
            if not self.mismatch:
                self.value = int(tail[5]) if self.enum else float(tail[5])
            if self.lose_write_response:
                raise va.AdapterError("write response lost")
            return "Property is set successfully"
        raise AssertionError(tail)


@pytest.fixture
def car(monkeypatch):
    fake = Car()
    monkeypatch.setattr(va, "_runner", fake)
    return fake


def test_exposes_only_fixed_candidate_and_confirms_write_by_readback(car):
    translator = CandidateTranslator("emulator-5554", descriptor())
    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state", "set_test_float_a0"]

    result = translator.execute(Command("set_test_float_a0", {"value": 1.5}))

    assert result.accepted and result.executed and result.write_attempted
    assert result.verification == "confirmed"
    assert result.state_after["TEST_FLOAT@0"] == 1.5
    assert car.writes == [["cmd", "car_service", "set-property-value", "TEST_FLOAT", "0", "1.5"]]


@pytest.mark.parametrize("command", [
    Command("set_other_a0", {"value": 1.5}),
    Command("set_test_float_a0", {"value": 1.5, "property": "OTHER_PROPERTY"}),
    Command("set_test_float_a0", {"value": 1.5, "area": 4}),
    Command("set_test_float_a0", {"value": 0.1}),
])
def test_rejects_other_targets_tools_and_invalid_values_before_write(car, command):
    result = CandidateTranslator("emulator-5554", descriptor()).execute(command)
    assert not result.accepted and not result.executed and not result.write_attempted
    assert result.verification == "not_attempted"
    assert car.writes == []


@pytest.mark.parametrize("change", ["access", "range", "step"])
def test_stale_live_or_descriptor_semantics_disable_candidate(car, change):
    candidate = descriptor()
    if change == "access":
        car.config = car.config.replace("READ_WRITE", "READ")
    elif change == "range":
        car.config = car.config.replace("f max:2.000000", "f max:3.000000")
    else:
        candidate = descriptor(step=0.3)

    translator = CandidateTranslator("emulator-5554", candidate)

    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]
    assert not translator.capabilities[candidate.tool_name]["enabled"]
    assert translator.capabilities[candidate.tool_name]["reason"]


def test_malformed_descriptor_field_disables_instead_of_raising(car):
    candidate = descriptor(metadata_source=None)

    translator = CandidateTranslator("emulator-5554", candidate)

    assert translator.capabilities[candidate.tool_name]["enabled"] is False
    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]


def test_integer_candidate_accepts_matching_int64_live_type(car):
    car.config = ENUM_CONFIG.replace("TEST_MODE", "TEST_COUNT").replace(
        "INT32(0x400000)", "INT64(0x500000)").replace("i64 max:0", "i64 max:1")
    car.enum = True
    candidate = replace(
        enum_descriptor(), candidate_id="vhal:0x12345675@0x0", tool_name="set_test_count_a0",
        property_name="TEST_COUNT", value_kind="integer", unit="COUNT", step=1,
        allowed_values=None, observation_key="TEST_COUNT@0",
    )
    original_call = car.__call__

    def renamed(args, timeout):
        if args[4:7] == ["cmd", "car_service", "get-property-value"] and args[7] == "TEST_COUNT":
            copied = list(args)
            copied[7] = "TEST_MODE"
            return original_call(copied, timeout).replace("TEST_MODE", "TEST_COUNT").replace(
                "MODE_ON(0x1)", "1")
        return original_call(args, timeout)

    va._runner = renamed

    translator = CandidateTranslator("emulator-5554", candidate)

    assert translator.capabilities[candidate.tool_name]["enabled"] is True


@pytest.mark.parametrize("mode,field", [("return_other", "read_errors"), ("unavailable", "unavailable")])
def test_partial_candidate_observations_remain_separate(car, mode, field):
    translator = CandidateTranslator("emulator-5554", descriptor())
    setattr(car, mode, True)

    state = translator.read_state()

    assert "TEST_FLOAT@0" in state[field]
    other = "unavailable" if field == "read_errors" else "read_errors"
    assert "TEST_FLOAT@0" not in state[other]
    assert "TEST_FLOAT@0" not in {k for k in state if k not in {"unavailable", "read_errors"}}


def test_missing_stationary_observation_aborts_before_write(car):
    translator = CandidateTranslator("emulator-5554", descriptor())
    car.stationary["GEAR_SELECTION"] = None

    result = translator.execute(Command("set_test_float_a0", {"value": 1.5}))

    assert not result.accepted and not result.executed and not result.write_attempted
    assert result.verification == "not_attempted"
    assert result.error == "stationary precondition unavailable"
    assert car.writes == []


@pytest.mark.parametrize(
    "mode,executed,verification,error",
    [
        ("lose_write_response", False, "confirmed", "write response lost"),
        ("mismatch", True, "mismatch", None),
        ("fail_read", True, "unknown", None),
    ],
)
def test_uncertain_write_outcomes_are_decided_only_by_readback(car, mode, executed, verification, error):
    translator = CandidateTranslator("emulator-5554", descriptor())
    setattr(car, mode, True)

    result = translator.execute(Command("set_test_float_a0", {"value": 1.5}))

    assert result.accepted and result.write_attempted
    assert result.executed is executed
    assert result.verification == verification
    assert (error is None and result.error is None) or error in result.error
    if mode == "fail_read":
        assert result.state_after["read_errors"] == {"TEST_FLOAT@0": "candidate read failed"}
        assert result.state_after["unavailable"] == {}


def test_restoration_bypasses_only_stationary_and_normalizes_named_enum_readback(monkeypatch):
    car = Car(enum=True)
    monkeypatch.setattr(va, "_runner", car)
    translator = CandidateTranslator("emulator-5554", enum_descriptor())
    car.stationary["PERF_VEHICLE_SPEED"] = None

    normal = translator.execute(Command("set_test_mode_a0", {"value": 1}))
    restored = translator.execute_restoration(Command("set_test_mode_a0", {"value": 1}))

    assert not normal.write_attempted
    assert restored.write_attempted and restored.executed and restored.verification == "confirmed"
    assert restored.state_after["TEST_MODE@0"] == 1


@pytest.mark.parametrize("serial", [None, "", "device-1234", "emulator-5554; reboot"])
def test_requires_explicit_emulator_serial(car, serial):
    with pytest.raises(ValueError):
        CandidateTranslator(serial, descriptor())
