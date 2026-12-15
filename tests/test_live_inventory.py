"""Replay sanitized API 35 emulator captures through the real parser, metadata and builders."""
import json
from collections import Counter
from pathlib import Path

import pytest

from assistant import candidate_translator
from assistant.candidate_translator import _validate_descriptor_shape
from assistant.contract import Command, tool_definitions, validate_command
from assistant.controls import _descriptor_value, build_vhal_inventory, capability_for, choose_distinct_value
from translator import vehicle_adapter as va
from translator.capabilities import parse_property_configs

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/capabilities"
SCALARS = {"BOOLEAN", "INT32", "INT64", "FLOAT"}
ENABLED_COUNT = 308
# Config blocks the strict parser may reject: INFO_DRIVER_SEAT prints "areaId:UNKNOWN" without an ID.
ALLOWED_CONFIG_FAILURES = {"INFO_DRIVER_SEAT": "malformed area config: areaId:UNKNOWN"}


@pytest.fixture(scope="module")
def replay():
    configs, failures = parse_property_configs((FIXTURES / "api35_vhal_configs.txt").read_text())
    values = va.parse_all((FIXTURES / "api35_vhal_values.txt").read_text())
    metadata = json.loads(candidate_translator._METADATA.read_text())
    entries = build_vhal_inventory(configs, values, metadata)
    return configs, failures, values, entries


def enabled(entries):
    return [entry for entry in entries if entry.enabled]


def find(entries, name, area_id):
    [match] = [entry for entry in entries if entry.property_name == name and entry.area_id == area_id]
    return match


def test_only_the_documented_config_block_fails_to_parse(replay):
    _, failures, _, _ = replay
    assert {f.identity: f.reason for f in failures}.keys() == ALLOWED_CONFIG_FAILURES.keys()
    for failure in failures:
        assert failure.reason.startswith(ALLOWED_CONFIG_FAILURES[failure.identity])


def test_enabled_descriptors_have_unique_identities_tools_and_labels(replay):
    descriptors = [entry.descriptor for entry in enabled(replay[3])]
    for field in ("candidate_id", "tool_name", "driver_label"):
        counts = Counter(getattr(descriptor, field) for descriptor in descriptors)
        assert [item for item, count in counts.items() if count > 1] == [], field


def test_every_enabled_descriptor_is_valid_end_to_end(replay):
    _, _, values, entries = replay
    for entry in enabled(entries):
        descriptor = entry.descriptor
        _validate_descriptor_shape(descriptor)
        capabilities = {descriptor.tool_name: capability_for(descriptor)}
        tools = {tool["name"] for tool in tool_definitions(capabilities)}
        assert tools == {"get_vehicle_state", descriptor.tool_name}
        current = _descriptor_value(values[descriptor.observation_key], descriptor.value_kind)
        for candidate in (current, choose_distinct_value(descriptor, current)):
            assert validate_command(Command(descriptor.tool_name, {"value": candidate}), capabilities) == candidate
        if descriptor.value_kind == "enum":
            assert f"{current}=" in capabilities[descriptor.tool_name]["description"]


def test_exact_enabled_count_and_every_disabled_writable_scalar_has_a_reason(replay):
    configs, _, _, entries = replay
    assert len(enabled(entries)) == ENABLED_COUNT
    writable = {(c.name, c.property_id, a.area_id) for c in configs
                if c.access == "READ_WRITE" and c.value_type in SCALARS
                for a in c.areas if a.access == "READ_WRITE"}
    by_key = {(e.property_name, e.property_id, e.area_id): e for e in entries}
    assert writable <= by_key.keys()
    for key in writable:
        assert by_key[key].enabled or (by_key[key].reason or "").strip(), key


def test_sample_descriptors(replay):
    entries = replay[3]
    fan = find(entries, "HVAC_FAN_SPEED", 0x1).descriptor
    assert (fan.value_kind, fan.minimum, fan.maximum, fan.step, fan.unit) == ("integer", 1, 7, 1, "RELATIVE")
    assert fan.driver_label.endswith("(Row 1 Left)")
    lock = find(entries, "DOOR_LOCK", 0x1).descriptor
    assert (lock.value_kind, lock.unit, lock.minimum) == ("boolean", "BOOLEAN", None)
    lights = find(entries, "HEADLIGHTS_SWITCH", 0).descriptor
    assert (lights.minimum, lights.maximum, lights.allowed_values) == (None, None, (0, 1, 2, 256))
    assert lights.value_names == ("OFF", "ON", "DAYTIME_RUNNING", "AUTOMATIC")
    assert lights.driver_label == "Headlights Switch (Global)"  # no metadata label: name-based fallback
    defrost = find(entries, "HVAC_MAX_DEFROST_ON", 0x5)
    assert defrost.enabled, defrost.reason
    assert defrost.descriptor.area_name == "ROW_1_RIGHT|ROW_1_LEFT"
    gap = find(entries, "ADAPTIVE_CRUISE_CONTROL_TARGET_TIME_GAP", 0).descriptor
    assert gap.allowed_values == (1200, 1400, 1600, 1800, 2000, 2200)
    assert gap.value_names[0] == "1200 MILLI_SECS" and gap.unit == "MILLI_SECS"
    airbag = find(entries, "SEAT_AIRBAG_ENABLED", 0x4).descriptor
    assert (airbag.value_kind, airbag.area_name) == ("boolean", "ROW_1_RIGHT")
    temp = find(entries, "HVAC_TEMPERATURE_SET", 0x1).descriptor
    assert (temp.minimum, temp.maximum, temp.step) == (16.0, 28.0, 0.5)
