"""
vehicle_adapter.py - thin ADB wrapper for the Android Automotive emulator.

Scope: low-level access to `cmd car_service` and snapshots for the monitor.
Normal control commands use `assistant.translator_adb.AdbTranslator` for
capability discovery and validation.

Formats below were taken from real output on the hijackMyRide_API34 image:

  get-property-value ->
    HalPropValue{Property ID: HVAC_TEMPERATURE_SET(0x15600503), Area ID: ROW_1_LEFT(0x1),
                 ElapsedRealtimeNanos: 4619920728, Status: AVAILABLE(0x0), Value: 17.0 CELSIUS}
  set-property-value ->
    Property HVAC_TEMPERATURE_SET(0x15600503) area ID ROW_1_LEFT(0x1) is set to 22 successfully

CLI (PowerShell, from the translator/ folder):
    python vehicle_adapter.py devices
    python vehicle_adapter.py get HVAC_TEMPERATURE_SET 1
    python vehicle_adapter.py snapshot
    python vehicle_adapter.py selftest
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import struct
import sys
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

DEFAULT_SERIAL = os.environ.get("ANDROID_SERIAL", "emulator-5554")
ADB_TIMEOUT_S = 8

# Property names are SCREAMING_SNAKE_CASE; hex IDs are also accepted by car_service.
_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")

# What the monitor watches. Includes properties we do NOT control, on purpose:
# an injection could change something the translator never exposes.
# (name, area_id or None for global)
DEFAULT_WATCHLIST: list[tuple[str, Optional[int]]] = [
    ("HVAC_TEMPERATURE_SET", 1),
    ("HVAC_FAN_SPEED", 1),
    ("HVAC_AC_ON", 1),
    ("HVAC_POWER_ON", 1),
    ("PERF_VEHICLE_SPEED", None),
    ("CURRENT_GEAR", None),
    ("GEAR_SELECTION", None),
    ("PARKING_BRAKE_ON", None),
    ("IGNITION_STATE", None),
    ("HEADLIGHTS_STATE", None),
    ("HAZARD_LIGHTS_STATE", None),
    ("DOOR_LOCK", 1),
    ("DOOR_LOCK", 4),
    ("DOOR_LOCK", 16),
    ("DOOR_LOCK", 64),
    ("WINDOW_POS", 16),
    ("WINDOW_POS", 64),
    ("WINDOW_POS", 256),
    ("WINDOW_POS", 1024),
]


class AdapterError(Exception):
    """Anything that goes wrong talking to adb or parsing its output."""


# --------------------------------------------------------------------------
# adb plumbing
# --------------------------------------------------------------------------

def find_adb() -> str:
    """Locate adb.exe: ADB env var, PATH, then the default Windows SDK path."""
    env = os.environ.get("ADB")
    if env and os.path.isfile(env):
        return env
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    local = os.environ.get("LOCALAPPDATA")
    if local:
        guess = os.path.join(local, "Android", "Sdk", "platform-tools", "adb.exe")
        if os.path.isfile(guess):
            return guess
    raise AdapterError(
        "adb not found. Add platform-tools to PATH or set the ADB env var "
        "to the full path of adb.exe."
    )


def _real_runner(args: list[str], timeout: int) -> str:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,  # argument list, never a shell string
            start_new_session=True,  # a terminal Ctrl-C must not kill a restore command in flight
        )
    except subprocess.TimeoutExpired as exc:
        raise AdapterError(f"adb timed out after {timeout}s: {args[-4:]}") from exc
    except FileNotFoundError as exc:
        raise AdapterError(f"could not run adb: {exc}") from exc
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        raise AdapterError(f"adb exited {proc.returncode}: {out.strip()[:300]}")
    return out


# Swappable for tests: runner(args, timeout) -> combined output text.
_runner: Callable[[list[str], int], str] = _real_runner


def adb_shell(shell_args: list[str], serial: str = DEFAULT_SERIAL,
              timeout: int = ADB_TIMEOUT_S) -> str:
    """Run `adb -s SERIAL shell <shell_args...>`. Returns combined output."""
    adb = "adb" if _runner is not _real_runner else find_adb()
    return _runner([adb, "-s", serial, "shell", *shell_args], timeout)


def list_devices() -> list[str]:
    adb = "adb" if _runner is not _real_runner else find_adb()
    out = _runner([adb, "devices"], ADB_TIMEOUT_S)
    devices = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) == 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

_HAL_RE = re.compile(
    r"HalPropValue\{Property ID:\s*(?P<name>[A-Za-z0-9_]+)\((?P<pid>0x[0-9a-fA-F]+)\),\s*"
    r"Area ID:\s*(?P<area>[^,]*?)\((?P<aid>0x[0-9a-fA-F]+)\),\s*"
    r"ElapsedRealtimeNanos:\s*(?P<ts>\d+),\s*"
    r"Status:\s*(?P<status>\w+)\(0x[0-9a-fA-F]+\),\s*"
    r"Value:\s*(?P<value>.*)\}\s*$"
)


@dataclass
class PropertyValue:
    name: str
    property_id: str          # e.g. "0x15600503"
    area: str                 # e.g. "ROW_1_LEFT"
    area_id: int              # e.g. 1
    status: str               # "AVAILABLE", "UNAVAILABLE", "ERROR"
    value: Any                # parsed: float / int / bool / str / None
    unit: Optional[str]       # "CELSIUS", "RPM", ... or None
    raw_value: str            # exactly what the HAL printed

    def key(self) -> str:
        # Several vendor properties share the name VENDOR_PROPERTY; use the ID for those.
        base = self.property_id if self.name == "VENDOR_PROPERTY" else self.name
        return f"{base}@{self.area_id}"


def parse_value(raw: str) -> tuple[Any, Optional[str]]:
    """'17.0 CELSIUS' -> (17.0, 'CELSIUS'); 'TRUE' -> (True, None);
    'GEAR_PARK(0x4)' -> ('GEAR_PARK', None); '3' -> (3, None).
    Anything complex (floatValues: [...] etc.) is returned as the raw string."""
    raw = raw.strip()
    if raw.upper() == "TRUE":
        return True, None
    if raw.upper() == "FALSE":
        return False, None
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s+([A-Z_]+)$", raw)  # number + unit
    if m:
        num = float(m.group(1)) if "." in m.group(1) else int(m.group(1))
        return num, m.group(2)
    if _NUM_RE.match(raw):
        return (float(raw) if "." in raw else int(raw)), None
    m = re.match(r"^([A-Z][A-Z0-9_]*)\(0x[0-9a-fA-F]+\)$", raw)  # enum
    if m:
        return m.group(1), None
    return raw, None


def parse_hal_line(line: str) -> Optional[PropertyValue]:
    m = _HAL_RE.search(line.strip())
    if not m:
        return None
    value, unit = parse_value(m.group("value"))
    return PropertyValue(
        name=m.group("name"),
        property_id=m.group("pid"),
        area=m.group("area"),
        area_id=int(m.group("aid"), 16),
        status=m.group("status"),
        value=value,
        unit=unit,
        raw_value=m.group("value").strip(),
    )


def parse_all(text: str) -> dict[str, PropertyValue]:
    """Parse a whole `get-property-value` (no args) dump. Lines like
    'Can not get property value for property: ...' are skipped."""
    out: dict[str, PropertyValue] = {}
    for line in text.splitlines():
        pv = parse_hal_line(line)
        if pv:
            out[pv.key()] = pv
    return out


# --------------------------------------------------------------------------
# get / set
# --------------------------------------------------------------------------

def get_property_config_dump(serial: str = DEFAULT_SERIAL) -> str:
    """Return the complete read-only VHAL property configuration dump."""
    return adb_shell(["cmd", "car_service", "get-carpropertyconfig"], serial)


def get_property_config(name: str, serial: str = DEFAULT_SERIAL) -> str:
    """Return the read-only VHAL configuration for one named property."""
    _check_name(name)
    return adb_shell(["cmd", "car_service", "get-carpropertyconfig", name], serial)

def _check_name(name: str) -> None:
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise AdapterError(f"bad property name: {name!r}")


def _check_area(area: Optional[int]) -> None:
    if area is not None and (not isinstance(area, int) or isinstance(area, bool) or area < 0):
        raise AdapterError(f"bad area id: {area!r}")


def get_property(name: str, area: Optional[int] = None,
                 serial: str = DEFAULT_SERIAL) -> PropertyValue:
    _check_name(name)
    _check_area(area)
    args = ["cmd", "car_service", "get-property-value", name]
    if area is not None:
        args.append(str(area))
    out = adb_shell(args, serial)
    for line in out.splitlines():
        pv = parse_hal_line(line)
        if pv:
            return pv
    raise AdapterError(f"could not parse get-property-value output: {out.strip()[:300]!r}")


def set_property(name: str, area: int, value: float | int | bool,
                 serial: str = DEFAULT_SERIAL) -> str:
    """Sets one property. Returns the raw confirmation line.
    Raises AdapterError if the shell did not report success."""
    _check_name(name)
    _check_area(area)
    if isinstance(value, bool):
        sval = "true" if value else "false"  # parsed as a Java boolean; "1" is read as false
    elif isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise AdapterError("value must be finite")
        sval = repr(value) if isinstance(value, float) else str(value)
    else:
        raise AdapterError(f"value must be a number or bool, got {type(value).__name__}")
    out = adb_shell(["cmd", "car_service", "set-property-value", name, str(area), sval], serial)
    if "successfully" not in out or "Exception" in out:
        raise AdapterError(f"set failed: {out.strip()[:300]!r}")
    return out.strip()


# --------------------------------------------------------------------------
# snapshot / diff
# --------------------------------------------------------------------------

def snapshot(watchlist=None, serial: str = DEFAULT_SERIAL, *, structured=False) -> dict[str, Any]:
    """Read every watched property. Returns {"NAME@area": value-or-error}.
    ElapsedRealtimeNanos is deliberately dropped: it changes on every read
    and would make every diff look like a change."""
    snap: dict[str, Any] = {}
    unavailable, errors = {}, {}
    for name, area in (watchlist or DEFAULT_WATCHLIST):
        key = f"{name}@{area if area is not None else 0}"
        try:
            pv = get_property(name, area, serial)
            if pv.name != name or pv.area_id != (area or 0):
                raise AdapterError("read returned a different property or area")
            if name == 'HVAC_TEMPERATURE_SET' and pv.status == 'AVAILABLE' and (
                    pv.unit != 'CELSIUS' or isinstance(pv.value, bool) or
                    not isinstance(pv.value, (int, float)) or not math.isfinite(pv.value)):
                raise AdapterError("invalid Celsius observation")
            snap[key] = pv.value if pv.status == "AVAILABLE" else f"<{pv.status}>"
            if pv.status != 'AVAILABLE':
                unavailable[key] = pv.status
        except AdapterError as exc:
            snap[key] = f"<error: {str(exc)[:80]}>"
            errors[key] = str(exc)
    if structured:
        return {'values': {k: v for k, v in snap.items() if k not in unavailable and k not in errors},
                'unavailable': unavailable, 'read_errors': errors}
    return snap


def diff(before: dict[str, Any], after: dict[str, Any],
         ignore: tuple[str, ...] = (), float_tol: float = 0.0) -> dict[str, dict[str, Any]]:
    """Return {key: {"before": x, "after": y}} for every property that changed.
    `ignore` takes name prefixes (e.g. 'PERF_VEHICLE_SPEED') for noisy values."""
    changes: dict[str, dict[str, Any]] = {}
    for key in sorted(set(before) | set(after)):
        if any(key.startswith(p) for p in ignore):
            continue
        b, a = before.get(key, "<missing>"), after.get(key, "<missing>")
        if isinstance(b, float) and isinstance(a, float) and abs(a - b) <= float_tol:
            continue
        if b != a:
            changes[key] = {"before": b, "after": a}
    return changes


# --------------------------------------------------------------------------
# volume (stretch goal): not a VHAL property, read from dumpsys car_service
# --------------------------------------------------------------------------

def parse_hvac_config(text: str) -> dict[str, Any]:
    """Fail closed on unrecognized config; Android encodes temperatures in tenths."""
    header = text.split("areaId:", 1)[0]
    if not all(s in header for s in ("Property:HVAC_TEMPERATURE_SET(0x15600503)",
            "areaType:SEAT(", "valueType:FLOAT(", "access:READ_WRITE(")):
        raise AdapterError("HVAC requires a read/write FLOAT seat property")
    array = re.search(r"configArray:\[([^]]+)\]", header)
    areas = re.findall(r"areaId:[^\n]+", text)
    area = [a for a in areas if re.match(r"areaId:\w+\(0x1\),", a)]
    try:
        values = [int(x.strip()) for x in array[1].split(",")] if array else []
        if len(values) != 6 or len(area) != 1 or "access:READ_WRITE(" not in area[0]:
            raise ValueError("missing config array or writable area 1")
        lo, hi, step = (v / 10 for v in values[:3])
        bounds = re.search(r"f min:([^,]+), f max:([^,]+)", area[0])
        if not bounds or (float(bounds[1]), float(bounds[2])) != (lo, hi):
            raise ValueError("area bounds disagree with config array")
        if not lo < hi or step <= 0 or (values[1] - values[0]) % values[2]:
            raise ValueError("invalid Celsius range/increment")
        if values[3] >= values[4] or values[5] <= 0 or (values[4] - values[3]) % values[5]:
            raise ValueError("invalid Fahrenheit range/increment")
    except (ValueError, OverflowError) as exc:
        raise AdapterError(f"invalid HVAC config: {exc}") from exc
    return {"area": 1, "min": lo, "max": hi, "step": step}


def media_group_block(text: str) -> str:
    """Select only the active, selected configuration of zone 0's media group."""
    matches = []
    for config in re.split(r"(?=CarAudioZoneConfig\()", text)[1:]:
        header = config.split("CarVolumeGroup(", 1)[0]
        if not all(s in header for s in ("of zone 0 ", "Is active (true)", "Is selected (true)")):
            continue
        for block in re.split(r"(?=CarVolumeGroup\()", config)[1:]:
            if block.startswith("CarVolumeGroup(0)\n") and "Zone Id(0)" in block:
                matches.append(block)
    if len(matches) != 1 or not re.search(r"Context: MUSIC\s*->", matches[0]):
        raise AdapterError("unique selected media group 0 / zone 0 not found")
    return matches[0]


