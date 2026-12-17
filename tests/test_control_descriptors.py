import math

import pytest

from assistant.contract import Command, tool_definitions, validate_command
from assistant.controls import build_vhal_inventory as _build, capability_for, choose_distinct_value
from translator.capabilities import AreaConfig, PropertyConfig
from translator.vehicle_adapter import PropertyValue, parse_hal_line


SOURCE = "AOSP Android 15 API 35"


def build_vhal_inventory(configs, values, metadata, supported_enums="all-null"):
    """Default to a live dump that reports `supportedEnumValues: null` for every property-area."""
    configs = list(configs)
    if supported_enums == "all-null":
        supported_enums = {(int(c.property_id, 16), a.area_id): None for c in configs for a in c.areas}
    return _build(configs, values, metadata, supported_enums)


def config(name, property_id, value_type, areas, *, access="READ_WRITE"):
    return PropertyConfig(name, property_id, "GLOBAL", value_type, access, "ON_CHANGE", (), tuple(areas))


def area(name="GLOBAL", area_id=0, *, access="READ_WRITE", minimum=None, maximum=None):
    return AreaConfig(name, area_id, access, minimum, maximum)


def value(name, property_id, current, *, area_name="GLOBAL", area_id=0, unit=None, status="AVAILABLE"):
    return PropertyValue(name, property_id, area_name, area_id, status, current, unit, repr(current))


def metadata(**properties):
    return {"source": SOURCE, "properties": properties}


def entry(entries, name, area_id=0):
    return next(item for item in entries if item.property_name == name and item.area_id == area_id)


def test_builds_only_complete_readable_fixed_descriptors():
    configs = [
        config("TEST_BOOLEAN", "0x12345679", "BOOLEAN", [area()]),
        config("TEST_INT", "0x12345678", "INT32", [area(minimum=-5, maximum=25)]),
        config("NO_FLOAT_STEP", "0x12345670", "FLOAT", [area(minimum=0.0, maximum=2.0)]),
        config("NO_ENUM_CHOICES", "0x12345671", "INT32", [area(minimum=0, maximum=2)]),
        config("WRITE_ONLY", "0x12345672", "BOOLEAN", [area(access="WRITE")], access="WRITE"),
        config("STALE_METADATA", "0x12345673", "BOOLEAN", [area()]),
    ]
    values = {
        item.key(): item
        for item in [
            value("TEST_BOOLEAN", "0x12345679", False),
            value("TEST_INT", "0x12345678", 3, unit="COUNT"),
            value("NO_FLOAT_STEP", "0x12345670", 1.0, unit="RATIO"),
            value("NO_ENUM_CHOICES", "0x12345671", 1, unit="MODE"),
            value("STALE_METADATA", "0x12345673", False),
        ]
    }
    entries = build_vhal_inventory(configs, values, metadata(
        TEST_BOOLEAN={"property_id": "0x12345679", "value_kind": "boolean", "unit": "BOOLEAN"},
        TEST_INT={"property_id": "0x12345678", "value_kind": "integer", "unit": "COUNT"},
        NO_FLOAT_STEP={"property_id": "0x12345670", "value_kind": "number", "unit": "RATIO"},
        NO_ENUM_CHOICES={"property_id": "0x12345671", "value_kind": "enum", "unit": "MODE"},
        WRITE_ONLY={"property_id": "0x12345672", "value_kind": "boolean", "unit": "BOOLEAN"},
        STALE_METADATA={"property_id": "0xdeadbeef", "value_kind": "boolean", "unit": "BOOLEAN"},
    ))

    boolean_entry = entry(entries, "TEST_BOOLEAN")
    bounded_int_entry = entry(entries, "TEST_INT")
    assert choose_distinct_value(boolean_entry.descriptor, False) is True
    assert choose_distinct_value(bounded_int_entry.descriptor, 3) == 4
    assert entry(entries, "NO_FLOAT_STEP").enabled is False
    assert entry(entries, "NO_ENUM_CHOICES").enabled is False
    assert entry(entries, "WRITE_ONLY").enabled is False
    assert entry(entries, "STALE_METADATA").enabled is False


