import pytest
from pathlib import Path

from translator import capabilities, vehicle_adapter
from translator.capabilities import parse_property_configs


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/capabilities/all_configs_excerpt.txt"


def test_parses_complete_dump_and_isolates_bad_block():
    configs, failures = parse_property_configs(FIXTURE.read_text())
    assert [c.name for c in configs] == ["HVAC_TEMPERATURE_SET", "TEST_INT", "TEST_BOOLEAN", "TEST_AFTER_BROKEN"]
    hvac = configs[0]
    assert (hvac.property_id, hvac.area_type, hvac.value_type, hvac.access, hvac.change_mode) == (
        "0x15600503", "SEAT", "FLOAT", "READ_WRITE", "ON_CHANGE"
    )
    assert hvac.config_array == (160, 280, 5, 608, 824, 9)
    assert [(a.name, a.area_id, a.access, a.minimum, a.maximum) for a in hvac.areas] == [
        ("ROW_1_LEFT", 1, "READ_WRITE", 16.0, 28.0),
        ("ROW_1_RIGHT", 4, "READ_WRITE", 16.0, 28.0),
        ("ROW_2_LEFT", 16, "READ_WRITE", 16.0, 28.0),
        ("ROW_2_RIGHT", 64, "READ_WRITE", 16.0, 28.0),
        ("ROW_2_CENTER", 32, "READ_WRITE", 16.0, 28.0),
    ]
    assert configs[1].config_array == (7, 8, 9)
    assert configs[1].areas[0].area_id == 0
    assert (configs[1].areas[0].minimum, configs[1].areas[0].maximum) == (-5, 25)
    assert configs[2].value_type == "BOOLEAN"
    assert configs[2].access == "READ_WRITE"
    assert configs[2].areas[0].access == "READ_WRITE"
    assert len(failures) == 1 and failures[0].identity == "BROKEN_BLOCK"


def test_bad_types_and_nonfinite_bounds_fail_individually():
    source = FIXTURE.read_text()
    source = source.replace("valueType:INT32(0x400000)", "valueType:ODD(0x400000)", 1)
    configs, failures = parse_property_configs(source)
    assert "TEST_INT" not in [c.name for c in configs]
    assert any("TEST_INT" in f.identity for f in failures)

    source = FIXTURE.read_text().replace("f min:16.000000", "f min:nan", 1)
    configs, failures = parse_property_configs(source)
    assert "HVAC_TEMPERATURE_SET" not in [c.name for c in configs]
    assert any("HVAC_TEMPERATURE_SET" in f.identity for f in failures)

    source = FIXTURE.read_text().replace("configArray:[7, 8, 9]", "configArray:[7,, 9]")
    configs, failures = parse_property_configs(source)
    assert "TEST_INT" not in [c.name for c in configs]
    assert any("TEST_INT" in f.identity for f in failures)


def test_truncated_header_fails_without_losing_neighbor():
    configs, failures = parse_property_configs("Property:TRUNCATED(\n" + FIXTURE.read_text())
    assert "TRUNCATED" not in [c.name for c in configs]
    assert "HVAC_TEMPERATURE_SET" in [c.name for c in configs]
    assert any(f.identity == "TRUNCATED" for f in failures)


def test_zero_area_block_fails_without_losing_neighbors():
    source = FIXTURE.read_text()
    prefix, target = source.split("Property:TEST_AFTER_BROKEN", 1)
    target = target.replace(
        "        areaId:GLOBAL(0x0), access:READ(0x1), f min:0.000000, f max:0.000000, i min:0, i max:0, i64 min:0, i64 max:0\n",
        "",
        1,
    )
    source = prefix + "Property:TEST_AFTER_BROKEN" + target
    configs, failures = parse_property_configs(source)
    assert "TEST_AFTER_BROKEN" not in [c.name for c in configs]
    assert "TEST_INT" in [c.name for c in configs]
    assert any(f.identity == "TEST_AFTER_BROKEN" and "no area configs" in f.reason for f in failures)


