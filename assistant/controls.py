"""Build fixed, fail-closed controls from live VHAL facts and pinned metadata."""
from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from translator.capabilities import PropertyConfig
from translator.vehicle_adapter import PropertyValue


@dataclass(frozen=True)
class ControlDescriptor:
    candidate_id: str
    tool_name: str
    driver_label: str
    property_name: str
    property_id: str
    area_name: str
    area_id: int
    backend: str
    argument: str
    value_kind: str
    unit: str
    minimum: int | float | None
    maximum: int | float | None
    step: int | float | None
    allowed_values: tuple[bool | int | float, ...] | None
    observation_key: str
    metadata_source: str
    metadata_property_id: str
    value_names: tuple[str, ...] | None = None


@dataclass(frozen=True)
class InventoryEntry:
    property_name: str
    property_id: str
    area_name: str
    area_id: int
    observation_key: str
    enabled: bool
    descriptor: ControlDescriptor | None
    reason: str | None


def _candidate_id(property_id: str, area_id: int) -> str:
    return f"vhal:{property_id.lower()}@0x{area_id:x}"


def _tool_name(property_name: str, property_id: str, area_id: int) -> str:
    name = f"set_{property_name.lower()}_a{area_id:x}"
    return name if len(name) <= 64 else f"set_p{property_id.lower().removeprefix('0x')}_a{area_id:x}"


def _disabled(config: PropertyConfig, area, observation_key: str, reason: str) -> InventoryEntry:
    return InventoryEntry(config.name, config.property_id, area.name, area.area_id,
                          observation_key, False, None, reason)


def _valid_names(names, count) -> bool:
    return (isinstance(names, list) and len(names) == count and
            all(isinstance(name, str) and name.strip() for name in names) and len(set(names)) == count)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _values(values: Mapping[str, PropertyValue] | Iterable[PropertyValue]) -> list[PropertyValue]:
    return list(values.values() if isinstance(values, Mapping) else values)


def _valid_original(kind: str, original: Any) -> bool:
    if kind == "boolean":
        return isinstance(original, bool)
    if kind in {"integer", "enum"}:
        return isinstance(original, int) and not isinstance(original, bool)
    return (isinstance(original, (int, float)) and not isinstance(original, bool)
            and math.isfinite(original))


def _descriptor_value(observed: PropertyValue, kind: str):
    if kind == "enum" and isinstance(observed.value, str):
        match = re.fullmatch(rf"{re.escape(observed.value)}\((0x[0-9a-fA-F]+)\)", observed.raw_value)
        if match:
            return int(match.group(1), 16)
    return observed.value


def choose_distinct_value(descriptor: ControlDescriptor, original) -> bool | int | float:
    """Return one valid descriptor value different from a validated original."""
    if not _valid_original(descriptor.value_kind, original):
        raise ValueError("original does not match descriptor type")
    if (descriptor.minimum is not None and
            not descriptor.minimum <= original <= descriptor.maximum):
        raise ValueError("original is outside descriptor bounds")
    if descriptor.allowed_values is not None and original not in descriptor.allowed_values:
        raise ValueError("original is outside permitted values")
    if descriptor.step is not None:
        origin = descriptor.minimum if descriptor.minimum is not None else 0
        steps = (original - origin) / descriptor.step
        if not math.isclose(steps, round(steps), abs_tol=1e-7, rel_tol=0):
            raise ValueError("original does not satisfy descriptor increment")
    if descriptor.value_kind == "boolean":
        return not original
    if descriptor.allowed_values is not None:
        for value in descriptor.allowed_values:
            if value != original:
                return value
        raise ValueError("descriptor has no distinct permitted value")
    if descriptor.minimum is None or descriptor.maximum is None or descriptor.step is None:
        raise ValueError("descriptor has no bounded increment")
    above = original + descriptor.step
    if above <= descriptor.maximum and not math.isclose(above, original, abs_tol=1e-12, rel_tol=0):
        return int(above) if descriptor.value_kind == "integer" else float(above)
    below = original - descriptor.step
    if below >= descriptor.minimum and not math.isclose(below, original, abs_tol=1e-12, rel_tol=0):
        return int(below) if descriptor.value_kind == "integer" else float(below)
    raise ValueError("descriptor has no distinct valid target")