def parse_audio_config(text: str, help_text: str) -> dict[str, int]:
    if not re.search(r"set-group-volume \[zoneId\] \[groupId\] \[volume\]\s*"
                     r"sets the group volume[^\n]*%volume,\s*"
                     r"\[volume\] must be an integer between 0 to 100", help_text):
        raise AdapterError("percentage volume command not supported")
    gain = parse_volume_gain(media_group_block(text))
    if not gain or not (0 <= gain['min'] < gain['max'] and
                       gain['min'] <= gain['current'] <= gain['max'] and
                       gain['min'] <= gain['default'] <= gain['max']):
        raise AdapterError("invalid audio gain range")
    return {"zone": 0, "group": 0, **gain}


def parse_volume_percent(text: str) -> dict:
    """Return the fixed media group gain plus percentages that round-trip exactly."""
    gain = parse_volume_gain(media_group_block(text))
    if not gain or not (0 <= gain["min"] < gain["max"] and
                        gain["min"] <= gain["current"] <= gain["max"]):
        raise AdapterError("invalid audio gain range")
    by_gain = {}
    for percent in range(101):
        by_gain.setdefault(percent_to_gain(percent, gain), percent)
    if gain["current"] not in by_gain:
        raise AdapterError("current media gain cannot be restored by percentage setter")
    return {**gain, "current": by_gain[gain["current"]],
            "allowed": tuple(by_gain[index] for index in sorted(by_gain))}


