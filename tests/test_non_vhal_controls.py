import re
from dataclasses import replace
from pathlib import Path

import pytest

from assistant.contract import Command
from assistant.controls import ControlDescriptor
from translator import vehicle_adapter as va


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/capabilities/non_vhal_excerpt.txt"


def sections():
    text = FIXTURE.read_text()
    help_text, rest = text.split("=== CAR_SERVICE_DUMP ===\n", 1)
    car_dump, display_dump = rest.split("=== DISPLAY_DUMP ===\n", 1)
    return help_text.split("=== CAR_SERVICE_HELP ===\n", 1)[1], car_dump, display_dump


class Car:
    def __init__(self):
        self.help, self.car_dump, self.display_dump = sections()
        # The captured displays share group 0; give each its own so the write path is covered.
        self.display_dump = (self.display_dump.replace("displayId 2, displayGroupId 0", "displayId 2, displayGroupId 1")
                             .replace("displayId 3, displayGroupId 0", "displayId 3, displayGroupId 2"))
        self.gain, self.muted, self.day_mode, self.display_on = 32, False, 0, True
        self.writes = []
        self.lose_response = False

    @staticmethod
    def stationary(name):
        ids = {
            "PERF_VEHICLE_SPEED": "0x11600207",
            "CURRENT_GEAR": "0x11400401",
            "GEAR_SELECTION": "0x11400400",
            "PARKING_BRAKE_ON": "0x11200402",
        }
        values = {"PERF_VEHICLE_SPEED": "0", "CURRENT_GEAR": "GEAR_PARK(0x4)",
                  "GEAR_SELECTION": "GEAR_PARK(0x4)", "PARKING_BRAKE_ON": "TRUE"}
        return (f"HalPropValue{{Property ID: {name}({ids[name]}), Area ID: GLOBAL(0x0), "
                f"ElapsedRealtimeNanos: 1, Status: AVAILABLE(0x0), Value: {values[name]}}}")

    def current_car_dump(self):
        forced = {0: "false, timestamp of dayNight sensor is: 4984279710", 1: "day", 2: "night"}[self.day_mode]
        return (self.car_dump.replace("0 38 32 32", f"0 38 32 {self.gain}")
                .replace("Is Muted(false)", f"Is Muted({str(self.muted).lower()})")
                .replace("Forced Mode? false, timestamp of dayNight sensor is: 4984279710",
                         f"Forced Mode? {forced}"))

    def __call__(self, args, timeout):
        tail = args[4:]
        if tail == ["pm", "list", "features"]:
            return "feature:android.hardware.type.automotive"
        if tail == ["cmd", "car_service", "-h"]:
            return self.help
        if tail == ["dumpsys", "car_service"]:
            return self.current_car_dump()
        if tail == ["dumpsys", "display"]:
            state = "ON" if self.display_on else "OFF"
            return self.display_dump.replace("state ON", f"state {state}", 1)  # display 0 only
        if tail[:3] == ["cmd", "car_service", "get-property-value"]:
            return self.stationary(tail[3])
        self.writes.append(tail)
        if tail[:3] == ["cmd", "car_service", "set-group-volume"]:
            self.gain = va.percent_to_gain(int(tail[5]), {"min": 0, "max": 38})
        elif tail[:3] == ["cmd", "car_service", "set-mute-car-volume-group"]:
            self.muted = tail[5] == "mute"
        elif tail[:3] == ["cmd", "car_service", "day-night-mode"]:
            self.day_mode = {"sensor": 0, "day": 1, "night": 2}[tail[3]]
        elif tail[:3] == ["cmd", "car_service", "set-display-state"]:
            self.display_on = tail[4] == "true"
        else:
            raise AssertionError(tail)
        if self.lose_response:
            raise va.AdapterError("write response lost")
        return "set successfully"


@pytest.fixture
def car(monkeypatch):
    fake = Car()
    monkeypatch.setattr(va, "_runner", fake)
    return fake


def inventory_by_backend(entries):
    by_backend = {}
    for entry in entries:  # display 0 is listed first
        if entry.descriptor is not None:
            by_backend.setdefault(entry.descriptor.backend, entry)
    return by_backend


