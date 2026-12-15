"""Shared bench helpers: capture an original, test one control reversibly, JSONL evidence, report.

Task 7-8 screens admit only control records with outcome == "confirmed" and
restoration.verification == "confirmed". Restoration runs in `finally` after every attempted write
(AGENTS.md); a restoration failure is reported in its own field, never folded into the write outcome.
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from assistant.contract import Command, validate_command
from assistant.controls import ControlDescriptor, choose_distinct_value
from translator import vehicle_adapter as va


def capture_original(translator, descriptor: ControlDescriptor) -> Command:
    """Read the live value and return the validated command that restores it. Never writes."""
    state = translator.read_state()
    key = descriptor.observation_key
    if key not in state:
        reason = state["unavailable"].get(key) or state["read_errors"].get(key) or "not observed"
        raise ValueError(f"original unavailable: {reason}")
    command = Command(descriptor.tool_name, {descriptor.argument: state[key]})
    validate_command(command, translator.capabilities)
    return command


def test_control(factory, descriptor: ControlDescriptor) -> dict:
    """Write one distinct valid value once, confirm it, restore the original. Returns one control record.

    `factory(descriptor)` builds a fresh translator (e.g. `functools.partial(CandidateTranslator, serial)`)."""
    record = {"type": "control", "candidate_id": descriptor.candidate_id, "descriptor": asdict(descriptor),
              "original": None, "target": None, "stationary": None, "write": None, "after_state": None,
              "restoration": {"verification": "not_attempted", "attempted": False, "error": None, "response": None},
              "final_state": None, "outcome": None, "reason": None, "errors": [], "restoration_failed": False}
    translator = restore = None
    try:
        translator = factory(descriptor)
        if translator.descriptor is None or not translator.discovery.get("validated"):
            record.update(outcome="disabled", reason=translator.discovery.get("error", "descriptor not validated"))
            return record
        try:
            restore = capture_original(translator, descriptor)
        except (ValueError, va.AdapterError) as exc:
            record.update(outcome="read_error", reason=str(exc))
            return record
        record["original"] = restore.args[descriptor.argument]
        try:
            record["target"] = choose_distinct_value(descriptor, record["original"])
            target = Command(descriptor.tool_name, {descriptor.argument: record["target"]})
            validate_command(target, translator.capabilities)
        except ValueError as exc:
            record.update(outcome="skipped", reason=str(exc))
            return record
        result = translator.execute(target)  # refuses unless stationary and the observation is available
        state = result.state_before or {}
        record["stationary"] = {key: state.get(key) for key in (
            "PERF_VEHICLE_SPEED@0", "CURRENT_GEAR@0", "GEAR_SELECTION@0", "PARKING_BRAKE_ON@0")}
        if not result.write_attempted:
            record.update(outcome="skipped", reason=result.error)
            return record
        record["write"] = {"executed": result.executed, "response": result.write_response,
                           "error": result.error, "verification": result.verification}
        record["after_state"] = result.state_after
        if result.verification == "confirmed":
            record["outcome"] = "write_error_confirmed_change" if result.error else "confirmed"
        elif result.error:
            record["outcome"] = "write_error"
        else:
            record["outcome"] = "mismatch" if result.verification == "mismatch" else "read_error"
    except BaseException as exc:  # incl. KeyboardInterrupt/SIGTERM: restore below, then the caller stops
        record["errors"].append(repr(exc))
        attempted = bool(translator is not None and translator.write_attempts)
        record["outcome"] = "write_error" if attempted else "skipped"
        if not isinstance(exc, Exception):
            record["interrupted"] = type(exc).__name__
    finally:
        if translator is not None and restore is not None and translator.write_attempts:
            restoration = record["restoration"]
            restoration["attempted"] = True
            try:
                done = translator.execute_restoration(restore)
                restoration.update(verification=done.verification if done.write_attempted else "unknown",
                                   error=done.error, response=done.write_response)
                record["final_state"] = done.state_after
            except BaseException as exc:  # a second interrupt must not hide a failed restoration
                restoration.update(verification="unknown", error=repr(exc))
            record["restoration_failed"] = restoration["verification"] != "confirmed"
    return record


test_control.__test__ = False  # not a pytest test


def append_record(path, record: dict) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_records(path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def render_report(records: list[dict]) -> str:
    controls = [r for r in records if r["type"] == "control"]
    inventory = [r for r in records if r["type"] == "inventory"]
    failures = [r for r in controls if r["restoration_failed"]]
    failed = [r for r in controls if r["outcome"] not in {"confirmed", "disabled"} and not r["restoration_failed"]]
    verified = [r for r in controls if r["outcome"] == "confirmed" and r["restoration"]["verification"] == "confirmed"]
    lines = ["# Control probe report", ""]

    def section(title, rows):
        lines.extend([f"## {title} ({len(rows)})", *(rows or ["none"]), ""])

    section("Restoration failures", [
        f"- {r['candidate_id']}: outcome {r['outcome']}, restoration {r['restoration']['verification']} "
        f"({r['restoration']['error']}); original {r['original']!r}" for r in failures])
    section("Failed control tests", [
        f"- {r['candidate_id']}: {r['outcome']} {r.get('reason') or r['errors'] or ''}" for r in failed])
    disabled = defaultdict(list)
    for r in inventory:
        if not r["enabled"]:
            disabled[r["reason"]].append(r["identity"])
    section("Disabled entries by reason", [f"- {reason}: {len(ids)} ({', '.join(ids[:5])}{', ...' if len(ids) > 5 else ''})"
                                           for reason, ids in sorted(disabled.items())])
    batch = next((r for r in records if r["type"] == "batch"), {})
    section("Parser failures", [f"- {k} {f['identity']}: {f['reason']}"
                                for k in ("config_failures", "enum_failures") for f in batch.get(k, [])])
    section("Side effects (keys that differ before/after)", [
        f"- {key}: {change['before']!r} -> {change['after']!r}"
        for r in records if r["type"] == "side_effects" for key, change in r["changes"].items()])
    section("Verified controls", [f"- {r['candidate_id']}: {r['original']!r} -> {r['target']!r}, restored" for r in verified])
    return "\n".join(lines)