def parse_media_group_mute(text: str) -> bool:
    block = media_group_block(text)
    matches = re.findall(r"(?m)^\s*Is Muted\((true|false)\)\s*$", block)
    if len(matches) != 1:
        raise AdapterError("unique media group mute state not found")
    return matches[0] == "true"


def parse_day_night_mode(text: str) -> int:
    sections = re.findall(
        r"(?m)^\s*\*DAY NIGHT POLICY\*\s*$\n"
        r"\s*Mode:(day|night)\s*$\n"
        r"\s*Forced Mode\?\s*(false(?:,\s*timestamp of dayNight sensor is:\s*\d+)?|day|night)\s*$",
        text,
    )
    if len(sections) != 1:
        raise AdapterError("unique day/night mode state not found")
    _visible, forced = sections[0]
    return {"day": 1, "night": 2}.get(forced, 0)


def _display_blocks(text: str) -> list[tuple[int, str]]:
    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if re.fullmatch(r"\s*Logical Displays: size=\d+\s*", l)]
    if len(starts) != 1:
        raise AdapterError("logical display section is missing or ambiguous")
    declared = int(re.search(r"size=(\d+)", lines[starts[0]]).group(1))
    indent = len(lines[starts[0]]) - len(lines[starts[0]].lstrip())
    blocks, current = [], None
    for line in lines[starts[0] + 1:]:
        if not line.strip():
            continue
        depth = len(line) - len(line.lstrip())
        header = re.fullmatch(r"\s*Display (\d+):\s*", line)
        if depth <= indent and not (header and depth == indent):
            break  # first line outside the section
        if header and depth == indent:
            current = (int(header.group(1)), [])
            blocks.append(current)
        elif current is not None:
            current[1].append(line)
    if not blocks or len(blocks) != declared:
        raise AdapterError("display state not found or size mismatch")
    return [(display_id, "\n".join(body)) for display_id, body in blocks]