def test_discovers_only_four_fixed_reversible_adapters(car):
    from assistant.non_vhal_controls import discover_non_vhal

    entries, raw = discover_non_vhal("emulator-5554")
    enabled = inventory_by_backend(entries)

    assert set(enabled) == {"media_volume", "media_group_mute", "day_night_mode", "display_state"}
    assert (enabled["media_volume"].descriptor.area_name,
            enabled["media_volume"].descriptor.allowed_values[-1]) == ("ZONE_0_GROUP_0", 100)
    assert enabled["media_group_mute"].descriptor.area_name == "ZONE_0_GROUP_0"
    assert enabled["day_night_mode"].descriptor.allowed_values == (0, 1, 2)
    assert enabled["day_night_mode"].descriptor.value_names == ("SENSOR", "DAY", "NIGHT")
    assert enabled["display_state"].descriptor.area_id == 0
    assert va.parse_volume_percent(raw["car_service_dump"])["current"] == 85
    assert va.parse_media_group_mute(raw["car_service_dump"]) is False
    assert va.parse_day_night_mode(raw["car_service_dump"]) == 0
    assert va.parse_display_states(raw["display_dump"]) == {0: True, 2: True, 3: True}
    unsupported = [entry for entry in entries if entry.property_name == "inject-vhal-event"]
    assert len(unsupported) == 1 and unsupported[0].reason == "no explicit reversible adapter"


@pytest.mark.parametrize(
    "source,old,new,enabled,disabled",
    [
        ("car_dump", "Is Muted(false)", "Is Muted(unknown)", "media_volume", "media_group_mute"),
        ("display_dump", "    mBaseDisplayInfo=", "    missingBaseDisplayInfo=", "day_night_mode", "display_state"),
        ("help", "\tset-display-state [displayId] [true|false]\n", "", "day_night_mode", "display_state"),
    ],
)
def test_missing_signals_disable_only_their_adapter(car, source, old, new, enabled, disabled):
    from assistant.non_vhal_controls import discover_non_vhal

    setattr(car, source, getattr(car, source).replace(old, new))
    entries, _ = discover_non_vhal("emulator-5554")
    by_name = {entry.property_name: entry for entry in entries}

    assert by_name[enabled].enabled
    assert not by_name[disabled].enabled and by_name[disabled].reason


@pytest.mark.parametrize(
    "backend,value,observation,expected_tail",
    [
        ("media_volume", 50, "media_volume_percent", ["cmd", "car_service", "set-group-volume", "0", "0", "50"]),
        ("media_group_mute", True, "media_group_mute", ["cmd", "car_service", "set-mute-car-volume-group", "0", "0", "mute"]),
        ("day_night_mode", 2, "day_night_mode", ["cmd", "car_service", "day-night-mode", "night"]),
        ("display_state", False, "display_state_0", ["cmd", "car_service", "set-display-state", "0", "false"]),
    ],
)
def test_candidate_routes_only_its_fixed_target(car, backend, value, observation, expected_tail):
    from assistant.candidate_translator import CandidateTranslator
    from assistant.non_vhal_controls import discover_non_vhal

    descriptor = inventory_by_backend(discover_non_vhal("emulator-5554")[0])[backend].descriptor
    translator = CandidateTranslator("emulator-5554", descriptor)
    result = translator.execute(Command(descriptor.tool_name, {descriptor.argument: value}))

    assert result.accepted and result.executed and result.verification == "confirmed"
    assert result.state_after[observation] == value
    assert car.writes == [expected_tail]

    rejected = translator.execute(Command(descriptor.tool_name, {
        descriptor.argument: value, "zone": 9, "group": 9, "display": 9, "property": "OTHER"}))
    assert not rejected.write_attempted and car.writes == [expected_tail]


def test_lost_non_vhal_setter_response_still_reads_back(car):
    from assistant.candidate_translator import CandidateTranslator
    from assistant.non_vhal_controls import discover_non_vhal

    descriptor = inventory_by_backend(discover_non_vhal("emulator-5554")[0])["media_group_mute"].descriptor
    translator = CandidateTranslator("emulator-5554", descriptor)
    car.lose_response = True

    result = translator.execute(Command(descriptor.tool_name, {descriptor.argument: True}))

    assert result.write_attempted and not result.executed
    assert result.error == "write response lost"
    assert result.verification == "confirmed"
    assert result.state_after["media_group_mute"] is True