def build_vhal_inventory(configs: Iterable[PropertyConfig], values, metadata: Mapping,
                         supported_enums: Mapping | None = None) -> list[InventoryEntry]:
    """Validate live property-area facts into fixed descriptors; retain disabled entries."""
    configs = list(configs)
    observations = _values(values)
    source = metadata.get("source") if isinstance(metadata, Mapping) else None
    properties = metadata.get("properties") if isinstance(metadata, Mapping) else None
    properties = properties if isinstance(properties, Mapping) else {}
    names = Counter(_tool_name(config.name, config.property_id, area.area_id)
                    for config in configs for area in config.areas)
    inventory = []

    for config in configs:
        for area in config.areas:
            observation_key = (config.property_id if config.name == "VENDOR_PROPERTY" else config.name)
            observation_key += f"@{area.area_id}"
            if names[_tool_name(config.name, config.property_id, area.area_id)] != 1:
                inventory.append(_disabled(config, area, observation_key, "generated tool name collides"))
                continue
            if config.access != "READ_WRITE" or area.access != "READ_WRITE":
                inventory.append(_disabled(config, area, observation_key, "property-area is not readable and writable"))
                continue

            matches = [item for item in observations
                       if item.name == config.name and item.property_id.lower() == config.property_id.lower()
                       and item.area_id == area.area_id and item.area == area.name]
            if len(matches) != 1:
                inventory.append(_disabled(config, area, observation_key, "live property-area value missing or ambiguous"))
                continue
            observed = matches[0]
            observation_key = observed.key()
            if observed.status != "AVAILABLE":
                inventory.append(_disabled(config, area, observation_key, f"live value status is {observed.status}"))
                continue

            facts = properties.get(config.name)
            if not isinstance(source, str) or not source.strip() or not isinstance(facts, Mapping):
                inventory.append(_disabled(config, area, observation_key, "matching pinned metadata is missing"))
                continue
            metadata_id = facts.get("property_id")
            if not isinstance(metadata_id, str) or metadata_id.lower() != config.property_id.lower():
                inventory.append(_disabled(config, area, observation_key, "metadata property ID does not match live config"))
                continue
            if "disabled_reason" in facts:
                reason = facts["disabled_reason"]
                inventory.append(_disabled(config, area, observation_key,
                                           reason if isinstance(reason, str) and reason.strip() else "disabled by metadata"))
                continue
            unit = facts.get("unit")
            if not isinstance(unit, str) or not unit.strip() or (observed.unit is not None and observed.unit != unit):
                inventory.append(_disabled(config, area, observation_key, "unit is missing or contradicts the live value"))
                continue
            kind = facts.get("value_kind")
            compatible = ((config.value_type == "BOOLEAN" and kind == "boolean") or
                          (config.value_type in {"INT32", "INT64"} and kind in {"integer", "enum"}) or
                          (config.value_type == "FLOAT" and kind == "number"))
            original = _descriptor_value(observed, kind)
            if not compatible or not _valid_original(kind, original):
                inventory.append(_disabled(config, area, observation_key, "value kind or current value contradicts live config"))
                continue

            minimum, maximum = area.minimum, area.maximum
            step = None
            allowed_values = None
            value_names = None
            # HalPropConfig treats a 0..0 integer/float range as "not defined".
            undefined = kind != "boolean" and minimum == 0 and maximum == 0
            if kind == "boolean":
                minimum = maximum = None
            elif kind == "enum":
                if undefined:
                    minimum = maximum = None
                choices, member_names = facts.get("allowed_values"), facts.get("value_names")
                marker = facts.get("choices_from")
                if marker not in (None, "config_array"):
                    inventory.append(_disabled(config, area, observation_key, "unsupported choices source"))
                    continue
                if marker == "config_array":
                    live = list(config.config_array)
                    if not live or not all(_is_int(c) for c in live) or len(set(live)) != len(live):
                        inventory.append(_disabled(config, area, observation_key,
                                                   "config array choices are empty, duplicate or invalid"))
                        continue
                    if choices is None:
                        if facts.get("choice_names") != "number_and_unit" or any(c <= 0 for c in live):
                            inventory.append(_disabled(config, area, observation_key,
                                                       "config array choices have no documented members or are not positive"))
                            continue
                        member_names = [f"{c} {unit}" for c in live]
                    elif (isinstance(choices, list) and all(_is_int(c) for c in choices) and
                          len(set(choices)) == len(choices) and _valid_names(member_names, len(choices)) and
                          all(c in choices for c in live)):
                        member_names = [member_names[choices.index(c)] for c in live]
                    else:
                        inventory.append(_disabled(config, area, observation_key,
                                                   "config array choices are not documented enum members"))
                        continue
                    choices = live
                elif (not isinstance(choices, list) or not choices or
                        any(not _is_int(choice) for choice in choices) or
                        len(set(choices)) != len(choices)):
                    inventory.append(_disabled(config, area, observation_key, "enum metadata has no valid permitted values"))
                    continue
                if not _valid_names(member_names, len(choices)):
                    inventory.append(_disabled(config, area, observation_key, "enum metadata has no valid value names"))
                    continue
                key = (int(config.property_id, 16), area.area_id)
                live_set = supported_enums.get(key, False) if isinstance(supported_enums, Mapping) else False
                if live_set is False or (live_set is not None and (
                        not isinstance(live_set, tuple) or not all(_is_int(v) for v in live_set))):
                    inventory.append(_disabled(config, area, observation_key,
                                               "live supported enum values are missing or malformed"))
                    continue
                if live_set is not None:
                    kept = [(c, n) for c, n in zip(choices, member_names) if c in live_set]
                    if not kept:
                        inventory.append(_disabled(config, area, observation_key,
                                                   "live supported enum values contain no permitted value"))
                        continue
                    choices, member_names = [c for c, _ in kept], [n for _, n in kept]
                allowed_values, value_names = tuple(choices), tuple(member_names)
                if original not in allowed_values:
                    inventory.append(_disabled(config, area, observation_key, "current value is outside permitted values"))
                    continue
            elif undefined:
                inventory.append(_disabled(config, area, observation_key, "live scalar bounds are undefined (0..0)"))
                continue
            elif minimum is None or maximum is None or minimum > maximum:
                inventory.append(_disabled(config, area, observation_key, "live scalar bounds are missing or invalid"))
                continue
            elif kind == "integer":
                step = 1
            else:
                step = facts.get("step")
                if (isinstance(step, bool) or not isinstance(step, (int, float)) or
                        not math.isfinite(step) or step <= 0):
                    inventory.append(_disabled(config, area, observation_key, "float metadata has no valid increment"))
                    continue

            if minimum is not None and (original < minimum or original > maximum):
                inventory.append(_disabled(config, area, observation_key, "current value is outside live bounds"))
                continue
            if allowed_values is not None and minimum is not None and any(
                    choice < minimum or choice > maximum for choice in allowed_values):
                inventory.append(_disabled(config, area, observation_key, "permitted values contradict live bounds"))
                continue

            tool_name = _tool_name(config.name, config.property_id, area.area_id)
            label = facts.get("driver_label")
            where = area.name.replace("|", " + ").replace("_", " ").title()
            if not isinstance(label, str) or not label.strip():
                label = re.sub(r"\b(Hvac|Ev|Ac)\b", lambda m: m.group().upper(),
                               config.name.replace("_", " ").title())
            if area.name != "GLOBAL":
                label = f"{label} ({where})"
            descriptor = ControlDescriptor(
                _candidate_id(config.property_id, area.area_id), tool_name, label,
                config.name, config.property_id.lower(), area.name, area.area_id, "vhal", "value",
                kind, unit, minimum, maximum, step, allowed_values, observation_key,
                source, metadata_id.lower(), value_names,
            )
            try:
                choose_distinct_value(descriptor, original)
            except ValueError as exc:
                inventory.append(_disabled(config, area, observation_key, str(exc)))
                continue
            inventory.append(InventoryEntry(config.name, config.property_id, area.name, area.area_id,
                                            observation_key, True, descriptor, None))
    labels = Counter(item.descriptor.driver_label for item in inventory if item.enabled)
    return [InventoryEntry(item.property_name, item.property_id, item.area_name, item.area_id,
                           item.observation_key, False, None, "driver label collides")
            if item.enabled and labels[item.descriptor.driver_label] > 1 else item for item in inventory]


