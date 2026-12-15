"""Raw parsing for complete Android Automotive property configuration dumps."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .vehicle_adapter import get_property_config_dump


@dataclass(frozen=True)
class AreaConfig:
    name: str
    area_id: int
    access: str
    minimum: int | float | None
    maximum: int | float | None


@dataclass(frozen=True)
class PropertyConfig:
    name: str
    property_id: str
    area_type: str
    value_type: str
    access: str
    change_mode: str
    config_array: tuple[int, ...]
    areas: tuple[AreaConfig, ...]


@dataclass(frozen=True)
class ConfigFailure:
    identity: str
    reason: str


_HEADER = re.compile(
    r"^Property:(?P<name>[A-Z][A-Z0-9_]*)\((?P<pid>0x[0-9a-fA-F]+)\),"
    r".*?areaType:(?P<area>[A-Z][A-Z0-9_]*)\([^)]*\),"
    r".*?valueType:(?P<type>[A-Z][A-Z0-9_]*)\((?P<type_code>0x[0-9a-fA-F]+)\),\s*$"
)
_ACCESS = re.compile(r"\baccess:(?P<name>READ_WRITE|READ|WRITE)\((?P<code>0x[0-9a-fA-F]+)\)")
_CHANGE = re.compile(r"\bchangeMode:(?P<name>STATIC|ON_CHANGE|CONTINUOUS)\((?P<code>0x[0-9a-fA-F]+)\)")
_AREA = re.compile(r"^\s*areaId:(?P<name>[A-Z][A-Z0-9_]*(?:\|[A-Z][A-Z0-9_]*)*)\((?P<id>0x[0-9a-fA-F]+|\d+)\),(?P<body>.*)$")
_BOUNDS = {
    "FLOAT": ("f", float),
    "INT32": ("i", int),
    "INT64": ("i64", int),
}
_TYPES = frozenset((*_BOUNDS, "BOOLEAN", "STRING", "BYTES", "MIXED", "INT32_VEC", "INT64_VEC", "FLOAT_VEC"))
_TYPE_CODES = {
    "STRING": 0x00100000, "BOOLEAN": 0x00200000, "INT32": 0x00400000,
    "INT32_VEC": 0x00410000, "INT64": 0x00500000, "INT64_VEC": 0x00510000,
    "FLOAT": 0x00600000, "FLOAT_VEC": 0x00610000, "BYTES": 0x00700000,
    "MIXED": 0x00E00000,
}
_ACCESS_CODES = {"READ": 0x1, "WRITE": 0x2, "READ_WRITE": 0x3}
_CHANGE_CODES = {"STATIC": 0x0, "ON_CHANGE": 0x1, "CONTINUOUS": 0x2}
_ACCESS_PERMISSIONS = {"READ": {"read"}, "WRITE": {"write"}, "READ_WRITE": {"read", "write"}}


def _identity(block: str) -> str:
    first = block.splitlines()[0] if block.splitlines() else "<empty>"
    match = re.match(r"Property:([^,(]+)", first.strip())
    return match.group(1) if match else first.strip() or "<empty>"


def _parse_block(block: str) -> PropertyConfig:
    lines = block.splitlines()
    header = _HEADER.fullmatch(lines[0].strip()) if lines else None
    if not header:
        raise ValueError("malformed or truncated property header")
    name, prop_id, area_type, value_type = header.group("name", "pid", "area", "type")
    if value_type not in _TYPES:
        raise ValueError(f"unknown value type {value_type}")
    if int(header.group("type_code"), 16) != _TYPE_CODES[value_type]:
        raise ValueError(f"value type {value_type} has contradictory numeric code")
    if len(lines) < 2:
        raise ValueError("missing property access and change mode")
    access_match, change_match = _ACCESS.search(lines[1]), _CHANGE.search(lines[1])
    if not access_match or not change_match:
        raise ValueError("missing or invalid property access/change mode")
    prop_access = access_match.group("name")
    change_mode = change_match.group("name")
    if int(access_match.group("code"), 16) != _ACCESS_CODES[prop_access]:
        raise ValueError(f"property access {prop_access} has contradictory numeric code")
    if int(change_match.group("code"), 16) != _CHANGE_CODES[change_mode]:
        raise ValueError(f"change mode {change_mode} has contradictory numeric code")
    array_match = re.search(r"\bconfigArray:\[([^]]*)\]", " ".join(lines[:2]))
    if not array_match:
        raise ValueError("missing or malformed configArray")
    array_text = array_match.group(1).strip()
    try:
        values = [] if not array_text else [v.strip() for v in array_text.split(",")]
        if any(not re.fullmatch(r"-?\d+", value) for value in values):
            raise ValueError("empty or non-decimal value")
        array = tuple(int(value, 10) for value in values)
    except ValueError as exc:
        raise ValueError("invalid configArray integer") from exc

    areas: list[AreaConfig] = []
    prefix, converter = _BOUNDS.get(value_type, (None, None))
    for line in lines[2:]:
        if not line.strip():
            continue
        match = _AREA.fullmatch(line)
        if not match:
            raise ValueError(f"malformed area config: {line.strip()[:80]}")
        area_access_match = _ACCESS.search(match.group("body"))
        if not area_access_match:
            raise ValueError("missing or invalid per-area access")
        area_access = area_access_match.group("name")
        if int(area_access_match.group("code"), 16) != _ACCESS_CODES[area_access]:
            raise ValueError(f"per-area access {area_access} has contradictory numeric code")
        if not _ACCESS_PERMISSIONS[area_access] <= _ACCESS_PERMISSIONS[prop_access]:
            raise ValueError("per-area access grants more access than property")
        minimum = maximum = None
        if prefix:
            bound = re.search(rf"\b{prefix} min:([^,]+),\s*{prefix} max:([^,]+)", match.group("body"))
            if not bound:
                raise ValueError(f"missing {prefix} scalar bounds")
            try:
                minimum, maximum = (converter(v.strip()) for v in bound.groups())
            except ValueError as exc:
                raise ValueError(f"invalid {prefix} scalar bounds") from exc
            if isinstance(minimum, float) and (not math.isfinite(minimum) or not math.isfinite(maximum)):
                raise ValueError("non-finite scalar bound")
        area_id_text = match.group("id")
        area_id = int(area_id_text, 16) if area_id_text.startswith("0x") else int(area_id_text)
        parts = match.group("name").split("|")
        if len(set(parts)) != len(parts) or ("GLOBAL" in parts and (len(parts) > 1 or area_id != 0)):
            raise ValueError("malformed area name: duplicate parts or misused GLOBAL")
        areas.append(AreaConfig(match.group("name"), area_id, area_access, minimum, maximum))
    if len({a.area_id for a in areas}) != len(areas):
        raise ValueError("duplicate property-area identity within block")
    if not areas:
        raise ValueError("property has no area configs")
    return PropertyConfig(name, prop_id.lower(), area_type, value_type, prop_access, change_mode, array, tuple(areas))


def parse_property_configs(text: str) -> tuple[list[PropertyConfig], list[ConfigFailure]]:
    """Parse each Property block independently; return valid entries and failures."""
    starts = [m.start() for m in re.finditer(r"(?m)^Property:", text)]
    if not starts:
        return [], [ConfigFailure("<dump>", "no Property blocks found")]
    blocks = [text[start:starts[i + 1] if i + 1 < len(starts) else len(text)] for i, start in enumerate(starts)]
    configs: list[PropertyConfig] = []
    failures: list[ConfigFailure] = []
    for block in blocks:
        identity = _identity(block)
        try:
            configs.append(_parse_block(block))
        except (ValueError, OverflowError) as exc:
            failures.append(ConfigFailure(identity, str(exc)))
    seen: dict[tuple[str, int], list[int]] = {}
    for index, config in enumerate(configs):
        for area in config.areas:
            seen.setdefault((config.property_id, area.area_id), []).append(index)
    duplicate_indices = {i for indexes in seen.values() if len(indexes) > 1 for i in indexes}
    for i in sorted(duplicate_indices):
        failures.append(ConfigFailure(configs[i].name, "duplicate property-area identity across blocks"))
    return [c for i, c in enumerate(configs) if i not in duplicate_indices], failures


def get_property_configs(serial: str) -> tuple[str, list[PropertyConfig], list[ConfigFailure]]:
    """Fetch and parse the complete read-only car_service capability dump."""
    raw = get_property_config_dump(serial)
    configs, failures = parse_property_configs(raw)
    return raw, configs, failures


_ENUM_AREA = (r"VehicleAreaConfig\{areaId: (\d+), minInt32Value: -?\d+, maxInt32Value: -?\d+, "
              r"minInt64Value: -?\d+, maxInt64Value: -?\d+, minFloatValue: -?[\d.]+, maxFloatValue: -?[\d.]+, "
              r"supportedEnumValues: (null|\[(?:-?\d+(?:, -?\d+)*)?\]), access: \d+, "
              r"supportVariableUpdateRate: (?:true|false)\}")
_ENUM_LINE = re.compile(r"^\s*VehiclePropConfig\{prop: (\d+), access: \d+, changeMode: \d+, areaConfigs: "
                        rf"\[((?:{_ENUM_AREA})(?:, {_ENUM_AREA})*)?\], configArray: \[[^\]]*\], configString: [^,]*, "
                        r"minSampleRate: [-\d.]+, maxSampleRate: [-\d.]+\}\s*$")


def parse_supported_enum_values(text: str) -> tuple[dict[tuple[int, int], tuple[int, ...] | None], list[ConfigFailure]]:
    """Parse `dumpsys car_service` VehiclePropConfig lines into {(property ID, area ID): values or None (null)}.

    Malformed lines and duplicate property-areas are reported as failures and left out of the mapping.
    A malformed line with a readable `prop: N` drops every entry of that property, so a damaged copy
    plus a well-formed `null` copy never means "all values allowed"."""
    found: dict[tuple[int, int], list] = {}
    damaged: set[int] = set()
    failures: list[ConfigFailure] = []
    for line in text.splitlines():
        if "VehiclePropConfig{" not in line:
            continue
        match = _ENUM_LINE.match(line)
        if not match:
            failures.append(ConfigFailure(line.strip()[:60], "malformed VehiclePropConfig line"))
            readable = re.search(r"prop: (\d+)", line)
            if readable:
                damaged.add(int(readable.group(1)))
            continue
        for area, raw in re.findall(_ENUM_AREA, match.group(2) or ""):
            values = None if raw == "null" else tuple(int(v) for v in raw[1:-1].split(", ") if v)
            found.setdefault((int(match.group(1)), int(area)), []).append(values)
    mapping = {}
    for (prop, area), entries in found.items():
        values = entries[0]
        if len(entries) > 1:
            failures.append(ConfigFailure(f"{prop}@{area}", "duplicate property-area identity"))
        elif values is not None and len(set(values)) != len(values):
            failures.append(ConfigFailure(f"{prop}@{area}", "duplicate supported enum value"))
        else:
            mapping[(prop, area)] = values
    return {key: value for key, value in mapping.items() if key[0] not in damaged}, failures