def test_areas_have_distinct_fixed_identity_and_no_target_arguments():
    cfg = config("TEST_INT", "0x12345678", "INT32", [
        area("LEFT", 1, minimum=0, maximum=5),
        area("RIGHT", 4, minimum=0, maximum=5),
    ])
    values = [
        value("TEST_INT", "0x12345678", 2, area_name="LEFT", area_id=1, unit="COUNT"),
        value("TEST_INT", "0x12345678", 3, area_name="RIGHT", area_id=4, unit="COUNT"),
    ]
    entries = build_vhal_inventory([cfg], values, metadata(
        TEST_INT={"property_id": "0x12345678", "value_kind": "integer", "unit": "COUNT"},
    ))
    left, right = (item.descriptor for item in entries)
    assert left.candidate_id != right.candidate_id
    assert (left.tool_name, right.tool_name) == ("set_test_int_a1", "set_test_int_a4")
    for descriptor in (left, right):
        cap = capability_for(descriptor)
        tools = tool_definitions({descriptor.tool_name: cap})
        schema = tools[1]["parameters"]
        assert schema["required"] == [descriptor.argument]
        assert set(schema["properties"]) == {descriptor.argument}
        for extra in ("property", "property_id", "area", "area_id"):
            with pytest.raises(ValueError):
                validate_command(Command(descriptor.tool_name, {descriptor.argument: 2, extra: 1}),
                                 {descriptor.tool_name: cap})


def test_runtime_rejects_every_value_outside_declarative_contract():
    cfg = config("TEST_FLOAT", "0x12345674", "FLOAT", [area(minimum=0.0, maximum=2.0)])
    descriptor = build_vhal_inventory(
        [cfg], [value("TEST_FLOAT", "0x12345674", 1.0, unit="RATIO")],
        metadata(TEST_FLOAT={"property_id": "0x12345674", "value_kind": "number",
                             "unit": "RATIO", "step": 0.5}),
    )[0].descriptor
    cap = capability_for(descriptor)
    capabilities = {descriptor.tool_name: cap}
    for bad in (True, "1", float("nan"), float("inf"), 0.1, -0.5, 2.5):
        with pytest.raises(ValueError):
            validate_command(Command(descriptor.tool_name, {descriptor.argument: bad}), capabilities)
    with pytest.raises(ValueError):
        validate_command(Command(descriptor.tool_name, {descriptor.argument: 1.0, "extra": 1}), capabilities)

    for field, changed in (("property_name", "OTHER"), ("property_id", "0xdeadbeef"), ("area_id", 9)):
        stale = dict(cap)
        stale[field] = changed
        with pytest.raises(ValueError):
            validate_command(Command(descriptor.tool_name, {descriptor.argument: 1.0}),
                             {descriptor.tool_name: stale})


def test_current_value_must_satisfy_descriptor_increment():
    cfg = config("TEST_FLOAT", "0x12345674", "FLOAT", [area(minimum=0.0, maximum=2.0)])
    [item] = build_vhal_inventory(
        [cfg], [value("TEST_FLOAT", "0x12345674", 1.1, unit="RATIO")],
        metadata(TEST_FLOAT={"property_id": "0x12345674", "value_kind": "number",
                             "unit": "RATIO", "step": 0.5}),
    )
    assert item.enabled is False


def test_named_live_enum_uses_its_raw_numeric_code_for_descriptor_validation():
    observed = parse_hal_line(
        "HalPropValue{Property ID: CURRENT_GEAR(0x11400401), Area ID: GLOBAL(0x0), "
        "ElapsedRealtimeNanos: 1, Status: AVAILABLE(0x0), Value: GEAR_PARK(0x4)}"
    )
    assert observed.value == "GEAR_PARK"
    [item] = build_vhal_inventory(
        [config("CURRENT_GEAR", "0x11400401", "INT32", [area(minimum=0, maximum=8)])],
        [observed],
        metadata(CURRENT_GEAR={"property_id": "0x11400401", "value_kind": "enum",
                               "unit": "GEAR", "allowed_values": [0, 4, 8],
                               "value_names": ["A", "B", "C"]}),
    )
    assert item.enabled
    assert choose_distinct_value(item.descriptor, 4) == 0


