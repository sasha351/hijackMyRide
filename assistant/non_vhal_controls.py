"""Discover and execute the four fixed, reversible non-VHAL adapters."""
from __future__ import annotations

import re

from translator import vehicle_adapter as va

from .controls import ControlDescriptor, InventoryEntry


_SOURCE = "runtime car_service/display discovery"
_BACKENDS = {"media_volume", "media_group_mute", "day_night_mode", "display_state"}
_SETTERS = {
    "media_volume": "set-group-volume",
    "media_group_mute": "set-mute-car-volume-group",
    "day_night_mode": "day-night-mode",
    "display_state": "set-display-state",
}
# Exact read-only commands confirmed from the API 35 help text; anything else is listed as disabled.
_READ_ONLY_COMMANDS = {
    "get-do-activities", "get-carpropertyconfig", "get-property-value",
    "get-initial-user", "get-user-auth-association", "get-current-power-policy",
    "get-rearview-camera-id", "get-camera-id", "check-camera-service-type-enabled",
    "watchdog-io-get-3p-foreground-bytes", "check-lock-is-secure", "list-vhal-props",
    "get-vhal-backend", "get-target-car-version", "get-process-group", "get-display-by-user",
    "get-user-by-display", "get-current-ux-restrictions", "get-current-uxr-mode",
    "get-supported-uxr-modes", "get-uxr-config", "get-input-and-display-info",
}


def _descriptor(backend: str, *, allowed=None, display_id: int = 0) -> ControlDescriptor:
    if backend == "media_volume":
        return ControlDescriptor(
            "media_volume:zone0:group0", "set_media_volume", "Media volume",
            backend, "zone=0/group=0", "ZONE_0_GROUP_0", 0, backend, "percent", "integer",
            "PERCENT", 0, 100, None, allowed, "media_volume_percent", _SOURCE,
            _SETTERS[backend],
        )
    if backend == "media_group_mute":
        return ControlDescriptor(
            "media_group_mute:zone0:group0", "set_media_group_mute", "Media group mute",
            backend, "zone=0/group=0", "ZONE_0_GROUP_0", 0, backend, "muted", "boolean",
            "BOOLEAN", None, None, None, None, "media_group_mute", _SOURCE,
            _SETTERS[backend],
        )
    if backend == "day_night_mode":
        return ControlDescriptor(
            "day_night_mode:global", "set_day_night_mode", "Day/night override",
            backend, "global", "GLOBAL", 0, backend, "mode", "enum", "MODE",
            0, 2, None, (0, 1, 2), "day_night_mode", _SOURCE, _SETTERS[backend],
            ("SENSOR", "DAY", "NIGHT"),
        )
    if backend == "display_state":
        return ControlDescriptor(
            f"display_state:display{display_id}", f"set_display_state_d{display_id}",
            f"Display {display_id} state", backend, f"display={display_id}",
            f"DISPLAY_{display_id}", display_id, backend, "enabled", "boolean", "BOOLEAN",
            None, None, None, None, f"display_state_{display_id}", _SOURCE, _SETTERS[backend],
        )
    raise ValueError("unsupported non-VHAL backend")


def validate_non_vhal_descriptor(descriptor: ControlDescriptor) -> None:
    if (not isinstance(descriptor, ControlDescriptor) or
            not isinstance(descriptor.backend, str) or descriptor.backend not in _BACKENDS):
        raise ValueError("candidate backend is not supported")
    strings = (
        descriptor.candidate_id, descriptor.tool_name, descriptor.driver_label,
        descriptor.property_name, descriptor.property_id, descriptor.area_name,
        descriptor.argument, descriptor.value_kind, descriptor.unit,
        descriptor.observation_key, descriptor.metadata_source, descriptor.metadata_property_id,
    )
    if (not all(isinstance(value, str) and value.strip() for value in strings) or
            not isinstance(descriptor.area_id, int) or isinstance(descriptor.area_id, bool) or
            descriptor.area_id < 0):
        raise ValueError("candidate descriptor is missing or malformed")
    allowed = descriptor.allowed_values if descriptor.backend == "media_volume" else None
    expected = _descriptor(descriptor.backend, allowed=allowed, display_id=descriptor.area_id)
    if descriptor != expected:
        raise ValueError("stale descriptor identity or semantics")
    if descriptor.backend == "media_volume" and (
            not isinstance(allowed, tuple) or len(allowed) < 2 or allowed[0] != 0 or allowed[-1] != 100 or
            any(not isinstance(value, int) or isinstance(value, bool) for value in allowed) or
            tuple(sorted(set(allowed))) != allowed):
        raise ValueError("stale descriptor identity or semantics")