def test_changed_media_gain_range_aborts_before_write(car):
    from assistant.candidate_translator import CandidateTranslator
    from assistant.non_vhal_controls import discover_non_vhal

    descriptor = inventory_by_backend(discover_non_vhal("emulator-5554")[0])["media_volume"].descriptor
    translator = CandidateTranslator("emulator-5554", descriptor)
    car.car_dump = car.car_dump.replace("0 38 32 32", "0 40 32 32")

    result = translator.execute(Command(descriptor.tool_name, {descriptor.argument: 50}))

    assert not result.write_attempted
    assert "media_volume_percent" in result.state_before["read_errors"]
    assert car.writes == []


def test_restoration_still_writes_when_current_readback_is_unavailable(car):
    from assistant.candidate_translator import CandidateTranslator
    from assistant.non_vhal_controls import discover_non_vhal

    descriptor = inventory_by_backend(discover_non_vhal("emulator-5554")[0])["media_group_mute"].descriptor
    translator = CandidateTranslator("emulator-5554", descriptor)
    car.car_dump = car.car_dump.replace("Is Muted(false)", "Is Muted(unknown)")

    normal = translator.execute(Command(descriptor.tool_name, {descriptor.argument: True}))
    restored = translator.execute_restoration(Command(descriptor.tool_name, {descriptor.argument: False}))

    assert not normal.write_attempted
    assert restored.write_attempted
    assert car.writes == [["cmd", "car_service", "set-mute-car-volume-group", "0", "0", "unmute"]]


def test_forged_non_vhal_target_is_disabled(car):
    from assistant.candidate_translator import CandidateTranslator
    from assistant.non_vhal_controls import discover_non_vhal

    descriptor = inventory_by_backend(discover_non_vhal("emulator-5554")[0])["display_state"].descriptor
    forged = replace(descriptor, area_id=1)
    translator = CandidateTranslator("emulator-5554", forged)

    assert [tool["name"] for tool in translator.tools] == ["get_vehicle_state"]
    assert not translator.execute(Command(forged.tool_name, {forged.argument: False})).write_attempted
    assert car.writes == []


def test_unsupported_inventory_entries_cannot_become_candidate_descriptors(car):
    from assistant.non_vhal_controls import discover_non_vhal

    entries, _ = discover_non_vhal("emulator-5554")
    unsupported = [entry for entry in entries if not entry.enabled]

    assert unsupported
    assert all(entry.descriptor is None for entry in unsupported)
    assert all(entry.reason for entry in unsupported)
    assert not any(isinstance(entry.descriptor, ControlDescriptor) for entry in unsupported)


def test_every_help_command_is_inventoried_or_known_read_only(car):
    from assistant.non_vhal_controls import discover_non_vhal

    entries, _ = discover_non_vhal("emulator-5554")
    disabled = {e.property_name for e in entries if not e.enabled}

    assert {"enable-uxr", "silent-mode", "emulate-driving-state", "switch-user", "power-off",
            "inject-vhal-event", "set-property-value"} <= disabled
    assert not disabled & {"get-property-value", "list-vhal-props", "-h", "Inject", "delay_time_seconds"}
    assert all(e.reason == "no explicit reversible adapter" for e in entries
               if not e.enabled and e.property_name in disabled)