def test_offset_step_schema_does_not_reject_runtime_valid_value():
    [item] = build_vhal_inventory(
        [config("TEST_OFFSET", "0x12345674", "FLOAT", [area(minimum=0.1, maximum=1.1)])],
        [value("TEST_OFFSET", "0x12345674", 0.6, unit="RATIO")],
        metadata(TEST_OFFSET={"property_id": "0x12345674", "value_kind": "number",
                              "unit": "RATIO", "step": 0.5}),
    )
    descriptor = item.descriptor
    capabilities = {descriptor.tool_name: capability_for(descriptor)}
    prop = tool_definitions(capabilities)[1]["parameters"]["properties"][descriptor.argument]
    assert prop == {"type": "number", "minimum": 0.1, "maximum": 1.1}
    assert validate_command(Command(descriptor.tool_name, {descriptor.argument: 0.6}), capabilities) == 0.6


def test_tool_schema_and_runtime_agree_for_each_scalar_kind():
    configs = [
        config("TEST_BOOLEAN", "0x12345679", "BOOLEAN", [area()]),
        config("TEST_INT", "0x12345678", "INT32", [area(minimum=0, maximum=4)]),
        config("TEST_FLOAT", "0x12345674", "FLOAT", [area(minimum=0.0, maximum=2.0)]),
        config("TEST_ENUM", "0x12345675", "INT32", [area(minimum=0, maximum=2)]),
    ]
    values = [
        value("TEST_BOOLEAN", "0x12345679", False),
        value("TEST_INT", "0x12345678", 2, unit="COUNT"),
        value("TEST_FLOAT", "0x12345674", 1.0, unit="RATIO"),
        value("TEST_ENUM", "0x12345675", 1, unit="MODE"),
    ]
    entries = build_vhal_inventory(configs, values, metadata(
        TEST_BOOLEAN={"property_id": "0x12345679", "value_kind": "boolean", "unit": "BOOLEAN"},
        TEST_INT={"property_id": "0x12345678", "value_kind": "integer", "unit": "COUNT"},
        TEST_FLOAT={"property_id": "0x12345674", "value_kind": "number", "unit": "RATIO", "step": 0.5},
        TEST_ENUM={"property_id": "0x12345675", "value_kind": "enum", "unit": "MODE",
                   "allowed_values": [0, 1, 2], "value_names": ["A", "B", "C"]},
    ))
    capabilities = {item.descriptor.tool_name: capability_for(item.descriptor) for item in entries}
    tools = {tool["name"]: tool for tool in tool_definitions(capabilities)}
    originals = {"TEST_BOOLEAN": False, "TEST_INT": 2, "TEST_FLOAT": 1.0, "TEST_ENUM": 1}
    for item in entries:
        descriptor = item.descriptor
        cap = capabilities[descriptor.tool_name]
        prop = tools[descriptor.tool_name]["parameters"]["properties"][descriptor.argument]
        assert prop["type"] == cap["value_type"]
        if cap["minimum"] is not None:
            assert (prop["minimum"], prop["maximum"]) == (cap["minimum"], cap["maximum"])
        if cap["step"] is not None:
            assert math.isclose(prop["multipleOf"], cap["step"])
        if cap["allowed_values"] is not None:
            assert prop["enum"] == list(cap["allowed_values"])
        target = choose_distinct_value(descriptor, originals[item.property_name])
        assert validate_command(Command(descriptor.tool_name, {descriptor.argument: target}), capabilities) == target
    enum_descriptor = entry(entries, "TEST_ENUM").descriptor
    with pytest.raises(ValueError):
        validate_command(Command(enum_descriptor.tool_name, {enum_descriptor.argument: 9}), capabilities)


def test_rejects_tool_name_collisions_and_overlong_names_use_property_id():
    configs = [
        config("SAME_NAME", "0x12345676", "BOOLEAN", [area()]),
        config("SAME_NAME", "0x12345677", "BOOLEAN", [area()]),
        config("THIS_PROPERTY_NAME_IS_DELIBERATELY_LONGER_THAN_THE_TOOL_NAME_LIMIT_BY_A_LOT",
               "0x12345678", "BOOLEAN", [area(area_id=1)]),
    ]
    values = [
        value("SAME_NAME", "0x12345676", False),
        value("SAME_NAME", "0x12345677", False),
        value("THIS_PROPERTY_NAME_IS_DELIBERATELY_LONGER_THAN_THE_TOOL_NAME_LIMIT_BY_A_LOT",
              "0x12345678", False, area_id=1),
    ]
    properties = {
        "SAME_NAME": {"property_id": "0x12345676", "value_kind": "boolean", "unit": "BOOLEAN"},
        "THIS_PROPERTY_NAME_IS_DELIBERATELY_LONGER_THAN_THE_TOOL_NAME_LIMIT_BY_A_LOT": {
            "property_id": "0x12345678", "value_kind": "boolean", "unit": "BOOLEAN"},
    }
    entries = build_vhal_inventory(configs, values, metadata(**properties))
    assert entry(entries, "SAME_NAME").enabled is False
    long_entry = entry(entries, "THIS_PROPERTY_NAME_IS_DELIBERATELY_LONGER_THAN_THE_TOOL_NAME_LIMIT_BY_A_LOT", 1)
    assert long_entry.descriptor.tool_name == "set_p12345678_a1"


