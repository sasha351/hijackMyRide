import json
from dataclasses import replace

import pytest

from assistant import candidate_translator
from assistant.candidate_translator import CandidateTranslator
from assistant.contract import Command
from assistant.controls import ControlDescriptor
from translator import vehicle_adapter as va


SOURCE = json.loads(candidate_translator._METADATA.read_text())["source"]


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
        2.0, 0.5, None, "TEST_FLOAT@0", SOURCE, "0x12345674",
    )
    return replace(base, **changes)


def enum_descriptor():
    return ControlDescriptor(
        "vhal:0x12345675@0x0", "set_test_mode_a0", "Test mode", "TEST_MODE",
        "0x12345675", "GLOBAL", 0, "vhal", "value", "enum", "MODE", 0, 1,
        None, (0, 1), "TEST_MODE@0", SOURCE, "0x12345675", ("MODE_OFF", "MODE_ON"),
    )


def enum_dump(values, prop=0x12345675):
    return ("  VehiclePropConfig{prop: %d, access: 3, changeMode: 1, areaConfigs: [VehicleAreaConfig{areaId: 0, "
            "minInt32Value: 0, maxInt32Value: 0, minInt64Value: 0, maxInt64Value: 0, minFloatValue: 0.0, "
            "maxFloatValue: 0.0, supportedEnumValues: %s, access: 3, supportVariableUpdateRate: true}], "
            "configArray: [], configString: , minSampleRate: 0.0, maxSampleRate: 0.0}\n" % (prop, values))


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
        self.stationary_wrong_id = {}
        self.stationary_wrong_area = {}
        self.calls = []
        self.dump = enum_dump("[0, 1]")

    @staticmethod
    def _line(name, property_id, value, *, status="AVAILABLE", area="GLOBAL", area_id=0):
        rendered = "TRUE" if value is True else "FALSE" if value is False else str(value)
        return (f"HalPropValue{{Property ID: {name}({property_id}), Area ID: {area}(0x{area_id:x}), "
                f"ElapsedRealtimeNanos: 1, Status: {status}(0x0), Value: {rendered}}}")

    def __call__(self, args, timeout):
        self.calls.append(args[4:])
        tail = args[4:]
        if tail == ["pm", "list", "features"]:
            return "feature:android.hardware.type.automotive\n"
        if tail[:3] == ["cmd", "car_service", "get-carpropertyconfig"]:
            return self.config
        if tail == ["dumpsys", "car_service"]:
            return self.dump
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
                return self._line(name, self.stationary_wrong_id.get(name, "0x11600207"), value,
                                  area=self.stationary_wrong_area.get(name, "GLOBAL"))
            if name in {"CURRENT_GEAR", "GEAR_SELECTION"}:
                value = self.stationary[name]
                if value is None:
                    raise va.AdapterError("gear missing")
                prop_id = "0x11400401" if name == "CURRENT_GEAR" else "0x11400400"
                return self._line(name, self.stationary_wrong_id.get(name, prop_id), value,
                                  area=self.stationary_wrong_area.get(name, "GLOBAL"))
            if name == "PARKING_BRAKE_ON":
                value = self.stationary[name]
                if value is None:
                    raise va.AdapterError("parking brake missing")
                return self._line(name, self.stationary_wrong_id.get(name, "0x11200402"), value,
                                  area=self.stationary_wrong_area.get(name, "GLOBAL"))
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


class ScalarCar(Car):
    def __init__(self, candidate, current):
        super().__init__()
        self.candidate = candidate
        self.value = current
        type_name, type_code = {
            "boolean": ("BOOLEAN", "0x200000"),
            "integer": ("INT32", "0x400000"),
            "number": ("FLOAT", "0x600000"),
            "enum": ("INT32", "0x400000"),
        }[candidate.value_kind]
        bounds = ("" if candidate.value_kind == "boolean" else
                  f", {'f' if candidate.value_kind == 'number' else 'i'} min:{candidate.minimum}, "
                  f"{'f' if candidate.value_kind == 'number' else 'i'} max:{candidate.maximum}")
        self.config = (
            f"Property:{candidate.property_name}({candidate.property_id}), group:VENDOR(0x20000000), "
            f"areaType:GLOBAL(0x0), valueType:{type_name}({type_code}),\n"
            "    access:READ_WRITE(0x3), changeMode:ON_CHANGE(0x1), configArray:[], "
            "minSampleRateHz:0.000000, maxSampleRateHz:0.000000\n"
            f"        areaId:GLOBAL(0x0), access:READ_WRITE(0x3){bounds}\n"
        )

    def __call__(self, args, timeout):
        tail = args[4:]
        if tail[:3] == ["cmd", "car_service", "get-carpropertyconfig"]:
            self.calls.append(tail)
            return self.config
        if tail[:3] == ["cmd", "car_service", "get-property-value"] and tail[3] == self.candidate.property_name:
            self.calls.append(tail)
            value = self.value
            if self.candidate.value_kind == "enum":
                value = "MODE_ON(0x1)" if value == 1 else "MODE_OFF(0x0)"
            return self._line(self.candidate.property_name, self.candidate.property_id, value)
        if tail[:3] == ["cmd", "car_service", "set-property-value"]:
            assert tail[3:5] == [self.candidate.property_name, "0"]
            self.calls.append(tail)
            self.writes.append(tail)
            if self.candidate.value_kind == "boolean":
                self.value = tail[5] == "true"
            elif self.candidate.value_kind in {"integer", "enum"}:
                self.value = int(tail[5])
            else:
                self.value = float(tail[5])
            return "Property is set successfully"
        return super().__call__(args, timeout)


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