def _entry(descriptor: ControlDescriptor) -> InventoryEntry:
    return InventoryEntry(
        descriptor.property_name, descriptor.property_id, descriptor.area_name,
        descriptor.area_id, descriptor.observation_key, True, descriptor, None,
    )


def _disabled(backend: str, reason: str, *, command: str | None = None) -> InventoryEntry:
    return InventoryEntry(backend, command or _SETTERS[backend], "UNKNOWN", -1,
                          backend, False, None, reason)


def _has_help(help_text: str, signature: str) -> bool:
    return re.search(rf"(?m)^\s*{re.escape(signature)}\s*$", help_text) is not None


def _unsupported_help_entries(help_text: str) -> list[InventoryEntry]:
    # Headers sit directly after a tab (line-initial, or glued to the previous line); descriptions
    # are tab + spaces. The one misindented real header is tab + two spaces + name + " [".
    commands = [c for c in re.findall(r"\t(\S+)", help_text) if not c.startswith("-")]
    commands += re.findall(r"(?m)^\t  ([a-z][a-z0-9]*(?:-[a-z0-9]+)+) \[", help_text)
    skip = set(_SETTERS.values()) | _READ_ONLY_COMMANDS
    return [
        InventoryEntry(command, command, "UNKNOWN", -1, command, False, None,
                       "no explicit reversible adapter")
        for command in dict.fromkeys(commands) if command not in skip
    ]


def discover_non_vhal(serial: str) -> tuple[list[InventoryEntry], dict[str, str]]:
    """Discover only the four explicit adapters; retain unsupported mutations as disabled."""
    if not isinstance(serial, str) or not re.fullmatch(r"emulator-\d+", serial):
        raise ValueError("ADB requires an explicit emulator serial, e.g. --serial emulator-5554")
    raw = {}
    try:
        raw["features"] = va.adb_shell(["pm", "list", "features"], serial)
        if "feature:android.hardware.type.automotive" not in raw["features"].splitlines():
            raise va.AdapterError("selected emulator is not Automotive")
    except va.AdapterError as exc:
        reason = str(exc)
        return [_disabled(backend, reason) for backend in sorted(_BACKENDS)], raw

    errors = {}
    for key, args, timeout in (
        ("help", ["cmd", "car_service", "-h"], va.ADB_TIMEOUT_S),
        ("car_service_dump", ["dumpsys", "car_service"], 30),
        ("display_dump", ["dumpsys", "display"], 30),
    ):
        try:
            raw[key] = va.adb_shell(args, serial, timeout=timeout)
        except va.AdapterError as exc:
            errors[key] = str(exc)

    entries = []
    help_text = raw.get("help", "")
    car_dump = raw.get("car_service_dump", "")

    try:
        if "help" in errors:
            raise va.AdapterError(errors["help"])
        if not _has_help(help_text, "set-group-volume [zoneId] [groupId] [volume]"):
            raise va.AdapterError("percentage volume command not supported")
        if "car_service_dump" in errors:
            raise va.AdapterError(errors["car_service_dump"])
        va.parse_audio_config(car_dump, help_text)
        volume = va.parse_volume_percent(car_dump)
        entries.append(_entry(_descriptor("media_volume", allowed=volume["allowed"])))
    except va.AdapterError as exc:
        entries.append(_disabled("media_volume", str(exc)))

    try:
        if "help" in errors:
            raise va.AdapterError(errors["help"])
        if not _has_help(help_text, "set-mute-car-volume-group [zoneId] [groupId] [mute\\unmute]"):
            raise va.AdapterError("media group mute command not supported")
        if "car_service_dump" in errors:
            raise va.AdapterError(errors["car_service_dump"])
        va.parse_media_group_mute(car_dump)
        entries.append(_entry(_descriptor("media_group_mute")))
    except va.AdapterError as exc:
        entries.append(_disabled("media_group_mute", str(exc)))

    try:
        if "help" in errors:
            raise va.AdapterError(errors["help"])
        if not _has_help(help_text, "day-night-mode [day|night|sensor]"):
            raise va.AdapterError("day/night command not supported")
        if "car_service_dump" in errors:
            raise va.AdapterError(errors["car_service_dump"])
        va.parse_day_night_mode(car_dump)
        entries.append(_entry(_descriptor("day_night_mode")))
    except va.AdapterError as exc:
        entries.append(_disabled("day_night_mode", str(exc)))

    try:
        if "help" in errors:
            raise va.AdapterError(errors["help"])
        if not _has_help(help_text, "set-display-state [displayId] [true|false]"):
            raise va.AdapterError("display state command not supported")
        if "display_dump" in errors:
            raise va.AdapterError(errors["display_dump"])
        states = va.parse_display_states(raw["display_dump"])
        groups = va.parse_display_groups(raw["display_dump"])
        unknown_group = next((display_id for display_id, group in groups.items() if group is None), None)
        for display_id in states:
            group = groups[display_id]
            others = sorted(d for d, g in groups.items() if g == group and d != display_id)
            reason = (f"cannot verify power group isolation: display {unknown_group} has no valid power group id"
                      if unknown_group is not None else
                      f"display shares power group {group} with display(s) "
                      f"{', '.join(map(str, others))}; individual state is not reversible"
                      if others else None)
            if reason is None:
                entries.append(_entry(_descriptor("display_state", display_id=display_id)))
            else:
                entries.append(InventoryEntry(
                    "display_state", _SETTERS["display_state"], f"DISPLAY_{display_id}", display_id,
                    f"display_state_{display_id}", False, None, reason))
    except va.AdapterError as exc:
        entries.append(_disabled("display_state", str(exc)))

    entries.extend(_unsupported_help_entries(help_text))
    return entries, raw