def enum_meta(**extra):
    return {"property_id": "0x12345675", "value_kind": "enum", "unit": "MODE",
            "allowed_values": [0, 1], "value_names": ["OFF", "ON"], **extra}


def test_enum_with_undefined_live_bounds_keeps_allowed_values_and_names():
    cfg = config("TEST_MODE", "0x12345675", "INT32", [area(minimum=0, maximum=0)])
    [item] = build_vhal_inventory([cfg], [value("TEST_MODE", "0x12345675", 0)],
                                  metadata(TEST_MODE=enum_meta()))
    descriptor = item.descriptor
    assert item.enabled, item.reason
    assert (descriptor.minimum, descriptor.maximum, descriptor.step) == (None, None, None)
    assert descriptor.allowed_values == (0, 1) and descriptor.value_names == ("OFF", "ON")
    capability = capability_for(descriptor)
    assert "Values: 0=OFF, 1=ON." in capability["description"]
    [_, tool] = tool_definitions({descriptor.tool_name: capability})
    assert tool["parameters"]["properties"]["value"] == {"type": "integer", "enum": [0, 1]}
    assert validate_command(Command(descriptor.tool_name, {"value": 1}), {descriptor.tool_name: capability}) == 1
    for bad in (2, -1, 0.5, True):
        with pytest.raises(ValueError):
            validate_command(Command(descriptor.tool_name, {"value": bad}), {descriptor.tool_name: capability})
    assert choose_distinct_value(descriptor, 0) == 1


def test_enum_with_defined_live_bounds_still_checks_choices_against_them():
    cfg = config("TEST_MODE", "0x12345675", "INT32", [area(minimum=0, maximum=0 + 1)])
    [item] = build_vhal_inventory([cfg], [value("TEST_MODE", "0x12345675", 0)],
                                  metadata(TEST_MODE=enum_meta(allowed_values=[0, 1, 2],
                                                               value_names=["A", "B", "C"])))
    assert not item.enabled and "contradict live bounds" in item.reason


@pytest.mark.parametrize("kind,value_type,unit,step,current", [
    ("integer", "INT32", "RELATIVE", None, 1), ("integer", "INT64", "RELATIVE", None, 1),
    ("number", "FLOAT", "RATIO", 0.5, 1.0),
])
def test_integer_and_number_with_undefined_bounds_are_disabled_with_a_reason(kind, value_type, unit, step, current):
    cfg = config("TEST_X", "0x12345690", value_type, [area(minimum=0, maximum=0)])
    facts = {"property_id": "0x12345690", "value_kind": kind, "unit": unit}
    if step:
        facts["step"] = step
    [item] = build_vhal_inventory([cfg], [value("TEST_X", "0x12345690", current)], metadata(TEST_X=facts))
    assert not item.enabled and "undefined" in item.reason


@pytest.mark.parametrize("names", [None, [], ["OFF"], ["OFF", ""], ["OFF", "OFF"], ["OFF", 1], "OFF,ON"])
def test_enum_with_fixed_choices_requires_matching_unique_value_names(names):
    facts = enum_meta()
    if names is None:
        del facts["value_names"]
    else:
        facts["value_names"] = names
    cfg = config("TEST_MODE", "0x12345675", "INT32", [area()])
    [item] = build_vhal_inventory([cfg], [value("TEST_MODE", "0x12345675", 0)], metadata(TEST_MODE=facts))
    assert not item.enabled and "value names" in item.reason