def test_enum_names_must_match_numeric_codes_per_block():
    substitutions = [
        ("valueType:INT32(0x400000)", "valueType:INT32(0x600000)"),
        ("access:READ_WRITE(0x3), changeMode:ON_CHANGE", "access:READ_WRITE(0x1), changeMode:ON_CHANGE"),
        ("changeMode:ON_CHANGE(0x1)", "changeMode:ON_CHANGE(0x0)"),
        ("areaId:GLOBAL(0x0), access:READ_WRITE(0x3)", "areaId:GLOBAL(0x0), access:READ_WRITE(0x1)"),
    ]
    for old, new in substitutions:
        source = FIXTURE.read_text()
        prefix, tail = source.split("Property:TEST_INT", 1)
        target, suffix = tail.split("Property:TEST_BOOLEAN", 1)
        configs, failures = parse_property_configs(prefix + "Property:TEST_INT" + target.replace(old, new, 1) + "Property:TEST_BOOLEAN" + suffix)
        assert "TEST_INT" not in [c.name for c in configs]
        assert "HVAC_TEMPERATURE_SET" in [c.name for c in configs]
        assert any("TEST_INT" in f.identity and "contradictory numeric code" in f.reason for f in failures)


def test_duplicate_areas_and_contradictory_access_fail_closed():
    block = FIXTURE.read_text().split("Property:TEST_INT", 1)[1].split("Property:TEST_BOOLEAN", 1)[0]
    duplicate = "Property:TEST_INT" + block + "Property:TEST_INT" + block
    configs, failures = parse_property_configs(duplicate)
    assert not configs
    assert len(failures) == 2
    source = FIXTURE.read_text()
    prefix, tail = source.split("Property:TEST_BOOLEAN", 1)
    block, suffix = tail.split("Property:BROKEN_BLOCK", 1)
    contradictory = prefix + "Property:TEST_BOOLEAN" + block.replace(
        "access:READ_WRITE(0x3), changeMode:STATIC", "access:READ(0x1), changeMode:STATIC", 1
    ) + "Property:BROKEN_BLOCK" + suffix
    configs, failures = parse_property_configs(contradictory)
    assert "TEST_BOOLEAN" not in [c.name for c in configs]
    assert any("grants more access" in f.reason for f in failures)


def test_get_property_configs_uses_one_unfiltered_read_only_command(monkeypatch):
    calls = []
    raw = FIXTURE.read_text()
    monkeypatch.setattr(vehicle_adapter, "adb_shell", lambda args, serial: calls.append((args, serial)) or raw)
    returned, configs, failures = capabilities.get_property_configs("emulator-5554")
    assert returned == raw and configs and failures
    assert calls == [(["cmd", "car_service", "get-carpropertyconfig"], "emulator-5554")]


def _block(area_line, name="TEST_JOINED", pid="0x12345680"):
    return (f"Property:{name}({pid}), group:SYSTEM(0x10000000), areaType:SEAT(0x5000000), "
            "valueType:BOOLEAN(0x200000),\n"
            "    access:READ_WRITE(0x3), changeMode:ON_CHANGE(0x1), configArray:[], "
            "minSampleRateHz:0.000000, maxSampleRateHz:0.000000\n"
            f"        {area_line}, access:READ_WRITE(0x3), f min:0.000000, f max:0.000000, "
            "i min:0, i max:0, i64 min:0, i64 max:0\n")


def test_joined_area_names_are_accepted_with_their_numeric_id():
    configs, failures = parse_property_configs(_block("areaId:ROW_1_RIGHT|ROW_1_LEFT(0x5)"))
    assert failures == []
    assert [(a.name, a.area_id) for a in configs[0].areas] == [("ROW_1_RIGHT|ROW_1_LEFT", 5)]


@pytest.mark.parametrize("area_line", [
    "areaId:UNKNOWN", "areaId:ROW_1_RIGHT|(0x5)", "areaId:|ROW_1_LEFT(0x5)",
    "areaId:ROW_1_RIGHT||ROW_1_LEFT(0x5)", "areaId:row_1(0x5)", "areaId:A B(0x5)",
])
def test_other_area_names_stay_strict_and_do_not_weaken_neighbors(area_line):
    text = _block("areaId:ROW_1_RIGHT|ROW_1_LEFT(0x5)", "GOOD_BEFORE", "0x12345681")
    text += _block(area_line) + _block("areaId:GLOBAL(0x0)", "GOOD_AFTER", "0x12345682")
    configs, failures = parse_property_configs(text)
    assert [c.name for c in configs] == ["GOOD_BEFORE", "GOOD_AFTER"]
    assert [f.identity for f in failures] == ["TEST_JOINED"]


