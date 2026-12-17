"""Execute one live-revalidated, fixed VHAL property-area candidate."""
from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Mapping
from pathlib import Path

from translator import vehicle_adapter as va
from translator.capabilities import parse_property_configs, parse_supported_enum_values

from .contract import Command, Result, tool_definitions, validate_command
from .controls import ControlDescriptor, _descriptor_value, build_vhal_inventory, capability_for
from .non_vhal_controls import (read_non_vhal, revalidate_non_vhal_descriptor,
                                validate_non_vhal_descriptor, write_non_vhal)


_METADATA = Path(__file__).resolve().parents[1] / "fixtures/capabilities/android15_property_metadata.json"
_clock, _sleep = time.monotonic, time.sleep  # injectable for tests
_SETTLE_SECONDS = 2.0
_STATIONARY = (
    ("PERF_VEHICLE_SPEED", "0x11600207"),
    ("CURRENT_GEAR", "0x11400401"),
    ("GEAR_SELECTION", "0x11400400"),
    ("PARKING_BRAKE_ON", "0x11200402"),
)


def _tool_name(descriptor: ControlDescriptor) -> str:
    name = f"set_{descriptor.property_name.lower()}_a{descriptor.area_id:x}"
    return name if len(name) <= 64 else f"set_p{descriptor.property_id.removeprefix('0x')}_a{descriptor.area_id:x}"


def _validate_descriptor_shape(descriptor: ControlDescriptor) -> None:
    if descriptor.backend != "vhal":
        validate_non_vhal_descriptor(descriptor)
        return
    strings = (
        descriptor.candidate_id, descriptor.tool_name, descriptor.driver_label,
        descriptor.property_name, descriptor.property_id, descriptor.area_name,
        descriptor.backend, descriptor.argument, descriptor.value_kind, descriptor.unit,
        descriptor.observation_key, descriptor.metadata_source, descriptor.metadata_property_id,
    )
    if (not all(isinstance(value, str) and value.strip() for value in strings) or
            not isinstance(descriptor.area_id, int) or isinstance(descriptor.area_id, bool) or
            descriptor.area_id < 0 or not re.fullmatch(r"0x[0-9a-f]+", descriptor.property_id)):
        raise ValueError("candidate descriptor is missing or malformed")
    expected_id = f"vhal:{descriptor.property_id.lower()}@0x{descriptor.area_id:x}"
    expected_key = descriptor.property_id if descriptor.property_name == "VENDOR_PROPERTY" else descriptor.property_name
    if (descriptor.candidate_id != expected_id or descriptor.tool_name != _tool_name(descriptor) or
            descriptor.argument != "value" or descriptor.observation_key != f"{expected_key}@{descriptor.area_id}" or
            descriptor.metadata_property_id != descriptor.property_id):
        raise ValueError("stale descriptor identity or semantics")
    bounded = (isinstance(descriptor.minimum, (int, float)) and
               not isinstance(descriptor.minimum, bool) and math.isfinite(descriptor.minimum) and
               isinstance(descriptor.maximum, (int, float)) and
               not isinstance(descriptor.maximum, bool) and math.isfinite(descriptor.maximum) and
               descriptor.minimum <= descriptor.maximum)
    if descriptor.value_kind == "boolean":
        valid = (descriptor.minimum is descriptor.maximum is descriptor.step is None and
                 descriptor.allowed_values is None)
    elif descriptor.value_kind == "integer":
        valid = (bounded and isinstance(descriptor.minimum, int) and isinstance(descriptor.maximum, int) and
                 descriptor.step == 1 and
                 descriptor.allowed_values is None)
    elif descriptor.value_kind == "number":
        valid = (bounded and
                 isinstance(descriptor.step, (int, float)) and not isinstance(descriptor.step, bool) and
                 math.isfinite(descriptor.step) and descriptor.step > 0 and descriptor.allowed_values is None)
    elif descriptor.value_kind == "enum":
        values = descriptor.allowed_values
        names = descriptor.value_names
        undefined = descriptor.minimum is None and descriptor.maximum is None
        valid = ((bounded or undefined) and descriptor.step is None and isinstance(values, tuple) and bool(values) and
                 all(isinstance(value, int) and not isinstance(value, bool) for value in values) and
                 len(values) == len(set(values)) and
                 (undefined or all(descriptor.minimum <= value <= descriptor.maximum for value in values)) and
                 isinstance(names, tuple) and len(names) == len(values) and len(set(names)) == len(names) and
                 all(isinstance(name, str) and name.strip() for name in names))
    else:
        valid = False
    if descriptor.value_kind != "enum" and descriptor.value_names is not None:
        valid = False
    if not valid:
        raise ValueError("stale descriptor identity or semantics")