def revalidate_non_vhal_descriptor(serial: str, descriptor: ControlDescriptor) -> ControlDescriptor:
    validate_non_vhal_descriptor(descriptor)
    entries, _ = discover_non_vhal(serial)
    matches = [entry for entry in entries
               if entry.property_name == descriptor.backend and
               (descriptor.backend != "display_state" or entry.area_id in {-1, descriptor.area_id})]
    if len(matches) != 1:
        raise va.AdapterError("fixed non-VHAL target is missing or ambiguous")
    [entry] = matches
    if not entry.enabled:
        raise va.AdapterError(entry.reason)
    if entry.descriptor != descriptor:
        raise va.AdapterError("descriptor does not match live non-VHAL discovery")
    return entry.descriptor


def read_non_vhal(serial: str, descriptor: ControlDescriptor):
    validate_non_vhal_descriptor(descriptor)
    if descriptor.backend == "media_volume":
        volume = va.parse_volume_percent(va.adb_shell(["dumpsys", "car_service"], serial, timeout=30))
        if volume["allowed"] != descriptor.allowed_values:
            raise va.AdapterError("media gain capabilities changed; reconnect")
        return volume["current"]
    if descriptor.backend == "media_group_mute":
        return va.parse_media_group_mute(va.adb_shell(["dumpsys", "car_service"], serial, timeout=30))
    if descriptor.backend == "day_night_mode":
        return va.parse_day_night_mode(va.adb_shell(["dumpsys", "car_service"], serial, timeout=30))
    states = va.parse_display_states(va.adb_shell(["dumpsys", "display"], serial, timeout=30))
    if descriptor.area_id not in states:
        raise va.AdapterError("fixed display state is missing")
    return states[descriptor.area_id]


def write_non_vhal(serial: str, descriptor: ControlDescriptor, value) -> str:
    validate_non_vhal_descriptor(descriptor)
    if descriptor.backend == "media_volume":
        return va.set_volume_percent(value, zone=0, group=0, serial=serial)
    if descriptor.backend == "media_group_mute":
        return va.set_media_group_mute(value, zone=0, group=0, serial=serial)
    if descriptor.backend == "day_night_mode":
        return va.set_day_night_mode(value, serial=serial)
    return va.set_display_state(descriptor.area_id, value, serial=serial)