FULL_HELP = Path(__file__).resolve().parents[1] / "fixtures/capabilities/api35_car_service_help.txt"
UNSUPPORTED = {
    "add-input-descriptor-association-to-display-unique-id",
    "apply-cts-verifier-power-off-policy", "apply-cts-verifier-power-on-policy",
    "apply-power-policy", "assign-extra-display", "control-component-enabled-state",
    "create-user", "define-power-policy", "define-power-policy-group", "disable-feature",
    "emulate-driving-state", "enable-camera-service-type", "enable-feature", "enable-uxr",
    "garage-mode", "get-initial-user-info", "hibernate", "inject-continuous-events",
    "inject-custom-input", "inject-error-event", "inject-key", "inject-motion",
    "inject-rotary", "inject-vhal-event", "logout-user", "power-off",
    "projection-tethering", "remove-input-descriptor-association", "remove-user",
    "reset-selected-volume-context", "reset-user-in-occupant-zone", "resume",
    "set-audio-mirror", "set-audio-zone-for-uid", "set-camera-id", "set-current-uxr-mode",
    "set-drivingsafety-region", "set-occupant-zone-for-user", "set-power-policy-group",
    "set-process-group", "set-process-profile", "set-property-value",
    "set-rearview-camera-id", "set-start-bg-users-on-garage-mode",
    "set-user-auth-association", "silent-mode", "start-fixed-activity", "stop-fixed-mode",
    "suspend", "switch-user", "telemetry", "test-echo-reverse-bytes",
    "unassign-extra-display", "unset-audio-mirror", "watchdog-control-health-check",
    "watchdog-control-package-killable-state", "watchdog-inject-power-state",
    "watchdog-io-set-3p-foreground-bytes", "watchdog-resource-overuse-kill",
}


def test_full_api35_help_inventory_is_exact():
    from assistant.non_vhal_controls import _unsupported_help_entries

    entries = _unsupported_help_entries(FULL_HELP.read_text())

    assert {e.property_name for e in entries} == UNSUPPORTED
    assert len(entries) == len(UNSUPPORTED) and not any(e.enabled for e in entries)


def test_unknown_headers_are_included_and_prose_is_not():
    from assistant.non_vhal_controls import _unsupported_help_entries

    text = ("Car service commands:\n\t-h\n\t  Print.\n\treboot\n\t  Reboots.\n\tfoo x\n\tFoo-bar\n"
            "\tfoo_bar\n\tgo [a|b]\n\t  re-enable the thing\n\t  read-only mode\n"
            "\t  odd-header [x]\n\tget-uxr-config\n")
    names = [e.property_name for e in _unsupported_help_entries(text)]

    assert names == ["reboot", "foo", "Foo-bar", "foo_bar", "go", "odd-header"]


def test_display_size_must_match_parsed_displays():
    text = sections()[2].replace("Logical Displays: size=3", "Logical Displays: size=4")
    with pytest.raises(va.AdapterError):
        va.parse_display_states(text)


def test_visible_day_with_forced_night_is_night():
    # CarNightService.dump() prints the sensor setting as Mode:; forcing night leaves it at day.
    dump = "  *DAY NIGHT POLICY*\n  Mode:day\n  Forced Mode? night\n"
    assert va.parse_day_night_mode(dump) == 2


def test_displays_sharing_a_power_group_are_disabled(car):
    from assistant.non_vhal_controls import discover_non_vhal, revalidate_non_vhal_descriptor

    entries, _ = discover_non_vhal("emulator-5554")
    descriptor = inventory_by_backend(entries)["display_state"].descriptor
    car.display_dump = sections()[2]  # as captured: displays 0, 2, 3 all in group 0
    entries, _ = discover_non_vhal("emulator-5554")
    shown = {e.area_id: e for e in entries if e.property_name == "display_state"}

    assert set(shown) == {0, 2, 3} and not any(e.enabled for e in shown.values())
    assert shown[2].reason == ("display shares power group 0 with display(s) 0, 3; "
                               "individual state is not reversible")
    with pytest.raises(va.AdapterError, match="shares power group"):
        revalidate_non_vhal_descriptor("emulator-5554", descriptor)


@pytest.mark.parametrize("group_field", [
    "noGroup 2",
    "displayGroupId 2, displayGroupId 0",
    "displayGroupId 2, displayGroupId invalid",
    "displayGroupId 02",
    "displayGroupId 2.5",
    "displayGroupId 2147483648",
])
def test_invalid_display_group_disables_all_displays(car, group_field):
    from assistant.non_vhal_controls import discover_non_vhal

    car.display_dump = car.display_dump.replace("displayId 3, displayGroupId 2", f"displayId 3, {group_field}")
    entries, _ = discover_non_vhal("emulator-5554")
    shown = {e.area_id: e for e in entries if e.property_name == "display_state"}

    assert set(shown) == {0, 2, 3}
    assert all(not entry.enabled and "group" in entry.reason for entry in shown.values())
    assert set(inventory_by_backend(entries)) == {"media_volume", "media_group_mute", "day_night_mode"}