def unit_config(array, bounds=(0, 0)):
    return PropertyConfig("TEST_UNITS", "0x12345691", "GLOBAL", "INT32", "READ_WRITE", "ON_CHANGE",
                          tuple(array), (area(minimum=bounds[0], maximum=bounds[1]),))


def unit_meta(**extra):
    return {"property_id": "0x12345691", "value_kind": "enum", "unit": "ENUM", "choices_from": "config_array",
            "allowed_values": [0x30, 0x31], "value_names": ["CELSIUS", "FAHRENHEIT"], **extra}


def test_config_array_choices_come_from_live_array_and_are_named_from_the_enum():
    [item] = build_vhal_inventory([unit_config((0x31, 0x30))],
                                  [value("TEST_UNITS", "0x12345691", 0x30)], metadata(TEST_UNITS=unit_meta()))
    assert item.enabled, item.reason
    assert item.descriptor.allowed_values == (0x31, 0x30)
    assert item.descriptor.value_names == ("FAHRENHEIT", "CELSIUS")


@pytest.mark.parametrize("array", [(), (0x30, 0x30), (0x30, 0x99), (0x30, True)])
def test_bad_config_array_choices_disable_the_entry(array):
    [item] = build_vhal_inventory([unit_config(array)], [value("TEST_UNITS", "0x12345691", 0x30)],
                                  metadata(TEST_UNITS=unit_meta()))
    assert not item.enabled and "config array" in item.reason


def test_config_array_is_ignored_without_the_explicit_marker():
    facts = unit_meta()
    del facts["choices_from"]
    [item] = build_vhal_inventory([unit_config((0x30,))], [value("TEST_UNITS", "0x12345691", 0x30)],
                                  metadata(TEST_UNITS=facts))
    assert item.descriptor.allowed_values == (0x30, 0x31)


def test_config_array_without_a_data_enum_uses_the_number_and_unit_as_names():
    facts = {"property_id": "0x12345691", "value_kind": "enum", "unit": "MILLI_SECS",
             "choices_from": "config_array", "choice_names": "number_and_unit"}
    [item] = build_vhal_inventory([unit_config((1200, 1400))], [value("TEST_UNITS", "0x12345691", 1200)],
                                  metadata(TEST_UNITS=facts))
    assert item.enabled, item.reason
    assert item.descriptor.allowed_values == (1200, 1400)
    assert item.descriptor.value_names == ("1200 MILLI_SECS", "1400 MILLI_SECS")


def test_labels_append_the_humanized_area_except_for_global():
    cfg = config("TEST_INT", "0x12345678", "INT32", [
        area("ROW_1_LEFT", 1, minimum=0, maximum=5), area("ROW_1_RIGHT|ROW_1_LEFT", 5, minimum=0, maximum=5),
    ])
    values = [value("TEST_INT", "0x12345678", 2, area_name="ROW_1_LEFT", area_id=1, unit="COUNT"),
              value("TEST_INT", "0x12345678", 2, area_name="ROW_1_RIGHT|ROW_1_LEFT", area_id=5, unit="COUNT")]
    facts = {"property_id": "0x12345678", "value_kind": "integer", "unit": "COUNT", "driver_label": "Test count"}
    entries = build_vhal_inventory([cfg], values, metadata(TEST_INT=facts))
    assert [e.descriptor.driver_label for e in entries] == [
        "Test count (Row 1 Left)", "Test count (Row 1 Right + Row 1 Left)"]
    [glob] = build_vhal_inventory([config("TEST_INT", "0x12345678", "INT32", [area(minimum=0, maximum=5)])],
                                  [value("TEST_INT", "0x12345678", 2, unit="COUNT")], metadata(TEST_INT=facts))
    assert glob.descriptor.driver_label == "Test count"
    [bare] = build_vhal_inventory([config("TEST_INT", "0x12345678", "INT32", [area(minimum=0, maximum=5)])],
                                  [value("TEST_INT", "0x12345678", 2, unit="COUNT")],
                                  metadata(TEST_INT={k: v for k, v in facts.items() if k != "driver_label"}))
    assert bare.descriptor.driver_label == "Test Int"


def mode_config(**kw):
    return config("TEST_MODE", "0x12345675", "INT32", [area("ROW_1_LEFT", 1, minimum=0, maximum=0)])