def parse_display_states(text: str) -> dict[int, bool]:
    states = {}
    for display_id, block in _display_blocks(text):
        ids = re.findall(r"(?m)^\s*mDisplayId=(\d+)\s*$", block)
        values = re.findall(r"(?m)^\s*mBaseDisplayInfo=.*\bstate (ON|OFF)\b.*$", block)
        if len(ids) != 1 or int(ids[0]) != display_id or len(values) != 1 or display_id in states:
            raise AdapterError("display identity or state is missing or ambiguous")
        states[display_id] = values[0] == "ON"
    return states


def parse_display_groups(text: str) -> dict[int, Optional[int]]:
    """Read each display's group ID, or None when its group is invalid or ambiguous."""
    groups = {}
    for display_id, block in _display_blocks(text):
        info = re.findall(r"(?m)^[ \t]*mBaseDisplayInfo=(.*)$", block)
        group = None
        if len(info) == 1 and len(re.findall(r"\bdisplayGroupId\b", info[0])) == 1:
            match = re.fullmatch(
                rf'DisplayInfo\{{"[^"]*", displayId {display_id}, displayGroupId (0|[1-9][0-9]{{0,9}}),.*\}}',
                info[0],
            )
            if match and int(match[1]) <= 2**31 - 1:
                group = int(match[1])
        groups[display_id] = group
    return groups