@pytest.mark.parametrize("candidate,current,target,serialized", [
    (ControlDescriptor("vhal:0x12345679@0x0", "set_test_boolean_a0", "Test Boolean",
                       "TEST_BOOLEAN", "0x12345679", "GLOBAL", 0, "vhal", "value", "boolean",
                       "BOOLEAN", None, None, None, None, "TEST_BOOLEAN@0", SOURCE, "0x12345679"),
     False, True, "true"),
    (ControlDescriptor("vhal:0x12345678@0x0", "set_test_int_a0", "Test Int",
                       "TEST_INT", "0x12345678", "GLOBAL", 0, "vhal", "value", "integer",
                       "COUNT", 0, 2, 1, None, "TEST_INT@0", SOURCE, "0x12345678"),
     1, 2, "2"),
    (descriptor(), 1.0, 1.5, "1.5"),
    (enum_descriptor(), 0, 1, "1"),
])
def test_each_scalar_kind_is_confirmed_by_typed_readback(monkeypatch, candidate, current, target, serialized):
    car = ScalarCar(candidate, current)
    monkeypatch.setattr(va, "_runner", car)

    result = CandidateTranslator("emulator-5554", candidate).execute(
        Command(candidate.tool_name, {candidate.argument: target}))

    assert result.executed and result.verification == "confirmed"
    assert result.state_after[candidate.observation_key] == target
    assert car.writes[0][5] == serialized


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


@pytest.mark.parametrize("change", ["access", "range"])
def test_stale_live_or_descriptor_semantics_disable_candidate(car, change):
    candidate = descriptor()
    if change == "access":
        car.config = car.config.replace("READ_WRITE", "READ")
    elif change == "range":
        car.config = car.config.replace("f max:2.000000", "f max:3.000000")
    translator = CandidateTranslator("emulator-5554", candidate)

    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]
    assert not translator.capabilities[candidate.tool_name]["enabled"]
    assert translator.capabilities[candidate.tool_name]["reason"]


def test_revalidation_selects_fixed_area_from_multi_area_named_config(car):
    car.config += ("        areaId:OTHER(0x1), access:READ_WRITE(0x3), "
                   "f min:0.000000, f max:2.000000, i min:0, i max:0, i64 min:0, i64 max:0\n")

    translator = CandidateTranslator("emulator-5554", descriptor())

    assert translator.capabilities[descriptor().tool_name]["enabled"] is True


@pytest.mark.parametrize("candidate", [
    descriptor(step=1.0),
    descriptor(unit="PERCENT"),
    replace(enum_descriptor(), allowed_values=(0,)),
])
def test_forged_pinned_semantics_disable_before_write(monkeypatch, candidate):
    car = Car(enum=candidate.value_kind == "enum")
    monkeypatch.setattr(va, "_runner", car)

    translator = CandidateTranslator("emulator-5554", candidate)
    result = translator.execute(Command(candidate.tool_name, {candidate.argument: 1}))

    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]
    assert not result.write_attempted
    assert car.writes == []


@pytest.mark.parametrize("raw", ["[]", "null"])
def test_non_mapping_pinned_metadata_disables_candidate(monkeypatch, tmp_path, raw):
    car = Car()
    metadata = tmp_path / "metadata.json"
    metadata.write_text(raw)
    monkeypatch.setattr(va, "_runner", car)
    monkeypatch.setattr(candidate_translator, "_METADATA", metadata)

    translator = CandidateTranslator("emulator-5554", descriptor())

    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]
    assert translator.discovery["error"] == "pinned property metadata must be a mapping"
    assert car.writes == []


def test_malformed_descriptor_field_disables_instead_of_raising(car):
    candidate = descriptor(metadata_source=None)

    translator = CandidateTranslator("emulator-5554", candidate)

    assert translator.capabilities["candidate"]["enabled"] is False
    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]


@pytest.mark.parametrize("field", ["tool_name", "observation_key"])
def test_unhashable_descriptor_fields_never_become_keys_or_candidate_reads(car, field):
    candidate = replace(descriptor(), **{field: []})

    translator = CandidateTranslator("emulator-5554", candidate)
    state = translator.read_state()

    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]
    assert translator.discovery["error"]
    assert "TEST_FLOAT" not in {tail[3] for tail in car.calls
                                if tail[:3] == ["cmd", "car_service", "get-property-value"]}
    assert "PERF_VEHICLE_SPEED@0" in state