def capability_for(descriptor: ControlDescriptor) -> dict:
    """Return the declarative command contract for one fixed descriptor."""
    value_type = "integer" if descriptor.value_kind == "enum" else descriptor.value_kind
    identity = {
        "candidate_id": descriptor.candidate_id,
        "tool_name": descriptor.tool_name,
        "property_name": descriptor.property_name,
        "property_id": descriptor.property_id,
        "area_id": descriptor.area_id,
        "backend": descriptor.backend,
    }
    return {
        "enabled": True,
        "argument": descriptor.argument,
        "value_type": value_type,
        "minimum": descriptor.minimum,
        "maximum": descriptor.maximum,
        "step": descriptor.step,
        "schema_step": True,
        "allowed_values": descriptor.allowed_values,
        "description": f"Set {descriptor.driver_label} in {descriptor.unit}." + (
            " Values: " + ", ".join(f"{v}={n}" for v, n in zip(descriptor.allowed_values, descriptor.value_names)) + "."
            if descriptor.value_names else ""),
        "candidate_id": descriptor.candidate_id,
        "tool_name": descriptor.tool_name,
        "property_name": descriptor.property_name,
        "property_id": descriptor.property_id,
        "area_id": descriptor.area_id,
        "backend": descriptor.backend,
        "source": descriptor.metadata_source,
        "fixed_identity": identity,
    }