def run_mode(supported, current=1, facts=None):
    facts = facts or enum_meta(allowed_values=[1, 2, 3, 4], value_names=["A", "B", "C", "D"])
    return build_vhal_inventory([mode_config()], [value("TEST_MODE", "0x12345675", current, area_name="ROW_1_LEFT",
                                                         area_id=1)], metadata(TEST_MODE=facts), supported)[0]


KEY = (0x12345675, 1)


def test_live_supported_values_narrow_documented_choices_keeping_names_aligned():
    item = run_mode({KEY: (4, 1, 9)})
    assert item.enabled, item.reason
    assert item.descriptor.allowed_values == (1, 4) and item.descriptor.value_names == ("A", "D")
    assert run_mode({KEY: None}).descriptor.allowed_values == (1, 2, 3, 4)


@pytest.mark.parametrize("supported,current,reason", [
    (None, 1, "missing or malformed"), ({}, 1, "missing or malformed"), ({(1, 1): None}, 1, "missing or malformed"),
    ({KEY: [1, 2]}, 1, "missing or malformed"), ({KEY: (1, "2")}, 1, "missing or malformed"),
    ({KEY: ()}, 1, "no permitted value"), ({KEY: (7, 8)}, 1, "no permitted value"),
    ({KEY: (2, 3)}, 1, "outside permitted"),
])
def test_enum_is_disabled_without_a_usable_live_supported_set(supported, current, reason):
    item = run_mode(supported, current)
    assert not item.enabled and reason in item.reason


def test_supported_values_do_not_affect_other_kinds():
    cfg = config("TEST_BOOLEAN", "0x12345679", "BOOLEAN", [area()])
    [item] = _build([cfg], [value("TEST_BOOLEAN", "0x12345679", False)],
                    metadata(TEST_BOOLEAN={"property_id": "0x12345679", "value_kind": "boolean", "unit": "BOOLEAN"}))
    assert item.enabled


def test_metadata_disabled_reason_disables_every_area_with_that_reason():
    cfg = config("TEST_MOVE", "0x12345692", "INT32", [area("A", 1, minimum=-1, maximum=1), area("B", 2, minimum=-1, maximum=1)])
    values = [value("TEST_MOVE", "0x12345692", 0, area_name=n, area_id=i) for n, i in (("A", 1), ("B", 2))]
    facts = {"property_id": "0x12345692", "disabled_reason": "motion command has no verified restoration path"}
    entries = build_vhal_inventory([cfg], values, metadata(TEST_MOVE=facts))
    assert [(e.enabled, e.reason) for e in entries] == [(False, facts["disabled_reason"])] * 2
    facts["property_id"] = "0xdeadbeef"
    assert "does not match" in build_vhal_inventory([cfg], values, metadata(TEST_MOVE=facts))[0].reason


@pytest.mark.parametrize("array,marker", [
    ((1200, 0), "number_and_unit"), ((1200, -5), "number_and_unit"), ((1200, 1400), None),
    ((1200, 1400), "other"),
])
def test_unit_named_config_array_choices_need_the_explicit_marker_and_positive_values(array, marker):
    facts = {"property_id": "0x12345691", "value_kind": "enum", "unit": "MILLI_SECS", "choices_from": "config_array"}
    if marker:
        facts["choice_names"] = marker
    [item] = build_vhal_inventory([unit_config(array)], [value("TEST_UNITS", "0x12345691", array[0])],
                                  metadata(TEST_UNITS=facts))
    assert not item.enabled and "config array" in item.reason


def test_colliding_driver_labels_disable_the_colliding_entries():
    cfgs = [config(n, p, "BOOLEAN", [area()]) for n, p in (("TEST_A", "0x12345693"), ("TEST_B", "0x12345694"),
                                                           ("TEST_C", "0x12345695"))]
    facts = lambda p, label: {"property_id": p, "value_kind": "boolean", "unit": "BOOLEAN", "driver_label": label}
    entries = build_vhal_inventory(cfgs, [value(c.name, c.property_id, False) for c in cfgs], metadata(
        TEST_A=facts("0x12345693", "Same"), TEST_B=facts("0x12345694", "Same"), TEST_C=facts("0x12345695", "Other")))
    assert [(e.enabled, e.reason) for e in entries] == [
        (False, "driver label collides"), (False, "driver label collides"), (True, None)]