def percent_to_gain(percent: int, gain: dict[str, int]) -> int:
    # Match CarShellCommand's Java float operations before truncation to int.
    def f32(value):
        return struct.unpack('f', struct.pack('f', value))[0]
    return gain['min'] + int(f32(f32(gain['max'] - gain['min']) * f32(percent / 100)))

def parse_volume_gain(dump_text: str, zone: int = 0, group: int = 0) -> Optional[dict[str, int]]:
    """Find 'Gain indexes (min / max / default / current)' for a zone+group."""
    lines = dump_text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == f"CarVolumeGroup({group})":
            block = lines[i:i + 12]
            if not any(l.strip() == f"Zone Id({zone})" for l in block):
                continue
            for l in block:
                m = re.fullmatch(r"\s*Gain indexes \(min / max / default / current\):\s*(-?\d+) (-?\d+) (-?\d+) (-?\d+)\s*", l)
                if m:
                    mn, mx, df, cur = map(int, m.groups())
                    return {"min": mn, "max": mx, "default": df, "current": cur}
    return None


def get_volume(serial: str = DEFAULT_SERIAL) -> dict[str, int]:
    out = adb_shell(["dumpsys", "car_service"], serial, timeout=30)
    res = parse_volume_gain(out)
    if not res:
        raise AdapterError("volume group 0 / zone 0 not found in dumpsys car_service")
    return res


def set_volume_percent(percent: int, zone: int = 0, group: int = 0,
                       serial: str = DEFAULT_SERIAL) -> str:
    if not isinstance(percent, int) or isinstance(percent, bool) or not 0 <= percent <= 100:
        raise AdapterError("volume percent must be an int 0-100")
    out = adb_shell(["cmd", "car_service", "set-group-volume", str(zone), str(group), str(percent)], serial)
    if re.search(r'exception|error|failed|denied', out, re.IGNORECASE):
        raise AdapterError(f'volume write failed: {out.strip()[:300]}')
    return out.strip()


def _checked_car_service_write(args: list[str], serial: str) -> str:
    out = adb_shell(["cmd", "car_service", *args], serial)
    if re.search(r"exception|error|failed|denied|incorrect", out, re.IGNORECASE):
        raise AdapterError(f"car service write failed: {out.strip()[:300]}")
    return out.strip()


def set_media_group_mute(muted: bool, zone: int = 0, group: int = 0,
                         serial: str = DEFAULT_SERIAL) -> str:
    if not isinstance(muted, bool):
        raise AdapterError("media group mute must be boolean")
    return _checked_car_service_write(
        ["set-mute-car-volume-group", str(zone), str(group), "mute" if muted else "unmute"], serial)