def _fixed_value(observed: va.PropertyValue, descriptor: ControlDescriptor):
    if (observed.name != descriptor.property_name or observed.property_id.lower() != descriptor.property_id or
            observed.area != descriptor.area_name or observed.area_id != descriptor.area_id):
        raise va.AdapterError("read returned a different property or area")
    if observed.status != "AVAILABLE":
        return None
    if observed.unit is not None and observed.unit != descriptor.unit:
        raise va.AdapterError("observation unit contradicts descriptor")
    value = _descriptor_value(observed, descriptor.value_kind)
    try:
        validate_command(Command(descriptor.tool_name, {descriptor.argument: value}),
                         {descriptor.tool_name: capability_for(descriptor)})
    except ValueError as exc:
        raise va.AdapterError(f"observation contradicts descriptor: {exc}") from exc
    return value


def revalidate_vhal_descriptor(serial: str, descriptor: ControlDescriptor) -> ControlDescriptor:
    """Match one descriptor against the selected Automotive emulator before enabling it."""
    if not isinstance(serial, str) or not re.fullmatch(r"emulator-\d+", serial):
        raise ValueError("ADB requires an explicit emulator serial, e.g. --serial emulator-5554")
    if not isinstance(descriptor, ControlDescriptor):
        raise ValueError("candidate descriptor is missing or malformed")
    _validate_descriptor_shape(descriptor)
    features = va.adb_shell(["pm", "list", "features"], serial)
    if "feature:android.hardware.type.automotive" not in features.splitlines():
        raise va.AdapterError("selected emulator is not Automotive")
    raw = va.get_property_config(descriptor.property_name, serial)
    configs, failures = parse_property_configs(raw)
    if failures or len(configs) != 1:
        raise va.AdapterError("named property config is missing or malformed")
    config = configs[0]
    if config.name != descriptor.property_name or config.property_id != descriptor.property_id:
        raise va.AdapterError("live property identity changed")
    areas = [area for area in config.areas
             if area.area_id == descriptor.area_id and area.name == descriptor.area_name]
    if config.access != "READ_WRITE" or len(areas) != 1 or areas[0].access != "READ_WRITE":
        raise va.AdapterError("live property-area access changed")
    expected_types = {"boolean": {"BOOLEAN"}, "integer": {"INT32", "INT64"},
                      "enum": {"INT32", "INT64"}, "number": {"FLOAT"}}
    if config.value_type not in expected_types[descriptor.value_kind]:
        raise va.AdapterError("live property value type changed")
    area = areas[0]
    live_bounds = (area.minimum, area.maximum)
    if descriptor.value_kind == "enum" and live_bounds == (0, 0):
        live_bounds = (None, None)  # HalPropConfig: 0..0 means "not defined"
    if descriptor.value_kind != "boolean" and live_bounds != (descriptor.minimum, descriptor.maximum):
        raise va.AdapterError("live property-area range changed")
    observed = va.get_property(descriptor.property_name, descriptor.area_id, serial)
    try:
        metadata = json.loads(_METADATA.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise va.AdapterError(f"pinned property metadata is unavailable: {exc}") from exc
    if not isinstance(metadata, Mapping):
        raise va.AdapterError("pinned property metadata must be a mapping")
    supported = None
    if descriptor.value_kind == "enum":
        supported, _ = parse_supported_enum_values(va.adb_shell(["dumpsys", "car_service"], serial, timeout=30))
    entries = build_vhal_inventory([config], [observed], metadata, supported)
    matches = [entry for entry in entries if entry.area_id == descriptor.area_id]
    if len(matches) != 1:
        raise va.AdapterError("fixed property-area is missing or ambiguous")
    [entry] = matches
    if not entry.enabled:
        raise va.AdapterError(entry.reason)
    if entry.descriptor != descriptor:
        raise va.AdapterError("descriptor does not match live config and pinned metadata")
    return entry.descriptor


class CandidateTranslator:
    def __init__(self, serial: str, descriptor: ControlDescriptor):
        if not isinstance(serial, str) or not re.fullmatch(r"emulator-\d+", serial):
            raise ValueError("ADB requires an explicit emulator serial, e.g. --serial emulator-5554")
        if not isinstance(descriptor, ControlDescriptor):
            raise ValueError("candidate descriptor is missing or malformed")
        self.serial = serial
        self.descriptor: ControlDescriptor | None = None
        self.write_attempts: list[Command] = []
        self.discovery = {}
        try:
            _validate_descriptor_shape(descriptor)
        except ValueError as exc:
            reason = str(exc)
            self.capabilities = {"candidate": {"enabled": False, "reason": reason}}
            self.discovery.update(validated=False, error=reason)
            self.tools = tool_definitions(self.capabilities)
            return
        self.descriptor = descriptor
        self.discovery["candidate_id"] = descriptor.candidate_id
        try:
            self.descriptor = (revalidate_vhal_descriptor(serial, descriptor)
                               if descriptor.backend == "vhal"
                               else revalidate_non_vhal_descriptor(serial, descriptor))
            capability = capability_for(self.descriptor)
            self.discovery["validated"] = True
        except (va.AdapterError, ValueError) as exc:
            capability = {"enabled": False, "reason": str(exc)}
            self.discovery.update(validated=False, error=str(exc))
        self.capabilities = {descriptor.tool_name: capability}
        self.tools = tool_definitions(self.capabilities)

    def read_state(self) -> dict:
        state: dict = {"unavailable": {}, "read_errors": {}}
        reads = []
        if self.descriptor is not None:
            reads.append((self.descriptor.property_name, self.descriptor.area_id, None))
        reads.extend((name, 0, property_id) for name, property_id in _STATIONARY)
        seen = set()
        for name, area, stationary_id in reads:
            fixed = stationary_id is None
            key = self.descriptor.observation_key if fixed else f"{name}@{area}"
            if key in seen:
                continue
            seen.add(key)
            try:
                if fixed and self.descriptor.backend != "vhal":
                    state[key] = read_non_vhal(self.serial, self.descriptor)
                    continue
                observed = va.get_property(name, area, self.serial)
                if fixed:
                    value = _fixed_value(observed, self.descriptor)
                else:
                    if (observed.name != name or observed.property_id.lower() != stationary_id or
                            observed.area != "GLOBAL" or observed.area_id != area):
                        raise va.AdapterError("read returned a different property or area")
                    value = _descriptor_value(observed, "enum") if name in {
                        "CURRENT_GEAR", "GEAR_SELECTION"} else observed.value
                if observed.status == "AVAILABLE":
                    state[key] = value
                else:
                    state["unavailable"][key] = observed.status
            except (va.AdapterError, ValueError) as exc:
                state["read_errors"][key] = str(exc)
        return state

    def _read_fixed(self):
        if self.descriptor.backend != "vhal":
            return read_non_vhal(self.serial, self.descriptor)
        return _fixed_value(va.get_property(self.descriptor.property_name, self.descriptor.area_id, self.serial),
                            self.descriptor)

    def _matches(self, actual, value) -> bool:
        if self.descriptor.value_kind == "number":
            return (isinstance(actual, (int, float)) and not isinstance(actual, bool) and
                    math.isclose(actual, value, abs_tol=self.descriptor.step * 1e-6, rel_tol=0))
        return type(actual) is type(value) and actual == value

    def _settled(self, value) -> bool:
        """Re-read only the fixed observation for up to 2 s; True only if it actually matches."""
        deadline = _clock() + _SETTLE_SECONDS
        while _clock() < deadline:
            _sleep(0.2)
            try:
                seen = self._read_fixed()
            except (va.AdapterError, ValueError):
                continue
            if seen is not None and self._matches(seen, value):
                return True
        return False

    @staticmethod
    def _stationary(state: dict) -> bool:
        speed = state.get("PERF_VEHICLE_SPEED@0")
        return (isinstance(speed, (int, float)) and not isinstance(speed, bool) and
                math.isfinite(speed) and speed == 0 and
                state.get("CURRENT_GEAR@0") == 4 and state.get("GEAR_SELECTION@0") == 4 and
                state.get("PARKING_BRAKE_ON@0") is True)

    def execute(self, cmd: Command, *, expected_original: bool | int | float | None = None) -> Result:
        return self._execute(cmd, require_stationary=True, expected_original=expected_original)

    def execute_restoration(self, cmd: Command) -> Result:
        """Execute a restoration through the same validation, bypassing only stationary state."""
        return self._execute(cmd, require_stationary=False)

    def _execute(self, cmd: Command, *, require_stationary: bool,
                 expected_original: bool | int | float | None = None) -> Result:
        before = self.read_state()
        try:
            value = validate_command(cmd, self.capabilities)
        except ValueError as exc:
            return Result(False, False, str(exc), before, self.read_state())
        if cmd.name == "get_vehicle_state":
            return Result(True, True, state_before=before, state_after=before)
        if require_stationary and self.descriptor.observation_key not in before:
            return Result(False, False, "candidate observation unavailable", before, before)
        if require_stationary and not self._stationary(before):
            return Result(False, False, "stationary precondition unavailable", before, before)
        if expected_original is not None and not self._matches(before[self.descriptor.observation_key],
                                                               expected_original):
            return Result(False, False, "pre-write observation differs from the captured original", before, before)

        result = Result(True, False, state_before=before, write_attempted=True, verification="unknown")
        self.write_attempts.append(cmd)
        try:
            if self.descriptor.backend == "vhal":
                result.write_response = va.set_property(
                    self.descriptor.property_name, self.descriptor.area_id, value, self.serial)
            else:
                result.write_response = write_non_vhal(self.serial, self.descriptor, value)
            result.executed = True
        except va.AdapterError as exc:
            result.error = str(exc)
        finally:
            result.state_after = self.read_state()

        actual = result.state_after.get(self.descriptor.observation_key)
        if (actual is None or not self._matches(actual, value)) and self._settled(value):
            result.state_after = self.read_state()  # the final full read must itself show the match
            actual = result.state_after.get(self.descriptor.observation_key)
        if actual is not None:
            result.verification = "confirmed" if self._matches(actual, value) else "mismatch"
        return result