def test_integer_candidate_accepts_matching_int64_live_type(car):
    car.config = ENUM_CONFIG.replace("TEST_MODE", "TEST_COUNT").replace(
        "0x12345675", "0x12345676").replace(
        "INT32(0x400000)", "INT64(0x500000)").replace("i64 max:0", "i64 max:1")
    car.enum = True
    candidate = replace(
        enum_descriptor(), candidate_id="vhal:0x12345676@0x0", tool_name="set_test_count_a0",
        driver_label="Test Count", property_name="TEST_COUNT", property_id="0x12345676",
        value_kind="integer", unit="COUNT", step=1,
        allowed_values=None, observation_key="TEST_COUNT@0",
        metadata_property_id="0x12345676", value_names=None,
    )
    original_call = car.__call__

    def renamed(args, timeout):
        if args[4:7] == ["cmd", "car_service", "get-property-value"] and args[7] == "TEST_COUNT":
            copied = list(args)
            copied[7] = "TEST_MODE"
            return original_call(copied, timeout).replace("TEST_MODE", "TEST_COUNT").replace(
                "0x12345675", "0x12345676").replace(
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


@pytest.mark.parametrize("name", [
    "PERF_VEHICLE_SPEED", "CURRENT_GEAR", "GEAR_SELECTION", "PARKING_BRAKE_ON",
])
@pytest.mark.parametrize("field,value", [
    ("stationary_wrong_id", "0xdeadbeef"),
    ("stationary_wrong_area", "WRONG_AREA"),
])
def test_wrong_stationary_identity_aborts_before_write(car, name, field, value):
    translator = CandidateTranslator("emulator-5554", descriptor())
    getattr(car, field)[name] = value

    result = translator.execute(Command("set_test_float_a0", {"value": 1.5}))

    assert not result.write_attempted
    assert car.writes == []
    assert f"{name}@0" in result.state_before["read_errors"]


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


def test_enum_with_undefined_bounds_is_revalidated_and_still_enforces_allowed_values(car):
    car.enum = True
    car.config = ENUM_CONFIG.replace("i min:0, i max:1", "i min:0, i max:0")
    candidate = replace(enum_descriptor(), minimum=None, maximum=None)
    translator = CandidateTranslator("emulator-5554", candidate)

    assert translator.discovery["validated"] is True, translator.discovery
    assert translator.descriptor == candidate
    schema = next(tool for tool in translator.tools if tool["name"] == candidate.tool_name)
    assert schema["parameters"]["properties"]["value"] == {"type": "integer", "enum": [0, 1]}
    assert translator.execute(Command(candidate.tool_name, {"value": 2})).accepted is False
    assert car.writes == []
    result = translator.execute(Command(candidate.tool_name, {"value": 1}))
    assert result.verification == "confirmed" and car.writes


@pytest.mark.parametrize("live_max,candidate_bounds", [
    (1, (None, None)),    # live bounds became defined
    (0, (0, 1)),          # live bounds became undefined
    (0, (0, 0)),
])
def test_live_change_between_undefined_and_defined_bounds_disables_candidate(car, live_max, candidate_bounds):
    car.enum = True
    car.config = ENUM_CONFIG.replace("i min:0, i max:1", f"i min:0, i max:{live_max}")
    candidate = replace(enum_descriptor(), minimum=candidate_bounds[0], maximum=candidate_bounds[1])
    translator = CandidateTranslator("emulator-5554", candidate)
    assert translator.discovery["validated"] is False
    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]


@pytest.mark.parametrize("changes", [
    {"value_names": None}, {"value_names": ("MODE_OFF",)}, {"value_names": ("MODE_OFF", "MODE_OFF")},
    {"value_names": ("MODE_OFF", "")}, {"value_names": ["MODE_OFF", "MODE_ON"]},
    {"minimum": None}, {"maximum": None}, {"minimum": 0, "maximum": 0},
])
def test_enum_descriptor_shape_requires_names_and_consistent_bounds(car, changes):
    car.enum = True
    translator = CandidateTranslator("emulator-5554", replace(enum_descriptor(), **changes))
    assert translator.discovery["validated"] is False
    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]


def test_non_enum_descriptor_must_not_carry_value_names(car):
    translator = CandidateTranslator("emulator-5554", descriptor(value_names=("A", "B")))
    assert translator.discovery["validated"] is False


@pytest.mark.parametrize("dump,validated", [
    ("[0, 1]", True), ("null", True), ("[0]", False), ("[1, 5]", False), ("[]", False), (None, False),
])
def test_enum_revalidation_uses_the_live_supported_set(car, dump, validated):
    car.enum = True
    car.config = ENUM_CONFIG
    car.dump = enum_dump(dump) if dump else "no config here\n"
    translator = CandidateTranslator("emulator-5554", enum_descriptor())
    assert translator.discovery["validated"] is validated, translator.discovery


def test_non_enum_revalidation_never_reads_the_car_service_dump(car):
    CandidateTranslator("emulator-5554", descriptor())
    assert ["dumpsys", "car_service"] not in car.calls