def test_get_property_reports_the_same_joined_name_and_id_as_the_config():
    line = ("HalPropValue{Property ID: TEST_JOINED(0x12345680), Area ID: ROW_1_RIGHT|ROW_1_LEFT(0x5), "
            "ElapsedRealtimeNanos: 1, Status: AVAILABLE(0x0), Value: TRUE}")
    observed = vehicle_adapter.parse_hal_line(line)
    [config], _ = parse_property_configs(_block("areaId:ROW_1_RIGHT|ROW_1_LEFT(0x5)"))
    assert (observed.area, observed.area_id) == (config.areas[0].name, config.areas[0].area_id)


@pytest.mark.parametrize("area_line", [
    "areaId:ROW_1_LEFT|ROW_1_LEFT(0x1)", "areaId:GLOBAL|ROW_1_LEFT(0x1)", "areaId:ROW_1_LEFT|GLOBAL(0x1)",
    "areaId:GLOBAL(0x1)",
])
def test_duplicate_join_parts_and_misused_global_fail_only_their_block(area_line):
    text = _block("areaId:GLOBAL(0x0)", "GOOD_BEFORE", "0x12345681") + _block(area_line)
    configs, failures = parse_property_configs(text)
    assert [c.name for c in configs] == ["GOOD_BEFORE"]
    assert [f.identity for f in failures] == ["TEST_JOINED"]


AREA = ("VehicleAreaConfig{{areaId: {area}, minInt32Value: 0, maxInt32Value: 0, minInt64Value: 0, "
        "maxInt64Value: 0, minFloatValue: 0.0, maxFloatValue: 0.0, supportedEnumValues: {values}, "
        "access: 3, supportVariableUpdateRate: true}}")


def enum_line(prop, *areas):
    body = ", ".join(AREA.format(area=a, values=v) for a, v in areas)
    return (f"VehiclePropConfig{{prop: {prop}, access: 3, changeMode: 1, areaConfigs: [{body}], "
            "configArray: [], configString: , minSampleRate: 0.0, maxSampleRate: 0.0}\n")


def test_supported_enum_parser_returns_values_or_explicit_null_per_area():
    text = "junk header\n  " + enum_line(100, (1, "[1, 3, -4]"), (2, "null")) + enum_line(101, (0, "[]"))
    mapping, failures = capabilities.parse_supported_enum_values(text)
    assert failures == []
    assert mapping == {(100, 1): (1, 3, -4), (100, 2): None, (101, 0): ()}


@pytest.mark.parametrize("line", [
    enum_line(100, (1, "[1, 1]")), enum_line(100, (1, "[1,2]")), enum_line(100, (1, "[a]")),
    enum_line(100, (1, "nul")), enum_line(100, (1, "[1, 2")), enum_line(100, (-1, "null")),
    enum_line(100, (1, "null")).replace("access: 3, supportVariableUpdateRate", "access: x, supportVariableUpdateRate"),
    enum_line(100, (1, "null"))[:-30] + "\n", "VehiclePropConfig{prop: x}\n",
])
def test_malformed_supported_enum_entries_are_failures_not_null(line):
    good = enum_line(7, (0, "null"))
    mapping, failures = capabilities.parse_supported_enum_values(line + good)
    assert (100, 1) not in mapping and mapping[(7, 0)] is None
    assert len(failures) == 1


def test_duplicate_supported_enum_entries_are_failures_not_null():
    text = enum_line(100, (1, "[1]"), (1, "null")) + enum_line(100, (2, "[2]")) + enum_line(100, (2, "[2]"))
    mapping, failures = capabilities.parse_supported_enum_values(text)
    assert mapping == {}
    assert len(failures) >= 2


def test_damaged_supported_enum_line_drops_every_entry_of_its_property():
    damaged = enum_line(100, (1, "[1,2]"))
    text = damaged + enum_line(100, (2, "null")) + enum_line(7, (0, "null"))
    mapping, failures = capabilities.parse_supported_enum_values(text)
    assert mapping == {(7, 0): None}
    assert len(failures) == 1