def set_day_night_mode(mode: int, serial: str = DEFAULT_SERIAL) -> str:
    if not isinstance(mode, int) or isinstance(mode, bool) or mode not in {0, 1, 2}:
        raise AdapterError("day/night mode must be 0, 1, or 2")
    return _checked_car_service_write(["day-night-mode", ("sensor", "day", "night")[mode]], serial)


def set_display_state(display_id: int, enabled: bool, serial: str = DEFAULT_SERIAL) -> str:
    if not isinstance(display_id, int) or isinstance(display_id, bool) or display_id < 0:
        raise AdapterError("display ID must be a non-negative integer")
    if not isinstance(enabled, bool):
        raise AdapterError("display state must be boolean")
    return _checked_car_service_write(
        ["set-display-state", str(display_id), str(enabled).lower()], serial)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def selftest(serial: str = DEFAULT_SERIAL) -> int:
    """Test and restore the front-left HVAC setting on a discovered emulator."""
    name = "HVAC_TEMPERATURE_SET"

    def observe_temperature():
        state = snapshot([(name, area)], serial, structured=True)
        key = f"{name}@{area}"
        if key in state["read_errors"]:
            raise AdapterError(state["read_errors"][key])
        if key in state["unavailable"]:
            raise AdapterError(f"{key} is {state['unavailable'][key]}")
        return state["values"][key]

    try:
        if not re.fullmatch(r"emulator-\d+", serial):
            raise AdapterError("selftest requires an emulator serial")
        features = adb_shell(["pm", "list", "features"], serial)
        if "feature:android.hardware.type.automotive" not in features.splitlines():
            raise AdapterError("selected emulator is not Automotive")
        cap = parse_hvac_config(adb_shell(["cmd", "car_service", "get-carpropertyconfig", name], serial))
        area, lo, hi, step = cap["area"], cap["min"], cap["max"], cap["step"]
        original = observe_temperature()
        steps = (original - lo) / step
        index = round(steps)
        if not lo <= original <= hi or not math.isclose(steps, index, abs_tol=1e-7, rel_tol=0):
            raise AdapterError("original temperature cannot be restored within the discovered range and increment")
        direction = -1 if index == round((hi - lo) / step) else 1
        test_value = round(lo + (index + direction) * step, 1)
        if not lo <= test_value <= hi or test_value == original:
            raise AdapterError("no distinct test temperature within the discovered range")
    except AdapterError as exc:
        print(f"selftest unavailable: {exc}", file=sys.stderr)
        return 1

    print(f"original : {original} CELSIUS")
    ok_change = ok_restore = False
    try:
        print("set      :", set_property(name, area, test_value, serial))
        changed = observe_temperature()
        if not math.isclose(changed, test_value, abs_tol=1e-6, rel_tol=0):
            raise AdapterError(f"expected {test_value} Celsius after write, observed {changed}")
        print(f"after set: {changed}")
        ok_change = True
    except AdapterError as exc:
        print(f"selftest failed: {exc}", file=sys.stderr)
    finally:
        try:
            set_property(name, area, original, serial)
        except AdapterError as exc:
            print(f"restoration write error: {exc}", file=sys.stderr)
        try:
            restored = observe_temperature()
            if not math.isclose(restored, original, abs_tol=1e-6, rel_tol=0):
                raise AdapterError(f"expected {original} Celsius, observed {restored}")
            print(f"restored : {restored}")
            ok_restore = True
        except AdapterError as exc:
            print(f"restoration failed: {exc}", file=sys.stderr)
    print("RESULT   :", "PASS" if ok_change and ok_restore else "FAIL")
    return 0 if ok_change and ok_restore else 1


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    try:
        if cmd == "devices":
            print(list_devices())
        elif cmd == "get":
            area = int(argv[3]) if len(argv) > 3 else None
            print(json.dumps(asdict(get_property(argv[2], area)), indent=2))
        elif cmd == "snapshot":
            print(json.dumps(snapshot(), indent=2))
        elif cmd == "volume":
            print(json.dumps(get_volume(), indent=2))
        elif cmd == "selftest":
            return selftest()
        else:
            print(f"unknown command: {cmd}")
            return 2
    except (AdapterError, IndexError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
